"""Shared test setup.

PGDT_STATE_DIR points at a throwaway directory for every test, so no test ever reads or writes the real
database lock file ($PGDT_STATE_DIR/locks/pgdt-db.lock, decision 0021 section 6, IWA-150), and the
process-level lock state a writer's tests leave behind is cleared between tests.

The temp directory is redirected into pytest's tmp_path too, so whatever a test creates with `tempfile`
(a scratch directory, a named temp file) lives and dies with the test run instead of piling up in the
real %TEMP%: a reviewer's runs had left 52 `persist_stage2_*` directories there.
"""
import tempfile

import pytest


@pytest.fixture(autouse=True)
def _isolated_db_lock(tmp_path, monkeypatch):
    monkeypatch.setenv("PGDT_STATE_DIR", str(tmp_path / "pgdt_state"))
    from dt.db import lock
    lock._held.clear()
    lock._process_token.clear()
    yield
    for t in list(lock._held):
        lock.release(t)
    lock._process_token.clear()


@pytest.fixture(autouse=True)
def _no_host_env_file(tmp_path, monkeypatch):
    """PGDT_HOST_ENV names a file that does not exist, so no test reads this host's own settings (dt/paths.py, conf/deploy/host_env.sh):
    a test that needs a host setting sets it, in the environment or in a host env file of its own."""
    monkeypatch.setenv("PGDT_HOST_ENV", str(tmp_path / "no_host.env"))


@pytest.fixture(autouse=True)
def _temp_files_stay_in_tmp_path(tmp_path, monkeypatch):
    scratch = tmp_path / "tempdir"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))


@pytest.fixture(autouse=True)
def _loader_tests_do_not_ask_the_database_whether_the_run_is_sealed(request, monkeypatch):
    """Every loader calls apply_pub.refuse_if_sealed before it writes (db/pub/apply_pub.py). The loaders' own tests fake psql for the SQL they know, so they do not see that
    question; the guard is tested for real, in every loader, in tests/unit/test_seal_run.py, and in any test whose name says "sealed" (both leave it alone)."""
    import sys
    apply_pub = sys.modules.get("apply_pub")
    if apply_pub is not None and not (request.module.__name__.endswith("test_seal_run") or "sealed" in request.node.name):
        monkeypatch.setattr(apply_pub, "refuse_if_sealed", lambda run, name=None: None)


@pytest.fixture(autouse=True)
def _mlflow_uris_do_not_leak():
    """`mlflow.set_tracking_uri`, `set_registry_uri` and `set_experiment` set process globals, which win over MLFLOW_TRACKING_URI,
    MLFLOW_REGISTRY_URI and MLFLOW_EXPERIMENT_ID, and write the variables into os.environ behind monkeypatch. A test that sets them would point
    every later test of its worker at its deleted SQLite store and experiment (the scenario engine's tests, which set only the variables, failed
    that way). After each test the three globals are cleared and the three variables are what they were before it. `set_experiment` has no public
    reset, so its global is cleared as MLflow's own test suite clears it."""
    import os
    import sys
    names = ("MLFLOW_TRACKING_URI", "MLFLOW_REGISTRY_URI", "MLFLOW_EXPERIMENT_ID")
    before = {name: os.environ.get(name) for name in names}
    yield
    mlflow = sys.modules.get("mlflow")
    if mlflow is not None:
        mlflow.set_tracking_uri(None)
        mlflow.set_registry_uri(None)
        mlflow.tracking.fluent._active_experiment_id = None
    for name, value in before.items():
        if value is None:
            os.environ.pop(name, None)
        else:
            os.environ[name] = value


@pytest.fixture(autouse=True)
def _every_access_log_refusal_is_a_registered_word(monkeypatch):
    """Every row the API's disclosure middleware writes in any test, through whichever fake log, names its refusal with a key of
    dt.api.app.REFUSALS, the access log's one vocabulary (ASVS 5.0 V16.3.3), and no row of a 4xx answer is left without a word. The rows are read
    where the middleware writes them, in `_record`."""
    import sys
    app = sys.modules.get("dt.api.app")
    if app is None:
        yield
        return
    seen = []
    original = app.DisclosureMiddleware._record

    def record(self, scope, method, path, opened, reply, aborted=False):
        if self.log is not None and not opened:
            seen.append(
                (reply.status, reply.refusal) if reply is not None else (500, "aborted" if aborted else None)
            )
        return original(self, scope, method, path, opened, reply, aborted)

    monkeypatch.setattr(app.DisclosureMiddleware, "_record", record)
    yield
    unknown = sorted({w for _, w in seen if w is not None and w not in app.REFUSALS})
    assert not unknown, f"access log refusal words not in dt.api.app.REFUSALS: {unknown}"
    unnamed = sorted({s for s, w in seen if 400 <= s < 500 and w is None})
    assert not unnamed, f"access log rows of a 4xx answer with no refusal word, by status: {unnamed}"


# ---- a test that writes or creates in a database needs a named throw-away target --------------------------------------------------
# 2026-10-30, 11:08: a test run with no DT_DB_CONTAINER fell back to dt/db's default container, pgdt-db, and about 30 superuser transactions of
# test_flow_reload.py (CREATE SCHEMA ... ROLLBACK) reached it while the merge gate held the lock. A database test therefore never uses the default: it takes the
# `throwaway_db` fixture, which needs PGDT_TEST_DB to name a container that starts with `pgdt_test` and is not a live one. With the variable unset
# the test skips; with a protected or unlike name it fails before anything connects. The fixture then points DT_DB_CONTAINER at that container and removes DT_DSN.
THROWAWAY_PREFIX = "pgdt_test"
NEVER_A_TEST_TARGET = ("pgdt-db",)


def throwaway_target(env):
    """(name, None) for a usable target; (None, reason) when unset (skip); raises ValueError for a name that must never be used."""
    name = (env.get("PGDT_TEST_DB") or "").strip()
    if not name:
        return None, "PGDT_TEST_DB is not set: a database test needs an explicitly named throw-away container (its name starts with pgdt_test), never the default"
    # the warehouse by the names this host gives it, which the tree does not write
    from dt.db import retired_names

    low = name.lower()
    never = {n.lower() for n in (*NEVER_A_TEST_TARGET, *retired_names.names_of("pgdt-db"))}
    if low in never or low.startswith("pgdt_pub") or not low.startswith(THROWAWAY_PREFIX):
        raise ValueError(f"PGDT_TEST_DB={name!r} is not a throw-away target: it must start with {THROWAWAY_PREFIX} and may not name a live or publication database")
    return name, None


@pytest.fixture(scope="module")
def throwaway_db():
    import os
    try:
        name, why = throwaway_target(os.environ)
    except ValueError as e:
        pytest.fail(str(e), pytrace=False)
    if name is None:
        pytest.skip(why)
    mp = pytest.MonkeyPatch()
    mp.setenv("DT_DB_CONTAINER", name)
    mp.delenv("DT_DSN", raising=False)                  # the DSN route would bypass the container
    yield name
    mp.undo()
