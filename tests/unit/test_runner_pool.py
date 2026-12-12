"""The runner pool on the ESI server (RUNBOOK.md, "Runner pool on ESI"): orchestration/runners/scaler.py, its user unit in
conf/deploy/host_tasks.yaml, and its container start, orchestration/runners/entrypoint.sh. No network and no docker: GitHub's API is a
stand-in for governance/as_app.py's request, openssl's signature a stand-in for its signer, and the docker CLI a recorder. The database
job's runners (label esi-db) are the second half: only they join the development database's network and get the read-only role's files.
The scaler's copy of GitHub's /meta, which every runner mounts so its egress allowlist need not ask api.github.com, is the third.
"""
import ast
import base64
import http.client
import importlib.util
import io
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.error

import pytest
import yaml
from bash_support import usable_bash

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "governance"))
import host_tasks as ht  # noqa: E402

_SPEC = importlib.util.spec_from_file_location("pgdt_runner_scaler", ROOT / "orchestration" / "runners" / "scaler.py")
sc = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(sc)

BASH = usable_bash()
ORG = "Zetrach-Solution"
REPO = f"{ORG}/power-grid-digital-twin"
TOKEN = "fake-installation-token-for-tests"   # not shaped like a real token, so the secret scan stays quiet
JIT = "eyJKSVRjb25maWciOiJzZWNyZXQifQ_SECRET_JIT_VALUE"
NOW = 1_800_000_000
SIG = b"\x01\x02signature"
META = {"web": ["140.82.112.0/20", "2a0a:a440::/29"], "api": ["140.82.112.0/20"], "git": ["192.30.252.0/22"],
        "domains": {"actions_inbound": {"full_domains": ["broker.actions.githubusercontent.com", "*.actions.githubusercontent.com"]}}}


def _b64json(part):
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def _stamp(t):
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class FakeGitHub:
    """as_app._call's signature: (method, url, auth, body). Routes by method and path; records every call."""

    def __init__(self, runs=(), jobs=None, runners=(), clock=lambda: NOW, token_life=3600, busy_ids=(), meta=META):
        self.calls, self.runs, self.jobs, self.runners = [], list(runs), dict(jobs or {}), list(runners)
        self.meta = meta                               # GitHub's /meta, or an AppError to raise
        for r in self.runners:                         # GitHub keeps the labels a pool runner was registered with
            if "labels" not in r and str(r["name"]).startswith("pgdt-esi-"):
                r["labels"] = [{"name": x} for x in sc.runner_labels(pool_of(r["name"]))]
        self.busy_ids = set(busy_ids)  # runners GitHub refuses to delete with HTTP 422, as while it still counts them busy
        self.clock, self.token_life, self.minted, self.next_id = clock, token_life, 0, 900

    def __call__(self, method, url, auth, body=None):
        assert url.startswith(sc.as_app.API)
        path = url[len(sc.as_app.API):]
        self.calls.append((method, path, auth, body))
        bare = path.split("?", 1)[0]
        query = dict(p.split("=", 1) for p in path.split("?", 1)[1].split("&")) if "?" in path else {}
        if method == "POST" and bare.endswith("/access_tokens"):
            self.minted += 1
            return {"token": f"{TOKEN}{self.minted}", "expires_at": _stamp(self.clock() + self.token_life)}
        assert auth.startswith(f"Bearer {TOKEN}"), "every other call uses the installation token"
        if method == "GET" and bare == "/meta":
            if isinstance(self.meta, BaseException):
                raise self.meta
            return json.loads(json.dumps(self.meta))
        if method == "GET" and bare == f"/repos/{REPO}/actions/runs":
            # `hidden`: a run the status filters leave out, as run 47593529476 was (it shows only in the unfiltered list)
            got = [r for r in self.runs if "status" not in query or r.get("_status", "queued") == query["status"]]
            if "status" in query:
                got = [r for r in got if not r.get("_hidden")]
            got = [{**r, "status": r.get("_status", "queued")} for r in got]
            return {"workflow_runs": got if query.get("page") == "1" else []}
        m = re.fullmatch(rf"/repos/{REPO}/actions/runs/(\d+)/jobs", bare)
        if method == "GET" and m:
            return {"jobs": self.jobs.get(int(m.group(1)), []) if query.get("page") == "1" else []}
        if method == "GET" and bare == f"/orgs/{ORG}/actions/runners":
            return {"total_count": len(self.runners), "runners": self.runners if query.get("page") == "1" else []}
        if method == "POST" and bare == f"/orgs/{ORG}/actions/runners/generate-jitconfig":
            self.next_id += 1
            return {"runner": {"id": self.next_id, "name": body["name"]}, "encoded_jit_config": f"{JIT}{self.next_id}"}
        if method == "DELETE" and bare.startswith(f"/orgs/{ORG}/actions/runners/"):
            if int(bare.rsplit("/", 1)[1]) in self.busy_ids:
                raise sc.as_app.AppError(f"[as_app] DELETE {bare}: HTTP 422 Unprocessable Entity")
            return None
        raise AssertionError(f"unexpected call {method} {path}")

    def made(self, method, fragment):
        return [c for c in self.calls if c[0] == method and fragment in c[1]]


def pool_of(name):
    """The label of a stand-in container, by its name (the real filter is Docker's exact label match)."""
    return sc.DATABASE_LABEL if name.startswith(sc.prefix(sc.DATABASE_LABEL)) else sc.POOL_LABEL


class FakeDocker:
    """subprocess.run's signature for the docker CLI: answers `ps` with the given containers of the label it filters by, records `run` and
    `stop`."""

    def __init__(self, containers=None, fail_run=False):
        self.containers, self.calls, self.fail_run = dict(containers or {}), [], fail_run

    def __call__(self, argv, capture_output=True, text=True, env=None, timeout=None):
        self.calls.append((list(argv), dict(env or {})))
        verb = argv[1]
        if verb == "ps":
            label = argv[argv.index("--filter") + 1].rsplit("=", 1)[1]
            out = "".join(f"{n} {s}\n" for n, s in self.containers.items() if pool_of(n) == label)
            return subprocess.CompletedProcess(argv, 0, out, "")
        if verb == "run":
            return subprocess.CompletedProcess(argv, 1 if self.fail_run else 0, "" if self.fail_run else "c0ffee\n",
                                               "image not found" if self.fail_run else "")
        if verb == "stop":
            return subprocess.CompletedProcess(argv, 0, argv[-1] + "\n", "")
        raise AssertionError(f"unexpected docker call {argv}")

    def verbs(self, verb):
        return [(a, e) for a, e in self.calls if a[1] == verb]


def run_job(run_id, head=REPO, base=REPO, event="push", status="queued", path=".github/workflows/gates.yml"):
    return {"id": run_id, "event": event, "_status": status, "repository": {"full_name": base}, "path": path,
            "head_repository": None if head is None else {"full_name": head}}


def job(job_id, labels=("self-hosted", "linux", "x64", "esi"), status="queued"):
    return {"id": job_id, "name": f"job {job_id}", "status": status, "labels": list(labels)}


def fake_sign(signing_input, key_path):
    fake_sign.inputs.append(signing_input)
    return signing_input + "." + sc.as_app.b64url(SIG)


fake_sign.inputs = []


@pytest.fixture
def key(tmp_path):
    k = tmp_path / "runner-app.pem"
    k.write_text("not a key: the scaler never reads it\n", encoding="utf-8")
    if os.name == "posix":
        k.chmod(0o600)
    return k


@pytest.fixture
def creds(tmp_path):
    """The database runners' folder as db/dev_database.py writes it: <secrets 0700>/runner (0755) with dsn and pgpass (0644)."""
    secrets_dir = tmp_path / "dev-db"
    folder = secrets_dir / "runner"
    folder.mkdir(parents=True)
    (folder / "dsn").write_text("host=pgdt-dev-db port=5432 dbname=x user=pgdt_ci_ro\n", encoding="utf-8")
    (folder / "pgpass").write_text(f"pgdt-dev-db:5432:*:pgdt_ci_ro:{DB_SECRET}\n", encoding="utf-8")
    if os.name == "posix":
        secrets_dir.chmod(0o700)
        folder.chmod(0o755)
        for f in folder.iterdir():
            f.chmod(0o644)
    return folder


DB_SECRET = "not-a-real-password-for-tests"


def scale(gh, docker, key, *extra, clock=lambda: NOW, creds=None):
    """One `--once` run of the scaler with the stand-ins; returns (exit code, standard output)."""
    out = io.StringIO()
    old = sys.stdout
    sys.stdout = out
    env = {sc.KEY_ENV: str(key), "DOCKER_HOST": "unix:///run/user/1000/docker.sock", sc.STATE_ENV: str(key.parent / "runner-pool")}
    if creds is not None:
        env[sc.DATABASE_DIR_ENV] = str(creds)
    try:
        rc = sc.main(["--once", "--docker", "docker", *extra], environ=env,
                     run=docker, sleep=lambda s: None, clock=clock, call=gh, sign=fake_sign)
    finally:
        sys.stdout = old
    return rc, out.getvalue()


# ---- the App's JWT and the installation token


def test_the_jwt_is_rs256_for_the_runner_app_and_lives_under_ten_minutes(key):
    fake_sign.inputs.clear()
    gh = FakeGitHub()
    tok = sc.InstallationToken(sc.APP_ID, sc.INSTALLATION, key, ["power-grid-digital-twin"], sign=fake_sign, call=gh, clock=lambda: NOW)
    assert tok.value() == f"{TOKEN}1"
    head, payload = (_b64json(p) for p in fake_sign.inputs[0].split("."))
    assert head == {"alg": "RS256", "typ": "JWT"}
    assert payload["iss"] == "6025156" and payload["iat"] <= NOW and NOW < payload["exp"] <= NOW + 600
    assert payload["exp"] - payload["iat"] <= 600
    method, path, auth, body = gh.calls[0]
    assert (method, path) == ("POST", "/app/installations/188247194/access_tokens")
    jwt = auth.split(" ", 1)[1]
    assert jwt.count(".") == 2 and jwt.rsplit(".", 1)[1] == sc.as_app.b64url(SIG)                       # header.payload.signature
    assert body == {"repositories": ["power-grid-digital-twin"], "permissions": {"organization_self_hosted_runners": "write", "actions": "read"}}
    assert "not shown" in repr(tok) and TOKEN not in repr(tok)


def test_the_token_is_minted_once_and_again_five_minutes_before_it_expires(key):
    now = [NOW]
    gh = FakeGitHub(clock=lambda: now[0])
    tok = sc.InstallationToken(sc.APP_ID, sc.INSTALLATION, key, ["power-grid-digital-twin"], sign=fake_sign, call=gh, clock=lambda: now[0])
    assert tok.value() == f"{TOKEN}1" and tok.value() == f"{TOKEN}1" and gh.minted == 1
    now[0] = NOW + 3600 - 301                                                                          # still more than the margin left
    assert tok.value() == f"{TOKEN}1" and gh.minted == 1
    now[0] = NOW + 3600 - 299                                                                          # inside the margin: a new one
    assert tok.value() == f"{TOKEN}2" and gh.minted == 2
    assert sc.expires_at("2026-12-02T14:00:00Z") == 1796220000


# ---- how many runners to start


@pytest.mark.parametrize("queued, running, busy, most, want", [
    (0, 0, 0, 8, 0),
    (3, 0, 0, 8, 3),
    (5, 3, 2, 8, 4),          # one idle container covers one queued job
    (2, 3, 1, 8, 0),          # two idle containers cover both
    (20, 3, 3, 8, 5),         # the maximum leaves room for five
    (4, 8, 8, 8, 0),          # full
    (1, 9, 9, 8, 0),          # over the maximum (lowered while running): nothing, never negative
])
def test_the_queued_count_against_the_running_count_against_the_max(queued, running, busy, most, want):
    assert sc.plan(queued, running, busy, most) == want


@pytest.mark.parametrize("queued, running, busy, most, warm, want", [
    (0, 0, 0, 16, 4, 4),      # an empty pool starts the warm ones
    (0, 4, 0, 16, 4, 0),      # four idle: nothing more
    (3, 4, 0, 16, 4, 3),      # three jobs take three of the four idle: three more to keep four idle
    (2, 6, 2, 16, 4, 2),      # four idle, two jobs: two more
    (10, 4, 0, 8, 4, 4),      # the maximum still holds
])
def test_warm_runners_stay_idle_ahead_of_the_queue_within_the_max(queued, running, busy, most, warm, want):
    assert sc.plan(queued, running, busy, most, warm) == want


def test_warm_runners_are_off_by_default_and_never_for_the_database_label(key, creds):
    assert sc.WARM_RUNNERS == 0 and sc.parse([], {}).warm_runners == 0
    with pytest.raises(SystemExit):
        sc.parse(["--warm-runners", "-1"], {})
    gh, docker = FakeGitHub([], {}), FakeDocker()
    rc, out = scale(gh, docker, key, "--warm-runners", "3")
    assert rc == 0 and len(docker.verbs("run")) == 3, out
    assert re.search(r"\bpoll label=esi queued=0 running=0 busy=0 to_start=3 started=3\b", out), out
    assert re.search(r"\bpoll label=esi-db queued=0 running=0 busy=0 to_start=0 started=0\b", out), out
    assert all("pgdt-esi-db-" not in str(c) for c in docker.verbs("run"))


def test_a_fork_s_queued_job_holds_the_warm_runners_too(key):
    """While a refused run's job is queued the label is held: no warm runner is started, and the idle ones are stopped, as any idle container is."""
    runs = [run_job(1, head=FORK, event="pull_request")]
    jobs = {1: [job(11)]}
    live = {"pgdt-esi-a": NOW - 60}
    runners = [{"id": 5, "name": "pgdt-esi-a", "status": "online", "busy": False}]
    gh, docker = FakeGitHub(runs, jobs, runners), FakeDocker(live)
    rc, out = scale(gh, docker, key, "--warm-runners", "4")
    assert rc == 0 and not docker.verbs("run") and not gh.made("POST", "generate-jitconfig"), out
    assert docker.verbs("stop"), out


def test_a_poll_starts_one_runner_for_each_queued_job_the_idle_containers_do_not_cover_up_to_the_max(key):
    runs = [run_job(1), run_job(2, status="in_progress")]
    jobs = {1: [job(11), job(12), job(13, labels=("self-hosted", "windows", "unit")), job(14, status="completed")],
            2: [job(21), job(22, status="in_progress"), job(23, labels=("self-hosted", "linux", "x64", "esi", "gpu"))]}
    live = {"pgdt-esi-a": NOW - 60}                                                                  # one container, its runner not busy yet
    runners = [{"id": 5, "name": "pgdt-esi-a", "status": "online", "busy": False}]
    gh, docker = FakeGitHub(runs, jobs, runners), FakeDocker(live)
    rc, out = scale(gh, docker, key)
    assert rc == 0
    # queued jobs a pool runner can take: 11, 12, 21 (13 is another pool's, 23 wants a label the pool lacks); one idle container covers one
    assert len(docker.verbs("run")) == 2 and len(gh.made("POST", "generate-jitconfig")) == 2
    body = gh.made("POST", "generate-jitconfig")[0][3]
    assert body["labels"] == ["self-hosted", "linux", "x64", "esi"] and body["runner_group_id"] == 3 and body["name"].startswith("pgdt-esi-")
    assert re.search(r"\bpoll label=esi queued=3 running=1 busy=0 to_start=2 started=2\b", out), out
    assert re.search(r"\bpoll label=esi-db queued=0 running=0 busy=0 to_start=0 started=0\b", out), out
    gh2, docker2 = FakeGitHub(runs, jobs, runners), FakeDocker(live)
    assert scale(gh2, docker2, key, "--max-runners", "2")[0] == 0
    assert len(docker2.verbs("run")) == 1                                                             # the maximum holds


def test_a_run_the_status_lists_leave_out_is_still_read_from_the_newest_runs(key):
    runs = [run_job(1) | {"_hidden": True}, run_job(2, status="completed") | {"_hidden": True}]
    jobs = {1: [job(11), job(12, status="completed")], 2: [job(21)]}
    gh, docker = FakeGitHub(runs, jobs), FakeDocker()
    rc, out = scale(gh, docker, key)
    assert rc == 0 and len(docker.verbs("run")) == 1, out            # job 11 only: a completed run is not read
    assert re.search(r"\bpoll label=esi queued=1 ", out), out


def test_a_job_queued_past_the_limit_with_no_idle_online_runner_is_logged_stale_and_gets_one_runner(key):
    old = {"created_at": _stamp(NOW - 11 * 60)}
    runs = [run_job(1)]
    jobs = {1: [job(11) | old]}
    live = {"pgdt-esi-a": NOW - 600}                                  # a container whose runner never came online: it covers the job
    gh, docker = FakeGitHub(runs, jobs, [{"id": 5, "name": "pgdt-esi-a", "status": "offline", "busy": False}]), FakeDocker(live)
    rc, out = scale(gh, docker, key)
    assert rc == 0 and re.search(r"\bstale label=esi job=11 ", out), out
    assert len(docker.verbs("run")) == 1
    # an idle online runner, or a job younger than the limit, starts nothing and says nothing
    online = [{"id": 5, "name": "pgdt-esi-a", "status": "online", "busy": False}]
    gh2, docker2 = FakeGitHub(runs, jobs, online), FakeDocker(live)
    assert " stale label=" not in scale(gh2, docker2, key)[1] and not docker2.verbs("run")
    young = {1: [job(11) | {"created_at": _stamp(NOW - 5 * 60)}]}
    gh3, docker3 = FakeGitHub(runs, young, runners=[]), FakeDocker(live)
    assert " stale label=" not in scale(gh3, docker3, key)[1]


def test_the_stale_limit_is_a_flag_and_a_job_is_logged_stale_once(key):
    jobs = {1: [job(11) | {"created_at": _stamp(NOW - 120)}]}
    gh, docker = FakeGitHub([run_job(1)], jobs), FakeDocker()
    assert " stale label=" not in scale(gh, docker, key)[1]
    refused = set()
    cfg = sc.parse(["--stale-minutes", "1", "--once"], {})
    gh = FakeGitHub([run_job(1)], jobs)
    gh_api = sc.GitHub(sc.InstallationToken(1, 2, key, ["power-grid-digital-twin"], sign=fake_sign, call=gh), gh)
    docker = sc.Docker("docker", FakeDocker({"pgdt-esi-a": NOW - 9}), {})
    for _ in range(2):
        sc.poll(cfg, gh_api, docker, refused, lambda: NOW)
    assert ("stale", 11) in refused and len(gh.made("POST", "generate-jitconfig")) == 1


# ---- fork safety


def test_runs_from_a_fork_or_another_repository_get_no_runner_and_are_logged_once(key):
    runs = [run_job(1, head="someone/power-grid-digital-twin", event="pull_request"), run_job(2, head=None),
            run_job(3, base=f"{ORG}/pgdt-ops"), run_job(4, head="someone/power-grid-digital-twin", event="workflow_run")]
    jobs = {n: [job(n * 10)] for n in (1, 2, 3, 4)}
    gh, docker = FakeGitHub(runs, jobs), FakeDocker()
    cfg = sc.parse(["--docker", "docker"], {})
    refused, logged = set(), io.StringIO()
    old = sys.stdout
    sys.stdout = logged
    try:
        for _ in range(2):
            assert sc.queued_jobs(sc.GitHub(sc.InstallationToken(1, 2, key, ["power-grid-digital-twin"], sign=fake_sign, call=gh), gh),
                                  cfg.repositories, cfg.labels, refused) == {"esi-db": [], "esi": []}
    finally:
        sys.stdout = old
    assert not gh.made("GET", "/jobs")                                                               # without `foreign`, a refused run's jobs are not read
    lines = [ln for ln in logged.getvalue().splitlines() if " refuse " in ln]
    assert len(lines) == 4, lines                                                                   # once each, over two polls
    assert any("event=pull_request" in ln and "fork" in ln for ln in lines)
    rc, _ = scale(gh, docker, key)
    assert rc == 0 and not docker.verbs("run") and not gh.made("POST", "generate-jitconfig")


FORK = "someone/power-grid-digital-twin"


def test_a_fork_s_queued_job_holds_the_label_no_runner_is_registered_and_the_idle_containers_stop(key):
    """A JIT runner takes the next queued job its labels match, not the one it was started for: while a fork's job a pool runner could
    take is queued, the pool gets no JIT configuration, even for this repository's own queued job, and its idle containers, which would
    take the fork's job, are stopped; the busy one is left to finish."""
    runs = [run_job(1), run_job(2, head=FORK, event="pull_request"), run_job(3, head=FORK, event="workflow_run", status="in_progress")]
    jobs = {1: [job(11)], 2: [job(21)],
            3: [job(31, status="completed"), job(32, labels=("ubuntu-latest",))]}                       # a hosted job: no pool runner takes it
    live = {"pgdt-esi-idle": NOW - 20, "pgdt-esi-busy": NOW - 20}
    runners = [{"id": 5, "name": "pgdt-esi-idle", "status": "online", "busy": False},
               {"id": 6, "name": "pgdt-esi-busy", "status": "online", "busy": True}]
    for poll_no in range(2):
        gh, docker = FakeGitHub(runs, jobs, [dict(r) for r in runners]), FakeDocker(live if poll_no == 0 else {"pgdt-esi-busy": NOW - 20})
        rc, out = scale(gh, docker, key)
        assert rc == 0, out
        assert not gh.made("POST", "generate-jitconfig") and not docker.verbs("run")               # no JIT configuration while held
        assert [a[-1] for a, _ in docker.verbs("stop")] == (["pgdt-esi-idle"] if poll_no == 0 else []), docker.verbs("stop")  # never the busy one
        assert out.count(" hold ") == 1 and "label=esi " in out and "job=21" in out and "run=2" in out
        assert re.search(rf"\bpoll label=esi queued=1 running=1 busy=1 to_start=0 started=0 stopped={1 - poll_no} held=1\b", out), out
        assert re.search(r"\bpoll label=esi-db queued=0 running=0 busy=0 to_start=0 started=0 stopped=0 held=0\b", out), out  # not held


def test_a_hold_is_logged_once_and_lifts_when_the_fork_s_job_leaves_the_queue(key):
    cfg = sc.parse(["--docker", "docker", "--label", "esi"], {})
    refused = set()

    def one_round(fork_status):
        fake = FakeGitHub([run_job(1), run_job(2, head=FORK, event="pull_request")], {1: [job(11)], 2: [job(21, status=fork_status)]})
        out, old = io.StringIO(), sys.stdout
        sys.stdout = out
        try:
            sc.poll(cfg, sc.GitHub(sc.InstallationToken(1, 2, key, ["power-grid-digital-twin"], sign=fake_sign, call=fake, clock=lambda: NOW), fake),
                    sc.Docker("docker", FakeDocker(), {}), refused, lambda: NOW)
        finally:
            sys.stdout = old
        return out.getvalue(), len(fake.made("POST", "generate-jitconfig"))

    first, second, after = one_round("queued"), one_round("queued"), one_round("cancelled")
    assert first[0].count(" hold ") == 1 and " hold " not in second[0] and (first[1], second[1]) == (0, 0)
    assert after[1] == 1                                                                              # the fork's job gone, the label's job gets its runner


def test_a_fork_s_esi_db_job_holds_esi_db_whatever_its_name_and_esi_goes_on(key, creds):
    """An esi-db runner takes any queued job labelled esi-db, not only the database job it was started for: a fork's job of that label
    holds esi-db, even one named as no database job is, and its idle container is stopped; esi is not held and starts its own job's
    runner."""
    runs = [run_job(1), run_job(2, head=FORK, event="pull_request")]
    jobs = {1: [job(11), db_job(12)], 2: [db_job(21, name="anything")]}
    live = {"pgdt-esi-db-idle": NOW - 20}
    runners = [{"id": 5, "name": "pgdt-esi-db-idle", "status": "online", "busy": False}]
    gh, docker = FakeGitHub(runs, jobs, runners), FakeDocker(live)
    rc, out = scale(gh, docker, key, creds=creds)
    assert rc == 0, out
    assert [a[-1] for a, _ in docker.verbs("stop")] == ["pgdt-esi-db-idle"]
    assert [a[a.index("--label") + 1].split("=", 1)[1] for a, _ in docker.verbs("run")] == ["esi"]  # esi-db gets no runner while held
    assert out.count(" hold ") == 1 and "hold label=esi-db " in out and "job=21" in out
    assert re.search(r"\bpoll label=esi-db queued=1 running=0 busy=0 to_start=0 started=0 stopped=1 held=1\b", out), out
    assert re.search(r"\bpoll label=esi queued=1 running=0 busy=0 to_start=1 started=1 stopped=0 held=0\b", out), out


def test_a_pool_container_running_a_fork_s_job_is_stopped_and_no_other(key):
    runs = [run_job(2, head=FORK, event="pull_request", status="in_progress")]
    jobs = {2: [job(21, status="in_progress") | {"runner_name": "pgdt-esi-took-it"},
                job(22, status="in_progress") | {"runner_name": "GitHub Actions 7"}]}                  # a hosted runner: not the pool's
    live = {"pgdt-esi-took-it": NOW - 40, "pgdt-esi-own": NOW - 40}
    runners = [{"id": 5, "name": "pgdt-esi-took-it", "status": "online", "busy": True},
               {"id": 6, "name": "pgdt-esi-own", "status": "online", "busy": True}]
    fake, docker = FakeGitHub(runs, jobs, runners), FakeDocker(live)
    rc, out = scale(fake, docker, key, "--label", "esi")
    assert rc == 0, out
    assert [a[-1] for a, _ in docker.verbs("stop")] == ["pgdt-esi-took-it"]
    assert re.search(r"\bstop name=pgdt-esi-took-it repository=\S+ run=2 job=21 why=", out), out
    fake2, docker2 = FakeGitHub(runs, jobs, runners), FakeDocker(live)
    assert scale(fake2, docker2, key, "--label", "esi", "--dry-run")[0] == 0 and not docker2.verbs("stop")   # a dry run says it, and stops nothing


def test_only_repositories_of_the_organisation_are_accepted(key, capsys):
    assert sc.main(["--once", "--repositories", "other-org/x"], environ={sc.KEY_ENV: str(key)}, call=FakeGitHub(), sign=fake_sign) == 2
    assert "refused" in capsys.readouterr().err


# ---- no secret on a command line or in the log


def test_no_secret_is_in_the_argv_of_any_docker_call_or_in_the_log(key):
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11), job(12)]}), FakeDocker()
    rc, out = scale(gh, docker, key)
    assert rc == 0 and len(docker.verbs("run")) == 2
    for argv, _env in docker.calls:
        flat = " ".join(argv)
        assert JIT not in flat and TOKEN not in flat and "Bearer" not in flat, argv
        assert not any(a in ("-v", "--volume", "--privileged") or "docker.sock" in a for a in argv), argv
    for argv, env in docker.verbs("run"):
        assert [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"] == [meta_mount(key)], argv           # the meta copy alone
        assert argv[argv.index("--env") + 1] == sc.JIT_ENV                                          # the name only
        assert env[sc.JIT_ENV].startswith(JIT) and env["DOCKER_HOST"].startswith("unix://")
        assert "--rm" in argv and "--detach" in argv and argv[-1] == sc.IMAGE
        assert f"--label={sc.POOL_LABEL_KEY}=esi" in " ".join(argv).replace("--label ", "--label=")
        assert any(a.startswith("--cpus=") for a in argv) and any(a.startswith("--memory=") for a in argv)
        assert f"{sc.CPUS_ENV}={sc.CPUS}" in argv, "a job reads its CPU quota from the environment, not from nproc"
    for _argv, env in docker.verbs("ps"):
        assert sc.JIT_ENV not in env                                                                  # only the run that needs it gets it
    assert JIT not in out and TOKEN not in out and "Bearer" not in out and "eyJ" not in out
    assert fake_sign.inputs and not any(i in out for i in fake_sign.inputs)                           # nor the JWT


def test_the_container_caps_are_the_agent_sandboxs():
    conf = json.loads((ROOT / ".devcontainer" / "devcontainer.json").read_text(encoding="utf-8"))
    assert list(sc.CONTAINER_CAPS) == conf["runArgs"]


# ---- dry run, reaping, a failed start


def test_dry_run_starts_stops_and_deletes_nothing_and_says_what_it_would(key):
    live = {"pgdt-esi-old": NOW - sc.MAX_AGE_S - 1}
    runners = [{"id": 7, "name": "pgdt-esi-gone", "status": "offline", "busy": False}]
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11), job(12)]}, runners), FakeDocker(live)
    rc, out = scale(gh, docker, key, "--dry-run")
    assert rc == 0
    assert [a[1] for a, _ in docker.calls] == ["ps", "ps"]                                          # one per label
    assert not gh.made("POST", "generate-jitconfig") and not gh.made("DELETE", "") and not gh.made("GET", "/meta")
    assert not (key.parent / "runner-pool").exists()                                                # nor writes the meta copy
    assert out.count(" would-start ") == 2 and " would-stop name=pgdt-esi-old" in out and " would-delete runner=pgdt-esi-gone" in out


def test_old_containers_are_stopped_and_offline_pool_runners_without_a_container_are_deleted(key):
    live = {"pgdt-esi-old": NOW - sc.MAX_AGE_S - 5, "pgdt-esi-young": NOW - 30}
    runners = [{"id": 1, "name": "pgdt-esi-gone", "status": "offline", "busy": False},           # its container died: deleted
               {"id": 2, "name": "pgdt-esi-young", "status": "offline", "busy": False},          # not connected yet: kept
               {"id": 3, "name": "windows-unit-1", "status": "offline", "busy": False},      # not the pool's: never touched
               {"id": 4, "name": "pgdt-esi-old", "status": "online", "busy": True}]
    gh, docker = FakeGitHub([], {}, runners), FakeDocker(live)
    rc, out = scale(gh, docker, key)
    assert rc == 0
    assert [a[-1] for a, _ in docker.verbs("stop")] == ["pgdt-esi-old"]
    assert [c[1] for c in gh.made("DELETE", "")] == [f"/orgs/{ORG}/actions/runners/1"]


def test_a_runner_github_will_not_delete_neither_stops_the_round_nor_floods_the_log(key, monkeypatch):
    # A container died mid-job: GitHub shows its runner offline and still busy, and refuses the delete with HTTP 422 (2026-12-02).
    runners = [{"id": 7, "name": "pgdt-esi-dead", "status": "offline", "busy": True}]
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11)]}, runners, busy_ids={7}), FakeDocker()
    rc, out = scale(gh, docker, key)
    assert rc == 0, out
    assert len(gh.made("POST", "generate-jitconfig")) == 1, "the queued job still gets a runner"
    assert out.count(" delete-refused ") == 1 and " error " not in out
    cfg = sc.parse(["--docker", "docker"], {})
    held, lines = set(), []
    monkeypatch.setattr(sc, "log", lambda action, **f: lines.append(action))
    for _ in range(3):
        sc.poll(cfg, sc.GitHub(sc.InstallationToken(cfg.app_id, cfg.installation, key, ["power-grid-digital-twin"], sign=fake_sign, call=gh,
                                                       clock=lambda: NOW), gh),
                sc.Docker("docker", FakeDocker(), {"DOCKER_HOST": "unix:///run/user/1000/docker.sock"}), set(), lambda: NOW, held)
    assert lines.count("delete-refused") == 1 and held == {7}, "logged once, tried again every round"


def test_a_runner_whose_container_does_not_start_is_deleted_again(key):
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11)]}), FakeDocker(fail_run=True)
    rc, out = scale(gh, docker, key)
    assert rc == 0 and len(gh.made("POST", "generate-jitconfig")) == 1
    assert [c[1] for c in gh.made("DELETE", "")] == ["/orgs/Zetrach-Solution/actions/runners/901"]
    assert " start-failed " in out and JIT not in out


def test_a_failed_poll_is_logged_and_once_exits_1_without_the_message_carrying_a_secret(key):
    def broken(method, url, auth, body=None):
        raise sc.as_app.AppError(f"[as_app] {method} {url.replace(sc.as_app.API, '')}: HTTP 401 Unauthorized")
    rc, out = scale(broken, FakeDocker(), key)
    assert rc == 1 and " error " in out and "HTTP 401" in out


class _Stop(Exception):
    """Ends the scaler's endless loop from its sleep, after the polls a test wants."""


def loop(gh, docker, key, polls):
    """`polls` rounds of the scaler's loop (no --once) with the stand-ins; returns (the pauses between them, standard output)."""
    pauses, out, old = [], io.StringIO(), sys.stdout

    def sleep(s):
        pauses.append(s)
        if len(pauses) >= polls:
            raise _Stop
    sys.stdout = out
    env = {sc.KEY_ENV: str(key), sc.STATE_ENV: str(key.parent / "runner-pool")}
    try:
        with pytest.raises(_Stop):
            sc.main(["--docker", "docker"], environ=env, run=docker, sleep=sleep, clock=lambda: NOW, call=gh, sign=fake_sign)
    finally:
        sys.stdout = old
    return pauses, out.getvalue()


class ThroughTheRequest:
    """A stand-in whose reads of the organisation's runners go through as_app's own request (_call), over a urlopen that raises
    fail(), while `failing` is above 0; every other call is the FakeGitHub's."""

    def __init__(self, fake, fail, monkeypatch, failing):
        def urlopen(req, timeout=None):
            raise fail()
        monkeypatch.setattr(sc.as_app.urllib.request, "urlopen", urlopen)
        self.fake, self.failing = fake, failing

    def __call__(self, method, url, auth, body=None):
        if method == "GET" and "/orgs/" in url and url.split("?", 1)[0].endswith("/actions/runners") and self.failing:
            self.failing -= 1
            return sc.as_app._call(method, url, auth, body, sleep=lambda s: None)
        return self.fake(method, url, auth, body)


@pytest.mark.parametrize("fail", [
    lambda: http.client.IncompleteRead(b'{"runners": [', 4096),       # 2026-12-04, 00:53Z: the answer after a 502, cut short
    lambda: http.client.RemoteDisconnected("Remote end closed connection without response"),
    lambda: ConnectionResetError(104, "Connection reset by peer"),
    lambda: TimeoutError("The read operation timed out"),
    lambda: urllib.error.URLError("temporary failure in name resolution"),
    lambda: urllib.error.HTTPError("u", 502, "Bad Gateway", {}, None),
    lambda: urllib.error.HTTPError("u", 503, "Service Unavailable", {}, None),
    lambda: urllib.error.HTTPError("u", 429, "Too Many Requests", {}, None),
], ids=["IncompleteRead", "RemoteDisconnected", "ConnectionReset", "Timeout", "URLError", "HTTP 502", "HTTP 503", "HTTP 429"])
def test_a_transient_github_failure_is_one_line_and_the_loop_goes_on_with_a_capped_backoff_a_good_poll_resets(key, monkeypatch, fail):
    docker = FakeDocker()
    call = ThroughTheRequest(FakeGitHub([run_job(1)], {1: [job(11)]}), fail, monkeypatch, failing=5)
    pauses, out = loop(call, docker, key, 6)
    assert call.failing == 0
    assert pauses == [30, 60, 120, 240, 240, sc.INTERVAL_S] and sc.BACKOFF_MAX_S == 240
    lines = [x for x in out.splitlines() if " transient " in x]
    assert len(lines) == 5 and all(" retry_s=" in x for x in lines) and " error " not in out
    assert "Traceback" not in out and TOKEN not in out
    assert " poll " in out and len(docker.verbs("run")) == 1     # the good poll started the queued job's runner


def test_a_transient_failure_after_a_good_poll_waits_twice_the_interval_again(key):
    fake, rounds = FakeGitHub([run_job(1)], {1: [job(11)]}), []

    def call(method, url, auth, body=None):
        if method == "GET" and url.split("?", 1)[0].endswith(f"/orgs/{ORG}/actions/runners"):
            rounds.append(url)
            if len(rounds) in (1, 2, 4):
                raise sc.as_app.AppError(f"[as_app] GET /orgs/{ORG}/actions/runners: HTTP 502 Bad Gateway", transient=True)
        return fake(method, url, auth, body)
    pauses, _ = loop(call, FakeDocker(), key, 5)
    assert pauses == [30, 60, sc.INTERVAL_S, 30, sc.INTERVAL_S]


@pytest.mark.parametrize("code,reason", [(401, "Unauthorized"), (403, "Forbidden"), (404, "Not Found")])
def test_a_4xx_but_429_is_not_transient_an_error_line_with_no_backoff_and_once_exits_1(key, monkeypatch, code, reason):
    def fail():
        return urllib.error.HTTPError("u", code, reason, {}, None)
    call = ThroughTheRequest(FakeGitHub([run_job(1)], {1: [job(11)]}), fail, monkeypatch, failing=99)
    pauses, out = loop(call, FakeDocker(), key, 3)
    assert pauses == [sc.INTERVAL_S] * 3
    assert out.count(" error ") == 3 and f"HTTP {code}" in out and " transient " not in out
    rc, out = scale(call, FakeDocker(), key)
    assert rc == 1 and " error " in out and f"HTTP {code}" in out


def test_once_still_exits_1_after_a_transient_failure(key, monkeypatch):
    call = ThroughTheRequest(FakeGitHub([run_job(1)], {1: [job(11)]}), lambda: http.client.IncompleteRead(b"", 10), monkeypatch, failing=1)
    rc, out = scale(call, FakeDocker(), key)
    assert rc == 1 and " transient " in out and "IncompleteRead" in out


def test_the_request_marks_a_5xx_429_and_the_network_transient_and_any_other_4xx_not(monkeypatch):
    def outcome(err):
        def urlopen(req, timeout=None):
            raise err
        monkeypatch.setattr(sc.as_app.urllib.request, "urlopen", urlopen)
        with pytest.raises(sc.as_app.AppError) as e:
            sc.as_app._call("GET", sc.as_app.API + "/x", "Bearer j", sleep=lambda s: None)
        return e.value.transient
    for err in (http.client.IncompleteRead(b"", 1), http.client.RemoteDisconnected("closed"), ConnectionError("reset"),
                TimeoutError("slow"), urllib.error.URLError("down")):
        assert outcome(err) is True, type(err).__name__
    for code in (500, 502, 503, 504, 429):
        assert outcome(urllib.error.HTTPError("u", code, "x", {}, None)) is True, code
    for code in (400, 401, 403, 404, 422):
        assert outcome(urllib.error.HTTPError("u", code, "x", {}, None)) is False, code
    assert sc.as_app.AppError("a refusal").transient is False


def test_a_missing_key_is_refused_before_anything_runs(tmp_path, capsys):
    gh, docker = FakeGitHub(), FakeDocker()
    assert sc.main(["--once"], environ={sc.KEY_ENV: str(tmp_path / "none.pem")}, run=docker, call=gh, sign=fake_sign) == 2
    assert not gh.calls and not docker.calls and "names no file" in capsys.readouterr().err


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX's")
def test_a_key_others_may_read_is_refused(key):
    key.chmod(0o644)
    with pytest.raises(sc.ScalerError, match="chmod 600"):
        sc.key_file({sc.KEY_ENV: str(key)})


# ---- the unit, the entry point, the host's Python


def test_the_unit_renders_as_a_long_running_user_service_that_runs_the_package(capsys):
    declared = ht.load(ht.DECLARED)
    units = ht.user_host_units(declared)
    assert units["pgdt-runner-scaler.service"][0] == "runner pool scaler"
    rc = ht.main(["render", "pgdt-runner-scaler.service"])
    text = capsys.readouterr().out
    assert rc == 0 and text == units["pgdt-runner-scaler.service"][1] and not ht.PLACEHOLDER.search(text)
    lines = text.splitlines()
    for want in ("Type=simple", "Restart=on-failure", "Environment=DOCKER_HOST=unix://%t/docker.sock",
                 "Environment=PGDT_RUNNER_APP_KEY=%h/.config/pgdt/runner-app.pem", "WorkingDirectory=%h/pgdt/repo", "WantedBy=default.target",
                 f"Environment={sc.DATABASE_DIR_ENV}=%h/{'/'.join(sc.DATABASE_DIR_DEFAULT)}"):
        assert want in lines, want
    run = next(ln for ln in lines if ln.startswith("ExecStart="))
    assert run.startswith("ExecStart=/usr/bin/python3 ") and " -m orchestration.runners" in run and "--dry-run" not in run
    assert (ROOT / "orchestration" / "runners" / "__main__.py").is_file()
    installer = (ROOT / "orchestration" / "host" / "install_user_env.sh").read_text(encoding="utf-8")
    assert "pgdt-runner-scaler.service" in re.search(r'^  \[user\]="([^"]+)"', installer, re.M).group(1).split()   # ROLE_UNITS, the role user


@pytest.mark.parametrize("change, message", [
    (lambda s: s["units"].update({"pgdt-sample-svc.service": "[Service]\nWorkingDirectory=${PGDT_DAG_STATE_DIR}\n"}), "names a placeholder"),
    (lambda s: s["units"].update({"pgdt-sample-svc.timer": "[Timer]\nOnCalendar=daily\n"}), "has no timer"),
    (lambda s: s.update({"schedule": "daily"}), "needs exactly"),
])
def test_a_malformed_user_host_service_is_refused(tmp_path, change, message):
    doc = yaml.safe_load(ht.DECLARED.read_text(encoding="utf-8"))
    service = {"command": "a sample", "units": {"pgdt-sample-svc.service": "[Service]\nType=simple\n"}}
    doc[ht.USER_HOST_SERVICES] = {"sample service": service}
    p = tmp_path / "good.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    assert list(ht.user_host_units(ht.load(p)))[-1] == "pgdt-sample-svc.service"
    change(service)
    p = tmp_path / "bad.yaml"
    p.write_text(yaml.safe_dump(doc), encoding="utf-8")
    with pytest.raises(ValueError, match=re.escape(message)):
        ht.load(p)


@pytest.mark.parametrize("rel", ["orchestration/runners/scaler.py", "orchestration/runners/__main__.py", "governance/as_app.py"])
def test_the_scaler_parses_as_the_hosts_python_3_10(rel):
    ast.parse((ROOT / rel).read_text(encoding="utf-8"), rel, feature_version=(3, 10))


def test_the_scaler_imports_only_the_standard_library():
    """It is no new entry point either: the no-new-entry-point hook of .pre-commit-config.yaml reads orchestration/runners/."""
    tree = ast.parse((ROOT / "orchestration" / "runners" / "scaler.py").read_text(encoding="utf-8"))
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods <= set(sys.stdlib_module_names) | {"__future__"}, mods


@pytest.mark.skipif(BASH is None, reason="no usable bash")
def test_the_entrypoint_parses_runs_the_allowlist_first_and_never_prints_the_configuration():
    text = (ROOT / "orchestration" / "runners" / "entrypoint.sh").read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n") and "\nset -euo pipefail\n" in text and "\r" not in text
    r = subprocess.run([BASH, "-n"], input=text, capture_output=True, text=True, encoding="utf-8")
    assert r.returncode == 0, r.stderr
    code = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    assert code.index("sudo -n /usr/local/bin/egress-allowlist.sh") < code.index("exec ./run.sh")
    assert not [ln for ln in code if "echo" in ln and "$ACTIONS_RUNNER_INPUT_JITCONFIG" in ln]
    assert "--jitconfig" not in text                                                                 # read from the environment, not argv


# ---- the database job's runners (label esi-db)


def db_job(job_id, name=None, status="queued"):
    j = job(job_id, labels=("self-hosted", "linux", "x64", "esi-db"), status=status)
    j["name"] = sc.DATABASE_JOB if name is None else name
    return j


def test_the_two_labels_never_take_each_others_jobs():
    esi, db = ["self-hosted", "linux", "x64", "esi"], ["self-hosted", "linux", "x64", "esi-db"]
    assert sc.takes(esi, "esi") and sc.takes(db, "esi-db")
    assert not sc.takes(esi, "esi-db") and not sc.takes(db, "esi")
    assert not sc.takes([*esi, "esi-db"], "esi") and not sc.takes([*esi, "esi-db"], "esi-db")        # a job asking for both gets neither
    assert sc.parse([], {}).labels == ["esi-db", "esi"] and sc.parse(["--label", "esi"], {}).labels == ["esi"]


def test_only_a_database_runner_joins_the_network_and_gets_the_read_only_files_by_a_read_only_mount(key, creds):
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11), db_job(12)]}), FakeDocker()
    rc, out = scale(gh, docker, key, creds=creds)
    assert rc == 0, out
    runs = {a[a.index("--label") + 1].split("=", 1)[1]: (a, e) for a, e in docker.verbs("run")}
    assert set(runs) == {"esi", "esi-db"}
    bodies = {c[3]["name"].rsplit("-", 2)[0]: c[3]["labels"] for c in gh.made("POST", "generate-jitconfig")}
    assert bodies == {"pgdt-esi-db": ["self-hosted", "linux", "x64", "esi-db"], "pgdt-esi": ["self-hosted", "linux", "x64", "esi"]}
    db_argv, db_env = runs["esi-db"]
    assert db_argv[db_argv.index("--network") + 1] == "pgdt-dev"
    mounts = [db_argv[i + 1] for i, a in enumerate(db_argv) if a == "--mount"]
    assert mounts == [meta_mount(key), f"type=bind,source={creds},target=/etc/pgdt/ci-ro,readonly"]
    assert f"{sc.DSN_FILE_ENV}=/etc/pgdt/ci-ro/dsn" in db_argv
    esi_argv, _ = runs["esi"]
    assert not any(a in ("-v", "--volume", "--network", "--net") or "ci-ro" in a or "pgdt-dev" in a for a in esi_argv), esi_argv
    assert [esi_argv[i + 1] for i, a in enumerate(esi_argv) if a == "--mount"] == [meta_mount(key)]
    for argv, env in docker.verbs("run"):
        assert DB_SECRET not in " ".join(argv) and DB_SECRET not in " ".join(env.values())                     # the password is never read
        assert "pgpass" not in " ".join(argv)
    assert DB_SECRET not in out and " refuse-start " not in out
    assert re.search(r"\bpoll label=esi-db queued=1 running=0 busy=0 to_start=1 started=1\b", out), out


def test_run_argv_gives_the_database_to_the_database_label_and_to_no_other():
    argv = sc.Docker.run_argv("pgdt-esi-db-x", "pgdt-runner", "esi-db", NOW, database="/home/a/.config/pgdt/dev-db/runner")
    assert "--network" in argv and argv[-1] == "pgdt-runner"
    with pytest.raises(sc.ScalerError, match="only to it"):
        sc.Docker.run_argv("pgdt-esi-x", "pgdt-runner", "esi", NOW, database="/home/a/.config/pgdt/dev-db/runner")
    with pytest.raises(sc.ScalerError, match="only to it"):
        sc.Docker.run_argv("pgdt-esi-db-x", "pgdt-runner", "esi-db", NOW)


@pytest.mark.parametrize("fault", ["missing", "extra file", "the folder itself", "comma"])
def test_a_database_folder_that_is_not_exactly_the_two_files_is_refused_once_and_the_other_label_still_starts(key, creds, tmp_path, fault):
    folder = creds
    if fault == "missing":
        folder = tmp_path / "none"
    elif fault == "extra file":
        (creds / "superuser").write_text("x\n", encoding="utf-8")
    elif fault == "the folder itself":
        folder = creds.parent                                                                         # the secrets folder, superuser and all
        (folder / "superuser").write_text("x\n", encoding="utf-8")
    else:
        folder = tmp_path / "a,b"
        folder.mkdir()
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11), db_job(12)]}), FakeDocker()
    rc, out = scale(gh, docker, key, creds=folder)
    assert rc == 0, out
    assert [c[3]["labels"][-1] for c in gh.made("POST", "generate-jitconfig")] == ["esi"]           # no JIT configuration for the refused one
    assert [a[a.index("--label") + 1] for a, _ in docker.verbs("run")] == [f"{sc.POOL_LABEL_KEY}=esi"]
    assert out.count(" refuse-start label=esi-db ") == 1
    cfg = sc.parse(["--docker", "docker"], {sc.DATABASE_DIR_ENV: str(folder)})
    said = set()
    for _ in range(3):
        sc.poll(cfg, sc.GitHub(sc.InstallationToken(cfg.app_id, cfg.installation, key, ["power-grid-digital-twin"], sign=fake_sign, call=gh,
                                                       clock=lambda: NOW), gh),
                sc.Docker("docker", FakeDocker(), {}), set(), lambda: NOW, set(), said)
    assert len(said) == 1, "logged once, checked again every round"


@pytest.mark.skipif(os.name != "posix", reason="file modes and links are POSIX's here")
@pytest.mark.parametrize("fault", ["secrets folder open", "file writable", "link"])
def test_a_database_folder_others_could_reach_or_change_is_refused(creds, fault):
    if fault == "secrets folder open":
        creds.parent.chmod(0o755)
    elif fault == "file writable":
        (creds / "pgpass").chmod(0o666)
    else:
        (creds / "pgpass").unlink()
        (creds.parent / "superuser").write_text("x\n", encoding="utf-8")
        (creds / "pgpass").symlink_to(creds.parent / "superuser")
    with pytest.raises(sc.ScalerError):
        sc.database_credentials(creds)


def test_the_database_runners_have_their_own_cap_within_the_total(key, creds):
    jobs = {1: [db_job(10 + i) for i in range(5)] + [job(20 + i) for i in range(20)]}
    gh, docker = FakeGitHub([run_job(1)], jobs), FakeDocker()
    assert scale(gh, docker, key, creds=creds)[0] == 0
    labels = [a[a.index("--label") + 1].split("=", 1)[1] for a, _ in docker.verbs("run")]
    assert labels.count("esi-db") == sc.MAX_DATABASE_RUNNERS == 2 and labels.count("esi") == sc.MAX_RUNNERS - 2 and len(labels) == 16
    gh2, docker2 = FakeGitHub([run_job(1)], jobs), FakeDocker({"pgdt-esi-a": NOW - 5, "pgdt-esi-b": NOW - 5, "pgdt-esi-c": NOW - 5})
    assert scale(gh2, docker2, key, "--max-runners", "4", creds=creds)[0] == 0
    labels = [a[a.index("--label") + 1].split("=", 1)[1] for a, _ in docker2.verbs("run")]
    assert labels == ["esi-db"], labels                                                               # three running leave room for one


def test_a_database_runner_whose_container_runs_is_never_deleted_for_the_other_label(key, creds):
    # pgdt-esi- is also the start of pgdt-esi-db-: a runner is told apart by its container, not its name
    live = {"pgdt-esi-db-young": NOW - 30}
    runners = [{"id": 1, "name": "pgdt-esi-db-young", "status": "offline", "busy": False},
               {"id": 2, "name": "pgdt-esi-db-gone", "status": "offline", "busy": False}]
    gh, docker = FakeGitHub([], {}, runners), FakeDocker(live)
    assert scale(gh, docker, key, creds=creds)[0] == 0
    assert [c[1] for c in gh.made("DELETE", "")] == [f"/orgs/{ORG}/actions/runners/2"]


def test_the_database_constants_are_their_sources():
    sys.path.insert(0, str(ROOT / "db"))
    import dev_database as dd

    from dt.db import client
    assert sc.DATABASE_NETWORK == dd.DEVDB.network and sc.DSN_FILE_ENV == client.READ_ONLY_DSN_SETTING
    assert sc.DATABASE_DIR_DEFAULT == (*dd.DEVDB.dir_default, dd.RUNNER) and sc.DATABASE_FILES == dd.RUNNER_FILES
    allowlist = (ROOT / ".devcontainer" / "egress-allowlist.sh").read_text(encoding="utf-8")
    assert f"\nDATABASE_DIR={sc.DATABASE_MOUNT}\n" in allowlist and f"\nDATABASE_HOST={dd.DEVDB.container}\n" in allowlist
    assert "\nDATABASE_PORT=5432\n" in allowlist
    entry = (ROOT / "orchestration" / "runners" / "entrypoint.sh").read_text(encoding="utf-8")
    assert f"if [ -d {sc.DATABASE_MOUNT} ]; then" in entry and f"install -m 0600 {sc.DATABASE_MOUNT}/pgpass" in entry


@pytest.mark.skipif(BASH is None, reason="no usable bash")
def test_the_entrypoint_copies_the_password_file_for_libpq_after_the_allowlist_and_never_prints_it():
    code = [ln.strip() for ln in (ROOT / "orchestration" / "runners" / "entrypoint.sh").read_text(encoding="utf-8").splitlines()
            if not ln.lstrip().startswith("#")]
    allow, copy, run = (code.index(x) for x in ("sudo -n /usr/local/bin/egress-allowlist.sh",
                                                 'install -m 0600 /etc/pgdt/ci-ro/pgpass "$HOME/.pgpass"', "exec ./run.sh"))
    assert allow < copy < run and 'export PGPASSFILE="$HOME/.pgpass"' in code
    assert not [ln for ln in code if ("cat" in ln.split() or "echo" in ln.split()) and "pgpass" in ln]


def test_the_egress_allowlist_opens_the_database_port_only_for_a_root_owned_mount_in_the_runner_profile():
    text = (ROOT / ".devcontainer" / "egress-allowlist.sh").read_text(encoding="utf-8")
    gate = next(ln for ln in text.splitlines() if ln.startswith('if [ "$runner" = yes ] && [ -d "$DATABASE_DIR" ]'))
    assert '[ ! -L "$DATABASE_DIR" ]' in gate and '"$(stat -c %u "$DATABASE_DIR")" = 0' in gate
    rule = 'iptables -A OUTPUT -d "$a" -p tcp --dport "$DATABASE_PORT" -j ACCEPT'
    assert text.count(rule) == 1 and "ipset add" not in text[text.index("database_addresses=\"$(dig"):text.index("# ---- 2. flush")]
    assert text.index(rule) < text.rindex("iptables -A OUTPUT -j REJECT")                          # before the rest is refused


def test_a_database_runner_is_started_only_for_gates_yml_s_database_job_of_the_repository_s_own_run(key, creds):
    runs = [run_job(1), run_job(2, path=".github/workflows/e2e.yml"), run_job(3), run_job(4, head="someone/power-grid-digital-twin", event="pull_request")]
    jobs = {1: [db_job(11)], 2: [db_job(21)], 3: [db_job(31, name="a job that only asks for the label")],
            4: [db_job(41, status="completed")]}                       # a fork's queued esi-db job would hold the label (fork safety)
    gh, docker = FakeGitHub(runs, jobs), FakeDocker()
    rc, out = scale(gh, docker, key, creds=creds)
    assert rc == 0, out
    assert [c[3]["labels"][-1] for c in gh.made("POST", "generate-jitconfig")] == ["esi-db"]               # run 1's job alone
    assert re.search(r"\bpoll label=esi-db queued=1 ", out), out
    assert out.count(" refuse ") == 3 and "job=21" in out and "job=31" in out and "run=4" in out           # each named once
    assert " hold " not in out                                                                               # a fork's run is read as data only
    assert sc.database_job({"path": ".github/workflows/gates.yml@refs/heads/main"}, {"name": sc.DATABASE_JOB})


def test_the_database_job_s_workflow_and_name_are_gates_yml_s():
    wf = yaml.safe_load((ROOT / sc.DATABASE_WORKFLOW).read_text(encoding="utf-8"))
    assert wf["jobs"]["gates"]["name"] == sc.DATABASE_JOB and wf["jobs"]["gates"]["runs-on"][-1] == sc.DATABASE_LABEL


def test_a_database_runner_is_also_started_for_the_database_agent_job_s_work_job_and_no_other_job_of_it(key, creds):
    agent = ".github/workflows/claude_db.yml"
    runs = [run_job(1, path=agent), run_job(2, path=agent), run_job(3, path=".github/workflows/e2e.yml")]
    jobs = {1: [db_job(11, name=sc.AGENT_WORK_JOB_PREFIX + "447")],
            2: [db_job(21, name="agent job: check and open the pull request for issue #447")],
            3: [db_job(31, name=sc.AGENT_WORK_JOB_PREFIX + "447")]}
    gh, docker = FakeGitHub(runs, jobs), FakeDocker()
    rc, out = scale(gh, docker, key, creds=creds)
    assert rc == 0, out
    assert [c[3]["labels"][-1] for c in gh.made("POST", "generate-jitconfig")] == ["esi-db"]               # run 1's work job alone
    assert re.search(r"\bpoll label=esi-db queued=1 ", out), out
    assert "job=21" in out and "job=31" in out and out.count(" refuse ") == 2
    assert sc.database_job({"path": agent + "@refs/heads/main"}, {"name": sc.AGENT_WORK_JOB_PREFIX + "1"})
    assert not sc.database_job({"path": agent}, {"name": "agent job: check and open the pull request for issue #1"})
    assert not sc.database_job({"path": ".github/workflows/gates.yml"}, {"name": sc.AGENT_WORK_JOB_PREFIX + "1"})


def test_the_database_agent_job_s_work_job_is_named_as_the_scaler_expects():
    wf = yaml.safe_load((ROOT / sc.AGENT_WORKFLOW).read_text(encoding="utf-8"))
    assert wf["jobs"]["work"]["name"].startswith(sc.AGENT_WORK_JOB_PREFIX)
    assert wf["jobs"]["work"]["runs-on"][-1] == sc.DATABASE_LABEL
    assert "publish" not in wf["jobs"]                                       # publish is its own workflow_run workflow, hosted: no database, the App's key
    publish = yaml.safe_load((ROOT / ".github" / "workflows" / "claude_publish.yml").read_text(encoding="utf-8"))
    assert wf["name"] in publish.get("on", publish.get(True))["workflow_run"]["workflows"]
    assert publish["jobs"]["publish"]["runs-on"] == "ubuntu-latest"


def test_a_scaler_for_esi_alone_never_deletes_a_database_runner(key):
    # pgdt-esi- also begins pgdt-esi-db-: the runner is told by the pool label it was registered with, not by its name
    runners = [{"id": 1, "name": "pgdt-esi-db-busy", "status": "offline", "busy": False},
               {"id": 2, "name": "pgdt-esi-gone", "status": "offline", "busy": False},
               {"id": 3, "name": "pgdt-esi-db-unlabelled", "status": "offline", "busy": False, "labels": []}]
    gh, docker = FakeGitHub([], {}, runners), FakeDocker({"pgdt-esi-db-busy": NOW - 30})
    assert scale(gh, docker, key, "--label", "esi")[0] == 0
    assert [c[1] for c in gh.made("DELETE", "")] == [f"/orgs/{ORG}/actions/runners/2"]
    assert sc.pool_label({"name": "pgdt-esi-db-x", "labels": [{"name": "esi-db"}]}) == "esi-db"
    assert sc.pool_label({"name": "pgdt-esi-db-x", "labels": [{"name": "esi"}]}) is None                    # name and label disagree: not ours
    assert sc.pool_label({"name": "pgdt-esi-x", "labels": [{"name": "esi"}]}) == "esi"


# ---- the scaler's copy of GitHub's /meta (RUNBOOK.md, "Runner pool on ESI"; the 2026-12-04 outage)


def meta_mount(key):
    return f"type=bind,source={key.parent / 'runner-pool' / sc.META_FILE},target={sc.META_MOUNT},readonly"


def meta_reads(gh):
    return gh.made("GET", "/meta")


def fresh_gh():
    """A FakeGitHub whose token is already minted, for GitHubMeta alone."""
    gh = FakeGitHub()
    return gh, sc.GitHub(sc.InstallationToken("1", "2", "k", ["power-grid-digital-twin"], sign=fake_sign, call=gh, clock=lambda: NOW), gh)


def test_every_runner_of_either_label_mounts_one_copy_read_with_the_installation_token_once_a_round(key, creds):
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11), job(12), job(13), db_job(14)]}), FakeDocker()
    rc, out = scale(gh, docker, key, creds=creds)
    assert rc == 0, out
    assert len(docker.verbs("run")) == 4 and len(meta_reads(gh)) == 1, "one authenticated read for the round, not one per runner"
    assert meta_reads(gh)[0][2].startswith(f"Bearer {TOKEN}")
    for argv, _ in docker.verbs("run"):
        assert meta_mount(key) in [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"], argv
    copy = key.parent / "runner-pool" / sc.META_FILE
    assert json.loads(copy.read_text(encoding="utf-8")) == META and " meta file=" in out
    gh2, docker2 = FakeGitHub([run_job(1)], {1: [job(11)]}), FakeDocker()
    assert scale(gh2, docker2, key, clock=lambda: NOW + 60)[0] == 0
    assert not meta_reads(gh2) and len(docker2.verbs("run")) == 1, "a copy within the hour is not read again"


def test_no_runner_to_start_reads_no_meta(key):
    gh, docker = FakeGitHub([], {}), FakeDocker()
    assert scale(gh, docker, key)[0] == 0
    assert not meta_reads(gh) and not (key.parent / "runner-pool").exists()


def test_the_copy_is_read_again_when_it_is_older_than_the_hour(tmp_path):
    gh, api = fresh_gh()
    meta = sc.GitHubMeta(tmp_path / "state")
    assert meta.current(api, NOW) == meta.path and meta.age(NOW) == 0
    assert meta.current(api, NOW + sc.META_MAX_AGE_S) == meta.path and len(meta_reads(gh)) == 1     # an hour old: still good
    gh.meta = {**META, "git": ["192.30.253.0/24"]}
    assert meta.current(api, NOW + sc.META_MAX_AGE_S + 1) == meta.path and len(meta_reads(gh)) == 2
    assert json.loads(meta.path.read_text(encoding="utf-8"))["git"] == ["192.30.253.0/24"]
    assert meta.age(NOW + sc.META_MAX_AGE_S + 1) == 0 and not list(meta.folder.glob("*.tmp"))       # renamed into place


@pytest.mark.parametrize("fault", ["http 403", "network", "no ranges", "no runner names", "not an object"])
def test_a_failed_read_keeps_the_last_good_copy_and_is_tried_again_only_after_the_retry(tmp_path, monkeypatch, fault):
    gh, api = fresh_gh()
    meta = sc.GitHubMeta(tmp_path / "state")
    meta.current(api, NOW)
    gh.meta = {"http 403": sc.as_app.AppError("[as_app] GET /meta: HTTP 403 rate limit exceeded"),
               "network": sc.as_app.AppError("[as_app] GET /meta: the network failed (URLError)"),
               "no ranges": {**META, "api": []},
               "no runner names": {**META, "domains": {"actions_inbound": {}}},
               "not an object": ["140.82.112.0/20"]}[fault]
    lines = []
    monkeypatch.setattr(sc, "log", lambda action, **f: lines.append((action, f)))
    later = NOW + sc.META_MAX_AGE_S + 10
    assert meta.current(api, later) == meta.path                                                      # the old copy still goes in
    assert json.loads(meta.path.read_text(encoding="utf-8")) == META
    assert [a for a, _ in lines] == ["meta-failed"] and lines[0][1]["kept"] == "the last copy"
    assert meta.current(api, later + sc.META_RETRY_S - 1) == meta.path and len(meta_reads(gh)) == 2    # not tried again yet
    gh.meta = META
    assert meta.current(api, later + sc.META_RETRY_S) == meta.path and len(meta_reads(gh)) == 3
    assert [a for a, _ in lines] == ["meta-failed", "meta"]


def test_with_no_copy_and_a_failed_read_runners_start_without_the_mount_as_before(key):
    gh = FakeGitHub([run_job(1)], {1: [job(11)]}, meta=sc.as_app.AppError("[as_app] GET /meta: HTTP 403 rate limit exceeded"))
    docker = FakeDocker()
    rc, out = scale(gh, docker, key)
    assert rc == 0 and " error " not in out, out
    (argv, _), = docker.verbs("run")
    assert "--mount" not in argv and " meta-failed " in out and "runners read api.github.com themselves" in out


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX's")
def test_the_copy_is_0600_in_a_0700_folder(tmp_path):
    folder = tmp_path / "state"
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    _gh, api = fresh_gh()
    meta = sc.GitHubMeta(folder)
    meta.current(api, NOW)
    assert folder.stat().st_mode & 0o777 == 0o700 and meta.path.stat().st_mode & 0o777 == 0o600


def test_run_argv_mounts_the_meta_copy_read_only_for_either_label():
    copy = "/home/a/.config/pgdt/runner-pool/github-meta.json"
    want = f"type=bind,source={copy},target=/etc/pgdt/github-meta.json,readonly"
    for label, database in (("esi", None), ("esi-db", "/home/a/.config/pgdt/dev-db/runner")):
        argv = sc.Docker.run_argv(f"pgdt-{label}-x", "pgdt-runner", label, NOW, database=database, meta=copy)
        assert [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"][0] == want and argv[-1] == "pgdt-runner"
        assert not any(sc.META_MOUNT in a for a in argv if a.startswith(("--env", "PGDT_")))
    assert "--mount" not in sc.Docker.run_argv("pgdt-esi-x", "pgdt-runner", "esi", NOW)


def test_the_state_folder_defaults_under_the_accounts_config_and_the_meta_constants_are_the_scripts():
    assert sc.state_dir({}, "/home/a") == pathlib.Path("/home/a/.config/pgdt/runner-pool")
    assert sc.state_dir({sc.STATE_ENV: "/srv/x"}) == pathlib.Path("/srv/x")
    assert sc.parse([], {sc.STATE_ENV: "/srv/x"}).state == str(pathlib.Path("/srv/x"))
    allowlist = (ROOT / ".devcontainer" / "egress-allowlist.sh").read_text(encoding="utf-8")
    assert f"\nGITHUB_META_FILE={sc.META_MOUNT}\n" in allowlist
    assert f"\nGITHUB_META_KEYS=({' '.join(sc.META_KEYS)})\n" in allowlist
    assert f"\nRUNNER_META_DOMAINS={'.'.join(sc.META_DOMAINS)}\n" in allowlist
    with pytest.raises(sc.ScalerError, match="domains.actions_inbound.full_domains"):
        sc.check_meta({**META, "domains": {}})
    assert sc.check_meta(META) is not None
