"""dt/publish/dag_states.py (#1892): the live Airflow DAGs, read from Airflow's REST API, against the dag_ids git declares.

No Airflow here: the API is a stand-in request function, and the gauges a list."""

import json

import pytest

from dt.publish import check_result
from dt.publish import dag_states as ds
from dt.publish.freshness_rows import ReportError

GIT = ds.git_dags()
LIVE_POOLS = ds.live_pools
DECLARED = [f"pgdt.healthchecks_declared.{n}" for n, *_ in check_result.healthchecks_checks().values()]


@pytest.fixture(autouse=True)
def pools_as_git(monkeypatch):
    """Airflow's pools as git declares them, with Airflow's own default_pool, unless a test says otherwise; gauges go nowhere unless a
    test collects them (main sends the declared Healthchecks checks every run)."""
    monkeypatch.setattr(ds, "live_pools", lambda: ds.git_pools() | {"default_pool": 128})
    monkeypatch.setattr(ds, "statsd_sender", lambda: lambda name: None)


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
    judged = []
    monkeypatch.setattr(ds, "live_dags", lambda: live)
    monkeypatch.setattr(ds, "no_lineage", lambda dags: judged.append(set(dags)) or ["pgdt_dbt"])
    monkeypatch.setattr(ds, "statsd_sender", lambda: sent.append)
    assert ds.main([]) == 0
    assert judged == [GIT]                                                  # only DAGs git declares and Airflow lists
    assert sent == ["pgdt.airflow_dag_drift.extra.x_y", "pgdt.airflow_dag_drift.paused.scenario_run",
                    "pgdt.airflow_dag_drift.no_lineage.pgdt_dbt", *DECLARED]
    out = capsys.readouterr().out
    assert "extra: x.y\npaused: scenario_run\nno_lineage: pgdt_dbt\n" in out and "3 difference(s)" in out


def test_no_difference_sends_only_the_declared_checks(monkeypatch):
    sent = []
    monkeypatch.setattr(ds, "live_dags", lambda: dict.fromkeys(GIT, False))
    monkeypatch.setattr(ds, "no_lineage", lambda dags: [])
    monkeypatch.setattr(ds, "statsd_sender", lambda: sent.append)
    assert ds.main([]) == 0
    assert sent == DECLARED and len(DECLARED) == 13


MAIN_TF = '''locals {
  checks = {
    "b-svc" = {
      name    = "pgdt-b-svc"
      timeout = 86400 # a day
      grace   = 3600
      desc    = "second in name order, first in the file"
    }
    "a-prd" = {
      name    = "pgdt-a.prd"
      timeout = 600
      grace   = 300
      desc    = ""
    }
  }
}
'''


def test_one_gauge_per_declared_check_in_the_file_s_order_and_none_without_a_drift_state(tmp_path, monkeypatch, capsys):
    """#2186: the clone's main.tf is the inventory; each check it declares is one gauge, in the file's order, whatever Healthchecks holds."""
    (tmp_path / "main.tf").write_text(MAIN_TF, encoding="utf-8")
    sent = []
    monkeypatch.setattr(ds, "live_dags", lambda: dict.fromkeys(GIT, False))
    monkeypatch.setattr(ds, "no_lineage", lambda dags: [])
    monkeypatch.setattr(ds, "statsd_sender", lambda: sent.append)
    assert ds.main(["--healthchecks", str(tmp_path / "main.tf")]) == 0
    assert sent == ["pgdt.healthchecks_declared.pgdt-b-svc", "pgdt.healthchecks_declared.pgdt-a_prd"]
    assert "2 Healthchecks check(s) declared" in capsys.readouterr().out


@pytest.mark.parametrize(("text", "step"), [
    (None, "No such file"),
    (MAIN_TF.replace("      grace   = 300\n", ""), "not in the expected shape: ['a-prd']"),
    ("locals {}\n", "cannot be read as local.checks"),
])
def test_a_missing_or_misshapen_main_tf_fails_closed(tmp_path, monkeypatch, capsys, text, step):
    path = tmp_path / "main.tf"
    if text is not None:
        path.write_text(text, encoding="utf-8")
    monkeypatch.setattr(ds, "live_dags", lambda: dict.fromkeys(GIT, False))
    monkeypatch.setattr(ds, "no_lineage", lambda dags: [])
    monkeypatch.setattr(ds, "statsd_sender", lambda: pytest.fail("a reader fault sends nothing"))
    assert ds.main(["--healthchecks", str(path)]) == 1
    assert step in capsys.readouterr().err


def _pools_api(pools, *, page=None, asked=None):
    """A stand-in Airflow API: a token, then the pool list in pages of `page` (Airflow's limit when None)."""

    def request(method, url, body, headers):
        if asked is not None:
            asked.append(url)
        if url.endswith("/auth/token"):
            return 200, {"access_token": "t0k"}
        assert method == "GET" and headers == {"authorization": "Bearer t0k"} and "/api/v2/pools?" in url
        offset = int(url.rsplit("offset=", 1)[1])
        size = page or int(url.split("limit=")[1].split("&")[0])
        return 200, {"pools": pools[offset : offset + size], "total_entries": len(pools)}

    return request


def test_git_declares_the_one_pool_the_loaders_and_start_airflow_use():
    """Read with `ast`, never imported: the constants test_pgdt_loaders.py holds equal to start_airflow.sh's `pools set`."""
    assert ds.git_pools() == {"pgdt_warehouse_write": 1}


def test_a_missing_a_resized_and_an_extra_pool_are_each_named_and_default_pool_never():
    git = {"pgdt_warehouse_write": 1, "other": 2}
    live = {"pgdt_warehouse_write": 4, "default_pool": 128, "hand_made": 3}
    assert ds.pool_differences(git, live) == [("missing", "other"), ("slots", "pgdt_warehouse_write"), ("extra", "hand_made")]
    assert ds.pool_differences(git, {"pgdt_warehouse_write": 1, "other": 2, "default_pool": 1}) == []


def test_the_pools_are_read_across_pages(env):
    pools = [{"name": f"p{i}", "slots": i, "description": None} for i in range(7)]
    asked = []
    assert LIVE_POOLS(env, _pools_api(pools, page=3, asked=asked)) == {f"p{i}": i for i in range(7)}
    assert asked[1:] == [f"http://127.0.0.1:18080/api/v2/pools?limit=100&offset={n}" for n in (0, 3, 6)]


@pytest.mark.parametrize(("live", "sent"), [
    ({"pgdt_warehouse_write": 4, "default_pool": 128}, ["pgdt.airflow_pool_drift.slots.pgdt_warehouse_write"]),
    ({"default_pool": 128}, ["pgdt.airflow_pool_drift.missing.pgdt_warehouse_write"]),
    ({"pgdt_warehouse_write": 1, "default_pool": 128, "x.y": 2}, ["pgdt.airflow_pool_drift.extra.x_y"]),
])
def test_main_prints_and_sends_one_gauge_per_pool_difference_and_stays_green(monkeypatch, capsys, live, sent):
    gauges = []
    monkeypatch.setattr(ds, "live_dags", lambda: dict.fromkeys(GIT, False))
    monkeypatch.setattr(ds, "no_lineage", lambda dags: [])
    monkeypatch.setattr(ds, "live_pools", lambda: live)
    monkeypatch.setattr(ds, "statsd_sender", lambda: gauges.append)
    assert ds.main([]) == 0
    assert gauges == sent + DECLARED
    out = capsys.readouterr().out
    assert f"pool {sent[0].split('.')[2]}: " in out and "1 difference(s)" in out and "default_pool" not in out


@pytest.mark.parametrize("pools", [[{"name": "pgdt_warehouse_write"}], [{"name": "p", "slots": True}], ["p"]])
def test_a_malformed_pool_list_fails_closed(env, monkeypatch, capsys, pools):
    with pytest.raises(ReportError, match="listed a pool without a name and slots"):
        LIVE_POOLS(env, _pools_api(pools))
    monkeypatch.setattr(ds, "live_dags", lambda: dict.fromkeys(GIT, False))
    monkeypatch.setattr(ds, "no_lineage", lambda dags: [])
    monkeypatch.setattr(ds, "live_pools", lambda: LIVE_POOLS(env, _pools_api(pools)))
    assert ds.main([]) == 1
    assert "listed a pool without a name and slots" in capsys.readouterr().err


def test_a_git_that_declares_no_pool_fails_closed(tmp_path):
    (tmp_path / "pgdt_pins.py").write_text("POOL = 'w'\n", encoding="utf-8")
    (tmp_path / "pgdt_loaders.py").write_text("POOL_SLOTS = int('1')\n", encoding="utf-8")
    with pytest.raises(ReportError, match="pgdt_loaders.py assigns no literal POOL_SLOTS"):
        ds.git_pools(tmp_path)


NOW = ds.datetime.datetime(2026, 12, 23, 6, 0, tzinfo=ds.datetime.UTC)


def _at(minutes_ago):
    return (NOW - ds.datetime.timedelta(minutes=minutes_ago)).isoformat().replace("+00:00", "Z")


@pytest.fixture
def lineage_env(env, tmp_path):
    config = tmp_path / "openlineage.yml"
    config.write_text("transport:\n  type: http\n  url: http://127.0.0.1:15000\n", encoding="utf-8")
    return env | {"AIRFLOW__OPENLINEAGE__CONFIG_PATH": str(config), "AIRFLOW__OPENLINEAGE__NAMESPACE": "pgdt"}


def _lineage_api(runs, jobs, *, runs_status=200, jobs_status=200, page=None, asked=None):
    """A stand-in Airflow API ({dag_id: [run, ...]}, newest first) and Marquez ([job, ...] of the namespace `pgdt`, in pages of `page`)."""

    def request(method, url, body, headers):
        assert method in ("POST", "GET")
        if asked is not None:
            asked.append(url)
        if url.endswith("/auth/token"):
            return 200, {"access_token": "t0k"}
        if url.startswith("http://127.0.0.1:15000/"):
            assert method == "GET" and headers == {} and "/api/v1/namespaces/pgdt/jobs?" in url
            offset = int(url.rsplit("offset=", 1)[1])
            size = page or int(url.split("limit=")[1].split("&")[0])
            return jobs_status, {"jobs": jobs[offset : offset + size], "totalCount": len(jobs)}
        assert headers == {"authorization": "Bearer t0k"} and "/dagRuns?order_by=-start_date&limit=" in url
        dag_id = url.split("/api/v2/dags/")[1].split("/")[0]
        return runs_status, {"dag_runs": runs.get(dag_id, []), "total_entries": len(runs.get(dag_id, []))}

    return request


def _run(state, started, ended):
    return {"state": state, "start_date": _at(started), "end_date": None if ended is None else _at(ended)}


def _job(name, started=None, created=None):
    return {"name": name, "latestRun": None if started is created is None else {"startedAt": started and _at(started),
                                                                                 "createdAt": created and _at(created)}}


def test_a_run_marquez_holds_is_received_one_it_does_not_is_no_lineage(lineage_env):
    runs = {"pgdt_dbt": [_run("success", 120, 60)], "pgdt_verify": [_run("failed", 300, 200)],
            "estimate_run": [_run("success", 90, 30)]}
    jobs = [_job("pgdt_dbt", started=122),                                 # the DAG-level job, within the 5-minute skew
            _job("pgdt_verify", started=900),                               # an older run: this one never arrived
            _job("estimate_run.plan", created=85),                          # a task-level job counts; createdAt stands in
            _job("estimate_run_old", started=80)]                           # another DAG's name is not this one's
    assert ds.no_lineage(["pgdt_dbt", "pgdt_verify", "estimate_run"], lineage_env, _lineage_api(runs, jobs), NOW) == ["pgdt_verify"]
    jobs[1] = _job("pgdt_verify.check_contracts", started=299)
    assert ds.no_lineage(["pgdt_dbt", "pgdt_verify", "estimate_run"], lineage_env, _lineage_api(runs, jobs), NOW) == []


def test_a_dag_with_no_recent_finished_run_is_not_judged_and_marquez_is_not_asked(lineage_env):
    runs = {"a": [_run("running", 20, None), _run("success", 27 * 60, 26 * 60)],   # running, then older than 26 hours
            "b": [_run("success", 15, 5)],                                          # ended under 10 minutes ago
            "c": [_run("queued", 3, None), _run("upstream_failed", 50, 40)], "d": []}
    asked = []
    assert ds.no_lineage("abcd", lineage_env, _lineage_api(runs, [], asked=asked), NOW) == []
    assert not any("15000" in u for u in asked)
    runs["b"].append(_run("failed", 100, 50))                                       # the newest *finished* run is the one judged
    assert ds.no_lineage("abcd", lineage_env, _lineage_api(runs, [_job("b", started=200)]), NOW) == ["b"]


def test_marquez_is_read_across_pages_at_the_provider_s_own_transport_url(lineage_env):
    jobs = [_job(f"other_{i}", started=5) for i in range(7)] + [_job("pgdt_dbt.build", started=100)]
    asked = []
    request = _lineage_api({"pgdt_dbt": [_run("success", 100, 50)]}, jobs, page=3, asked=asked)
    assert ds.no_lineage(["pgdt_dbt"], lineage_env, request, NOW) == []
    assert [u for u in asked if "15000" in u] == [
        f"http://127.0.0.1:15000/api/v1/namespaces/pgdt/jobs?limit=100&offset={n}" for n in (0, 3, 6)]


def test_the_repository_s_own_config_is_read_as_the_provider_reads_it(lineage_env):
    env = lineage_env | {"AIRFLOW__OPENLINEAGE__CONFIG_PATH": str(check_result.DAGS.parent / "lineage" / "openlineage.yml")}
    assert ds._marquez(env) == ("http://127.0.0.1:15000", "pgdt")


def test_lineage_off_on_this_host_judges_nothing_and_says_so(lineage_env, monkeypatch, capsys):
    off = {"AIRFLOW__OPENLINEAGE__DISABLED": "True"}
    request = lambda *a: pytest.fail("nothing is asked")  # noqa: E731
    assert ds.no_lineage(["pgdt_dbt"], off, request, NOW) is None
    monkeypatch.setattr(ds, "live_dags", lambda: dict.fromkeys(GIT, False))
    monkeypatch.setenv("AIRFLOW__OPENLINEAGE__DISABLED", "True")             # the default env is os.environ itself
    assert ds.main([]) == 0
    assert "lineage is off on this host" in capsys.readouterr().out


@pytest.mark.parametrize(("why", "step"), [
    ("no settings", "AIRFLOW__OPENLINEAGE__CONFIG_PATH and AIRFLOW__OPENLINEAGE__NAMESPACE"),
    ("no config", "names no transport.url (FileNotFoundError)"),
    ("no url", "names no transport.url (KeyError)"),
    ("another host", "is on marquez.example, not 127.0.0.1"),
    ("runs refused", "did not list the runs of pgdt_dbt (status 500)"),
    ("jobs refused", "Marquez did not list the jobs of pgdt (status 503)"),
    ("no latestRun", "Marquez listed a job without a name and a latestRun"),
    ("unreachable", "Marquez cannot be reached (ConnectionRefusedError)"),
])
def test_a_lineage_that_cannot_be_read_fails_closed_naming_the_step(lineage_env, why, step, monkeypatch, capsys):
    runs, jobs, kw = {"pgdt_dbt": [_run("success", 100, 50)]}, [_job("pgdt_dbt", started=100)], {}
    config = ds.pathlib.Path(lineage_env["AIRFLOW__OPENLINEAGE__CONFIG_PATH"])
    if why == "no settings":
        del lineage_env["AIRFLOW__OPENLINEAGE__NAMESPACE"]
    elif why == "no config":
        config.unlink()
    elif why == "no url":
        config.write_text("transport:\n  type: http\n", encoding="utf-8")
    elif why == "another host":
        config.write_text("transport:\n  url: http://marquez.example:15000\n", encoding="utf-8")
    elif why == "runs refused":
        kw = {"runs_status": 500}
    elif why == "jobs refused":
        kw = {"jobs_status": 503}
    elif why == "no latestRun":
        jobs = [{"name": "pgdt_dbt"}]
    request = _lineage_api(runs, jobs, **kw)
    if why == "unreachable":
        def request(m, u, b, h, inner=request):
            if "15000" in u:
                raise ConnectionRefusedError
            return inner(m, u, b, h)
    with pytest.raises(ReportError) as e:
        ds.no_lineage(["pgdt_dbt"], lineage_env, request, NOW)
    assert step in str(e.value) and "s3cret" not in str(e.value)
    judge = ds.no_lineage
    monkeypatch.setattr(ds, "live_dags", lambda: dict.fromkeys(GIT, False))
    monkeypatch.setattr(ds, "no_lineage", lambda dags: judge(["pgdt_dbt"], lineage_env, request, NOW))
    assert ds.main([]) == 1
    assert step in capsys.readouterr().err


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
