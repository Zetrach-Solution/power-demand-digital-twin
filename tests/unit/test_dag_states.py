"""dt/publish/dag_states.py (#1892): the live Airflow DAGs, read from Airflow's REST API, against the dag_ids git declares.

No Airflow here: the API is a stand-in request function, and the gauges a list."""

import json

import pytest

from dt.publish import check_result
from dt.publish import dag_states as ds
from dt.publish.freshness_rows import ReportError

GIT = ds.git_dags()


def _api(dags, *, token_status=200, list_status=200, page=None, asked=None):
    """A stand-in Airflow API: a token for the one user, then the DAG list in pages of `page` (Airflow's limit when None)."""

    def request(method, url, body, headers):
        if asked is not None:
            asked.append((method, url, body, headers))
        if url.endswith("/auth/token"):
            return token_status, {"access_token": "t0k"} if 200 <= token_status < 300 else None
        assert method == "GET" and headers == {"authorization": "Bearer t0k"}
        offset = int(url.rsplit("offset=", 1)[1])
        size = page or int(url.split("limit=")[1].split("&")[0])
        return list_status, {"dags": dags[offset : offset + size], "total_entries": len(dags)}

    return request


@pytest.fixture
def env(tmp_path):
    (tmp_path / ds.PASSWORDS).write_text(json.dumps({"admin": "s3cret"}), encoding="utf-8")
    return {"AIRFLOW__API__PORT": "18080", "AIRFLOW_HOME": str(tmp_path)}


def _all(paused=()):
    return [{"dag_id": d, "is_paused": d in paused, "tags": []} for d in sorted(GIT)]


def test_git_declares_one_dag_id_per_file_of_the_folder_the_ids_the_files_build(monkeypatch):
    """Read without Airflow, as the task reads them; equal to the dag_ids the DAG files build when run against stand-ins."""
    from test_dag_files import _load_dag_files

    tasks, _ = _load_dag_files(monkeypatch)
    assert GIT == {key.split(".", 1)[0] for key in tasks}
    assert len(GIT) == len(check_result.read_dags()) and {"scenario_run", "pgdt_dbt", "estimate_run", "pgdt_load_jepx"} <= GIT


def test_all_of_git_s_dags_unpaused_is_clean_read_across_pages_as_the_one_user(env):
    asked = []
    live = ds.live_dags(env, _api(_all(), token_status=201, page=5, asked=asked))
    assert live == dict.fromkeys(GIT, False) and ds.differences(GIT, live) == []
    assert asked[0] == ("POST", "http://127.0.0.1:18080/auth/token", {"username": "admin", "password": "s3cret"}, {})
    assert [a[1] for a in asked[1:]][:2] == ["http://127.0.0.1:18080/api/v2/dags?limit=100&offset=0",
                                             "http://127.0.0.1:18080/api/v2/dags?limit=100&offset=5"]
    assert all(a[0] in ("POST", "GET") for a in asked) and len(asked) == 1 + -(-len(GIT) // 5)


def test_a_missing_an_extra_and_a_paused_dag_are_each_named():
    """A paused scenario_run or pgdt_dbt, a renamed DAG (its old id extra, its new one missing) and a missing one."""
    live = dict.fromkeys(GIT - {"pgdt_load_jepx", "pgdt_verify"}, False)
    live.update(scenario_run=True, pgdt_dbt=True, pgdt_verify_old=False)
    assert ds.differences(GIT, live) == [("missing", "pgdt_load_jepx"), ("missing", "pgdt_verify"), ("extra", "pgdt_verify_old"),
                                         ("paused", "pgdt_dbt"), ("paused", "scenario_run")]


def test_main_prints_and_sends_one_gauge_per_difference_and_stays_green(monkeypatch, capsys):
    sent = []
    live = dict.fromkeys(GIT, False) | {"scenario_run": True, "x.y": False}
    monkeypatch.setattr(ds, "live_dags", lambda: live)
    monkeypatch.setattr(ds, "statsd_sender", lambda: sent.append)
    assert ds.main([]) == 0
    assert sent == ["pgdt.airflow_dag_drift.extra.x_y", "pgdt.airflow_dag_drift.paused.scenario_run"]
    out = capsys.readouterr().out
    assert "extra: x.y\npaused: scenario_run\n" in out and "2 DAG(s) differ" in out


def test_no_difference_sends_nothing_and_needs_no_statsd(monkeypatch):
    monkeypatch.setattr(ds, "live_dags", lambda: dict.fromkeys(GIT, False))
    monkeypatch.setattr(ds, "statsd_sender", lambda: pytest.fail("no gauge to send"))
    assert ds.main([]) == 0


@pytest.mark.parametrize(("why", "step"), [
    ("no settings", "are not both set"),
    ("no password file", "cannot be read as one user"),
    ("two users", "cannot be read as one user"),
    ("token refused", "no token from the Airflow API (status 401)"),
    ("list refused", "did not list the DAGs (status 403)"),
    ("not a list", "did not list the DAGs (status 200)"),
    ("no is_paused", "listed a DAG without a dag_id and is_paused"),
    ("unreachable", "cannot be reached (TimeoutError)"),
])
def test_a_live_state_that_cannot_be_read_fails_closed_naming_the_step(env, why, step, monkeypatch, capsys):
    request = _api(_all())
    if why == "no settings":
        env = {}
    elif why == "no password file":
        env["AIRFLOW_HOME"] += "/nowhere"
    elif why == "two users":
        (ds.pathlib.Path(env["AIRFLOW_HOME"]) / ds.PASSWORDS).write_text('{"a": "1", "b": "2"}', encoding="utf-8")
    elif why == "token refused":
        request = _api(_all(), token_status=401)
    elif why == "list refused":
        request = _api(_all(), list_status=403)
    elif why == "not a list":
        request = lambda m, u, b, h: (200, {"access_token": "t0k"}) if u.endswith("token") else (200, "<html>")  # noqa: E731
    elif why == "no is_paused":
        request = _api([{"dag_id": "pgdt_dbt"}])
    else:
        def request(m, u, b, h):
            raise TimeoutError
    with pytest.raises(ReportError) as e:
        ds.live_dags(env, request)
    assert step in str(e.value) and "s3cret" not in str(e.value)
    read = ds.live_dags
    monkeypatch.setattr(ds, "live_dags", lambda: read(env, request))
    assert ds.main([]) == 1
    err = capsys.readouterr().err
    assert err.startswith("dag_states: ") and step in err


def test_an_unreadable_git_folder_fails_closed(tmp_path, monkeypatch):
    monkeypatch.setattr(ds, "live_dags", lambda: {})
    assert ds.main(["--dags", str(tmp_path / "none")]) == 1
    (tmp_path / "broken.py").write_text("def (", encoding="utf-8")
    assert ds.main(["--dags", str(tmp_path)]) == 1
