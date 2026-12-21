"""The runner pool on the ESI server (RUNBOOK.md, "Runner pool on ESI"): orchestration/runners/scaler.py, its user unit in
conf/deploy/host_tasks.yaml, and its container start, orchestration/runners/entrypoint.sh. No network and no docker: GitHub's API is a
stand-in for governance/as_app.py's request, openssl's signature a stand-in for its signer, and the docker CLI a recorder. The pool serves
the label esi-db alone: its runners join the development database's network and get the read-only role's files. The scaler's copy of
GitHub's /meta, which every runner mounts so its egress allowlist need not ask api.github.com, is the last part.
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
REPO = f"{ORG}/power-demand-digital-twin"
FORK = "someone/power-demand-digital-twin"
TOKEN = "fake-installation-token-for-tests"   # not shaped like a real token, so the secret scan stays quiet
JIT = "eyJKSVRjb25maWciOiJzZWNyZXQifQ_SECRET_JIT_VALUE"
NOW = 1_800_000_000
SIG = b"\x01\x02signature"
META = {"web": ["140.82.112.0/20", "2a0a:a440::/29"], "api": ["140.82.112.0/20"], "git": ["192.30.252.0/22"],
        "domains": {"actions_inbound": {"full_domains": ["broker.actions.githubusercontent.com", "*.actions.githubusercontent.com"]}}}
DB_SECRET = "not-a-real-password-for-tests"


def _b64json(part):
    return json.loads(base64.urlsafe_b64decode(part + "=" * (-len(part) % 4)))


def _stamp(t):
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(t))


class FakeGitHub:
    """as_app._call's signature: (method, url, auth, body). Routes by method and path; records every call."""

    def __init__(self, runs=(), jobs=None, runners=(), clock=lambda: NOW, token_life=3600, busy_ids=(), meta=META, full_name=REPO):
        self.calls, self.runs, self.jobs, self.runners = [], list(runs), dict(jobs or {}), list(runners)
        self.meta = meta                               # GitHub's /meta, or an AppError to raise
        self.full_name = full_name                     # what GET /repos/{REPO} answers (the start check), or an AppError to raise
        for r in self.runners:                         # GitHub keeps the labels a pool runner was registered with
            if "labels" not in r and str(r["name"]).startswith(sc.PREFIX):
                r["labels"] = [{"name": x} for x in sc.RUNNER_LABELS]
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
        if method == "GET" and bare == f"/repos/{REPO}":
            if isinstance(self.full_name, BaseException):
                raise self.full_name
            return {"id": 1, "full_name": self.full_name}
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


class FakeDocker:
    """subprocess.run's signature for the docker CLI: answers `ps` filtered by the pool's label with the given containers, records `run`
    and `stop`."""

    def __init__(self, containers=None, fail_run=False):
        self.containers, self.calls, self.fail_run = dict(containers or {}), [], fail_run

    def __call__(self, argv, capture_output=True, text=True, env=None, timeout=None):
        self.calls.append((list(argv), dict(env or {})))
        verb = argv[1]
        if verb == "ps":
            label = argv[argv.index("--filter") + 1].rsplit("=", 1)[1]
            out = "".join(f"{n} {s}\n" for n, s in self.containers.items()) if label == sc.DATABASE_LABEL else ""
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


def job(job_id, labels=sc.RUNNER_LABELS, status="queued", name=None):
    """A queued job labelled esi-db, named as gates.yml's database job unless `name` says otherwise."""
    return {"id": job_id, "name": sc.DATABASE_JOB if name is None else name, "status": status, "labels": list(labels)}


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


def make_creds(base):
    """The database runners' folder as db/dev_database.py writes it: <secrets 0700>/runner (0755) with dsn and pgpass (0644)."""
    secrets_dir = base / "dev-db"
    folder = secrets_dir / "runner"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "dsn").write_text("host=pgdt-dev-db port=5432 dbname=x user=pgdt_ci_ro\n", encoding="utf-8")
    (folder / "pgpass").write_text(f"pgdt-dev-db:5432:*:pgdt_ci_ro:{DB_SECRET}\n", encoding="utf-8")
    if os.name == "posix":
        secrets_dir.chmod(0o700)
        folder.chmod(0o755)
        for f in folder.iterdir():
            f.chmod(0o644)
    return folder


@pytest.fixture
def creds(tmp_path):
    return make_creds(tmp_path)


def creds_mount(folder):
    return f"type=bind,source={folder},target=/etc/pgdt/ci-ro,readonly"


def scale(gh, docker, key, *extra, clock=lambda: NOW, creds=None):
    """One `--once` run of the scaler with the stand-ins, the database folder beside the key unless `creds` names another; returns (exit
    code, standard output)."""
    out = io.StringIO()
    old = sys.stdout
    sys.stdout = out
    env = {sc.KEY_ENV: str(key), "DOCKER_HOST": "unix:///run/user/1000/docker.sock", sc.STATE_ENV: str(key.parent / "runner-pool"),
           sc.DATABASE_DIR_ENV: str(make_creds(key.parent) if creds is None else creds)}
    try:
        rc = sc.main(["--once", "--docker", "docker", *extra], environ=env,
                     run=docker, sleep=lambda s: None, clock=clock, call=gh, sign=fake_sign)
    finally:
        sys.stdout = old
    return rc, out.getvalue()


def passes_the_check(method, url, body):
    """True for the start check's own calls: its token request (no `repositories`) and its read of the repository."""
    return url == f"{sc.as_app.API}/repos/{REPO}" or (method == "POST" and "repositories" not in (body or {}))


def api(gh, key):
    """The scaler's GitHub over the stand-in, for a direct call of poll or queued_jobs."""
    return sc.GitHub(sc.InstallationToken(1, 2, key, ["power-demand-digital-twin"], sign=fake_sign, call=gh, clock=lambda: NOW), gh)


# ---- the App's JWT and the installation token


def test_the_jwt_is_rs256_for_the_runner_app_and_lives_under_ten_minutes(key):
    fake_sign.inputs.clear()
    gh = FakeGitHub()
    tok = sc.InstallationToken(sc.APP_ID, sc.INSTALLATION, key, ["power-demand-digital-twin"], sign=fake_sign, call=gh, clock=lambda: NOW)
    assert tok.value() == f"{TOKEN}1"
    head, payload = (_b64json(p) for p in fake_sign.inputs[0].split("."))
    assert head == {"alg": "RS256", "typ": "JWT"}
    assert payload["iss"] == "6025156" and payload["iat"] <= NOW and NOW < payload["exp"] <= NOW + 600
    assert payload["exp"] - payload["iat"] <= 600
    method, path, auth, body = gh.calls[0]
    assert (method, path) == ("POST", "/app/installations/188247194/access_tokens")
    jwt = auth.split(" ", 1)[1]
    assert jwt.count(".") == 2 and jwt.rsplit(".", 1)[1] == sc.as_app.b64url(SIG)                       # header.payload.signature
    assert body == {"repositories": ["power-demand-digital-twin"], "permissions": {"organization_self_hosted_runners": "write", "actions": "read"}}
    assert "not shown" in repr(tok) and TOKEN not in repr(tok)


def test_the_token_is_minted_once_and_again_five_minutes_before_it_expires(key):
    now = [NOW]
    gh = FakeGitHub(clock=lambda: now[0])
    tok = sc.InstallationToken(sc.APP_ID, sc.INSTALLATION, key, ["power-demand-digital-twin"], sign=fake_sign, call=gh, clock=lambda: now[0])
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


def test_a_poll_starts_one_runner_for_each_queued_job_the_idle_containers_do_not_cover_up_to_the_max(key):
    runs = [run_job(1), run_job(2, status="in_progress")]
    jobs = {1: [job(11), job(12), job(13, labels=("self-hosted", "windows", "unit")), job(14, status="completed")],
            2: [job(21), job(22, status="in_progress"), job(23, labels=(*sc.RUNNER_LABELS, "gpu"))]}
    live = {"pgdt-esi-db-a": NOW - 60}                                                               # one container, its runner not busy yet
    runners = [{"id": 5, "name": "pgdt-esi-db-a", "status": "online", "busy": False}]
    gh, docker = FakeGitHub(runs, jobs, runners), FakeDocker(live)
    rc, out = scale(gh, docker, key, "--max-database-runners", "6")
    assert rc == 0
    # queued jobs a pool runner can take: 11, 12, 21 (13 is another pool's, 23 wants a label the pool lacks); one idle container covers one
    assert len(docker.verbs("run")) == 2 and len(gh.made("POST", "generate-jitconfig")) == 2
    body = gh.made("POST", "generate-jitconfig")[0][3]
    assert body["labels"] == ["self-hosted", "linux", "x64", "esi-db"] and body["runner_group_id"] == 3
    assert body["name"].startswith("pgdt-esi-db-")
    assert re.search(r"\bpoll label=esi-db queued=3 running=1 busy=0 to_start=2 started=2\b", out), out
    assert re.search(r"\bstart name=pgdt-esi-db-\S+ runner=\d+ labels=self-hosted,linux,x64,esi-db\b", out), out
    gh2, docker2 = FakeGitHub(runs, jobs, runners), FakeDocker(live)
    assert scale(gh2, docker2, key, "--max-database-runners", "2")[0] == 0
    assert len(docker2.verbs("run")) == 1                                                             # the maximum holds


def test_a_run_the_status_lists_leave_out_is_still_read_from_the_newest_runs(key):
    runs = [run_job(1) | {"_hidden": True}, run_job(2, status="completed") | {"_hidden": True}]
    jobs = {1: [job(11), job(12, status="completed")], 2: [job(21)]}
    gh, docker = FakeGitHub(runs, jobs), FakeDocker()
    rc, out = scale(gh, docker, key)
    assert rc == 0 and len(docker.verbs("run")) == 1, out            # job 11 only: a completed run is not read
    assert re.search(r"\bpoll label=esi-db queued=1 ", out), out


def test_a_job_queued_past_the_limit_with_no_idle_online_runner_is_logged_stale_and_gets_one_runner(key):
    old = {"created_at": _stamp(NOW - 11 * 60)}
    runs = [run_job(1)]
    jobs = {1: [job(11) | old]}
    live = {"pgdt-esi-db-a": NOW - 600}                               # a container whose runner never came online: it covers the job
    gh, docker = FakeGitHub(runs, jobs, [{"id": 5, "name": "pgdt-esi-db-a", "status": "offline", "busy": False}]), FakeDocker(live)
    rc, out = scale(gh, docker, key)
    assert rc == 0 and re.search(r"\bstale label=esi-db job=11 ", out), out
    assert len(docker.verbs("run")) == 1
    # an idle online runner, or a job younger than the limit, starts nothing and says nothing
    online = [{"id": 5, "name": "pgdt-esi-db-a", "status": "online", "busy": False}]
    gh2, docker2 = FakeGitHub(runs, jobs, online), FakeDocker(live)
    assert " stale label=" not in scale(gh2, docker2, key)[1] and not docker2.verbs("run")
    young = {1: [job(11) | {"created_at": _stamp(NOW - 5 * 60)}]}
    gh3, docker3 = FakeGitHub(runs, young, runners=[]), FakeDocker(live)
    assert " stale label=" not in scale(gh3, docker3, key)[1]


def test_the_stale_limit_is_a_flag_and_a_job_is_logged_stale_once(key, creds):
    jobs = {1: [job(11) | {"created_at": _stamp(NOW - 120)}]}
    gh, docker = FakeGitHub([run_job(1)], jobs), FakeDocker()
    assert " stale label=" not in scale(gh, docker, key)[1]
    refused = set()
    cfg = sc.parse(["--stale-minutes", "1", "--once"], {sc.DATABASE_DIR_ENV: str(creds)})
    gh = FakeGitHub([run_job(1)], jobs)
    docker = sc.Docker("docker", FakeDocker({"pgdt-esi-db-a": NOW - 9}), {})
    for _ in range(2):
        sc.poll(cfg, api(gh, key), docker, refused, lambda: NOW)
    assert ("stale", 11) in refused and len(gh.made("POST", "generate-jitconfig")) == 1


# ---- fork safety


def test_runs_from_a_fork_or_another_repository_get_no_runner_and_are_logged_once(key):
    runs = [run_job(1, head=FORK, event="pull_request"), run_job(2, head=None),
            run_job(3, base=f"{ORG}/pgdt-ops"), run_job(4, head=FORK, event="workflow_run")]
    jobs = {n: [job(n * 10)] for n in (1, 2, 3, 4)}
    gh, docker = FakeGitHub(runs, jobs), FakeDocker()
    cfg = sc.parse(["--docker", "docker"], {})
    refused, logged = set(), io.StringIO()
    old = sys.stdout
    sys.stdout = logged
    try:
        for _ in range(2):
            assert sc.queued_jobs(api(gh, key), cfg.repositories, refused) == []
    finally:
        sys.stdout = old
    assert not gh.made("GET", "/jobs")                                                               # without `foreign`, a refused run's jobs are not read
    lines = [ln for ln in logged.getvalue().splitlines() if " refuse " in ln]
    assert len(lines) == 4, lines                                                                   # once each, over two polls
    assert any("event=pull_request" in ln and "fork" in ln for ln in lines)
    rc, _ = scale(gh, docker, key)
    assert rc == 0 and not docker.verbs("run") and not gh.made("POST", "generate-jitconfig")


def test_a_fork_s_queued_job_holds_the_label_no_runner_is_registered_and_the_idle_containers_stop(key):
    """A JIT runner takes the next queued job its labels match, not the one it was started for: while a fork's job a pool runner could
    take is queued, the pool gets no JIT configuration, even for this repository's own queued job, and its idle containers, which would
    take the fork's job, are stopped; the busy one is left to finish."""
    runs = [run_job(1), run_job(2, head=FORK, event="pull_request"), run_job(3, head=FORK, event="workflow_run", status="in_progress")]
    jobs = {1: [job(11)], 2: [job(21)],
            3: [job(31, status="completed"), job(32, labels=("ubuntu-latest",))]}                       # a hosted job: no pool runner takes it
    live = {"pgdt-esi-db-idle": NOW - 20, "pgdt-esi-db-busy": NOW - 20}
    runners = [{"id": 5, "name": "pgdt-esi-db-idle", "status": "online", "busy": False},
               {"id": 6, "name": "pgdt-esi-db-busy", "status": "online", "busy": True}]
    for poll_no in range(2):
        gh = FakeGitHub(runs, jobs, [dict(r) for r in runners])
        docker = FakeDocker(live if poll_no == 0 else {"pgdt-esi-db-busy": NOW - 20})
        rc, out = scale(gh, docker, key)
        assert rc == 0, out
        assert not gh.made("POST", "generate-jitconfig") and not docker.verbs("run")               # no JIT configuration while held
        assert [a[-1] for a, _ in docker.verbs("stop")] == (["pgdt-esi-db-idle"] if poll_no == 0 else []), docker.verbs("stop")  # never the busy one
        assert out.count(" hold ") == 1 and "hold label=esi-db " in out and "job=21" in out and "run=2" in out
        assert re.search(rf"\bpoll label=esi-db queued=1 running=1 busy=1 to_start=0 started=0 stopped={1 - poll_no} held=1\b", out), out


def test_a_fork_s_job_holds_the_label_whatever_its_name(key):
    """A pool runner takes any queued job labelled esi-db, not only the database job it was started for: a fork's job of that label holds
    the pool even when it is named as no database job is."""
    runs = [run_job(1), run_job(2, head=FORK, event="pull_request")]
    jobs = {1: [job(12)], 2: [job(21, name="anything")]}
    gh, docker = FakeGitHub(runs, jobs, [{"id": 5, "name": "pgdt-esi-db-idle", "status": "online", "busy": False}]), FakeDocker(
        {"pgdt-esi-db-idle": NOW - 20})
    rc, out = scale(gh, docker, key)
    assert rc == 0, out
    assert [a[-1] for a, _ in docker.verbs("stop")] == ["pgdt-esi-db-idle"] and not docker.verbs("run")
    assert out.count(" hold ") == 1 and "hold label=esi-db " in out and "job=21" in out
    assert re.search(r"\bpoll label=esi-db queued=1 running=0 busy=0 to_start=0 started=0 stopped=1 held=1\b", out), out


def test_a_hold_is_logged_once_and_lifts_when_the_fork_s_job_leaves_the_queue(key, creds):
    cfg = sc.parse(["--docker", "docker", "--label", "esi-db"], {sc.DATABASE_DIR_ENV: str(creds)})
    refused = set()

    def one_round(fork_status):
        fake = FakeGitHub([run_job(1), run_job(2, head=FORK, event="pull_request")], {1: [job(11)], 2: [job(21, status=fork_status)]})
        out, old = io.StringIO(), sys.stdout
        sys.stdout = out
        try:
            sc.poll(cfg, api(fake, key), sc.Docker("docker", FakeDocker(), {}), refused, lambda: NOW)
        finally:
            sys.stdout = old
        return out.getvalue(), len(fake.made("POST", "generate-jitconfig"))

    first, second, after = one_round("queued"), one_round("queued"), one_round("cancelled")
    assert first[0].count(" hold ") == 1 and " hold " not in second[0] and (first[1], second[1]) == (0, 0)
    assert after[1] == 1                                                                              # the fork's job gone, the pool's job gets its runner


def test_a_pool_container_running_a_fork_s_job_is_stopped_and_no_other(key):
    runs = [run_job(2, head=FORK, event="pull_request", status="in_progress")]
    jobs = {2: [job(21, status="in_progress") | {"runner_name": "pgdt-esi-db-took-it"},
                job(22, status="in_progress") | {"runner_name": "GitHub Actions 7"}]}                  # a hosted runner: not the pool's
    live = {"pgdt-esi-db-took-it": NOW - 40, "pgdt-esi-db-own": NOW - 40}
    runners = [{"id": 5, "name": "pgdt-esi-db-took-it", "status": "online", "busy": True},
               {"id": 6, "name": "pgdt-esi-db-own", "status": "online", "busy": True}]
    fake, docker = FakeGitHub(runs, jobs, runners), FakeDocker(live)
    rc, out = scale(fake, docker, key)
    assert rc == 0, out
    assert [a[-1] for a, _ in docker.verbs("stop")] == ["pgdt-esi-db-took-it"]
    assert re.search(r"\bstop name=pgdt-esi-db-took-it repository=\S+ run=2 job=21 why=", out), out
    fake2, docker2 = FakeGitHub(runs, jobs, runners), FakeDocker(live)
    assert scale(fake2, docker2, key, "--dry-run")[0] == 0 and not docker2.verbs("stop")              # a dry run says it, and stops nothing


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
        assert [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"] == [meta_mount(key), creds_mount(key.parent / "dev-db" / "runner")]
        assert sc.JIT_ENV in [argv[i + 1] for i, a in enumerate(argv) if a == "--env"]                 # the name only
        assert env[sc.JIT_ENV].startswith(JIT) and env["DOCKER_HOST"].startswith("unix://")
        assert "--rm" in argv and "--detach" in argv and argv[-1] == sc.IMAGE
        assert argv[argv.index("--label") + 1] == f"{sc.POOL_LABEL_KEY}=esi-db"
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
    live = {"pgdt-esi-db-old": NOW - sc.MAX_AGE_S - 1}
    runners = [{"id": 7, "name": "pgdt-esi-db-gone", "status": "offline", "busy": False}]
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11), job(12)]}, runners), FakeDocker(live)
    rc, out = scale(gh, docker, key, "--dry-run")
    assert rc == 0
    assert [a[1] for a, _ in docker.calls] == ["ps", "ps"]                                          # one for each pool's label
    assert not gh.made("POST", "generate-jitconfig") and not gh.made("DELETE", "") and not gh.made("GET", "/meta")
    assert not (key.parent / "runner-pool").exists()                                                # nor writes the meta copy
    assert out.count(" would-start ") == 2 and " would-stop name=pgdt-esi-db-old" in out and " would-delete runner=pgdt-esi-db-gone" in out


def test_old_containers_are_stopped_and_offline_pool_runners_without_a_container_are_deleted(key):
    live = {"pgdt-esi-db-old": NOW - sc.MAX_AGE_S - 5, "pgdt-esi-db-young": NOW - 30}
    runners = [{"id": 1, "name": "pgdt-esi-db-gone", "status": "offline", "busy": False},        # its container died: deleted
               {"id": 2, "name": "pgdt-esi-db-young", "status": "offline", "busy": False},       # not connected yet: kept
               {"id": 3, "name": "windows-unit-1", "status": "offline", "busy": False},         # not the pool's: never touched
               {"id": 4, "name": "pgdt-esi-db-old", "status": "online", "busy": True}]
    gh, docker = FakeGitHub([], {}, runners), FakeDocker(live)
    rc, out = scale(gh, docker, key)
    assert rc == 0
    assert [a[-1] for a, _ in docker.verbs("stop")] == ["pgdt-esi-db-old"]
    assert [c[1] for c in gh.made("DELETE", "")] == [f"/orgs/{ORG}/actions/runners/1"]


def test_a_runner_of_another_pool_is_never_deleted(key):
    """A runner is the pool's when it carries esi-db and its name begins pgdt-esi-db-: a runner of the retired label esi, or one whose
    name and label disagree, is never the scaler's to delete."""
    runners = [{"id": 1, "name": "pgdt-esi-gone", "status": "offline", "busy": False, "labels": [{"name": "esi"}]},
               {"id": 2, "name": "pgdt-esi-db-unlabelled", "status": "offline", "busy": False, "labels": []},
               {"id": 3, "name": "pgdt-esi-db-other", "status": "offline", "busy": False, "labels": [{"name": "esi"}]},
               {"id": 4, "name": "other-pool-x", "status": "offline", "busy": False, "labels": [{"name": "esi-db"}]},
               {"id": 5, "name": "pgdt-esi-db-gone", "status": "offline", "busy": False}]
    gh, docker = FakeGitHub([], {}, runners), FakeDocker()
    assert scale(gh, docker, key)[0] == 0
    assert [c[1] for c in gh.made("DELETE", "")] == [f"/orgs/{ORG}/actions/runners/5"]
    assert sc.pool_label({"name": "pgdt-esi-db-x", "labels": [{"name": "esi-db"}]}) == "esi-db"
    assert sc.pool_label({"name": "pgdt-esi-db-x", "labels": [{"name": "esi"}]}) is None                    # name and label disagree: not ours
    assert sc.pool_label({"name": "pgdt-esi-x", "labels": [{"name": "esi"}]}) is None


def test_a_pool_runner_whose_container_runs_is_never_deleted(key):
    live = {"pgdt-esi-db-young": NOW - 30}
    runners = [{"id": 1, "name": "pgdt-esi-db-young", "status": "offline", "busy": False},
               {"id": 2, "name": "pgdt-esi-db-gone", "status": "offline", "busy": False}]
    gh, docker = FakeGitHub([], {}, runners), FakeDocker(live)
    assert scale(gh, docker, key)[0] == 0
    assert [c[1] for c in gh.made("DELETE", "")] == [f"/orgs/{ORG}/actions/runners/2"]


def test_a_runner_github_will_not_delete_neither_stops_the_round_nor_floods_the_log(key, creds, monkeypatch):
    # A container died mid-job: GitHub shows its runner offline and still busy, and refuses the delete with HTTP 422 (2026-12-02).
    runners = [{"id": 7, "name": "pgdt-esi-db-dead", "status": "offline", "busy": True}]
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11)]}, runners, busy_ids={7}), FakeDocker()
    rc, out = scale(gh, docker, key)
    assert rc == 0, out
    assert len(gh.made("POST", "generate-jitconfig")) == 1, "the queued job still gets a runner"
    assert out.count(" delete-refused ") == 1 and " error " not in out
    cfg = sc.parse(["--docker", "docker"], {sc.DATABASE_DIR_ENV: str(creds)})
    held, lines = set(), []
    monkeypatch.setattr(sc, "log", lambda action, **f: lines.append(action))
    for _ in range(3):
        sc.poll(cfg, api(gh, key), sc.Docker("docker", FakeDocker(), {"DOCKER_HOST": "unix:///run/user/1000/docker.sock"}), set(),
                lambda: NOW, held)
    assert lines.count("delete-refused") == 1 and held == {7}, "logged once, tried again every round"


def test_a_runner_whose_container_does_not_start_is_deleted_again(key):
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11)]}), FakeDocker(fail_run=True)
    rc, out = scale(gh, docker, key)
    assert rc == 0 and len(gh.made("POST", "generate-jitconfig")) == 1
    assert [c[1] for c in gh.made("DELETE", "")] == ["/orgs/Zetrach-Solution/actions/runners/901"]
    assert " start-failed " in out and JIT not in out


def test_a_failed_poll_is_logged_and_once_exits_1_without_the_message_carrying_a_secret(key):
    def broken(method, url, auth, body=None):
        if passes_the_check(method, url, body):
            return FakeGitHub()(method, url, auth, body)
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
    env = {sc.KEY_ENV: str(key), sc.STATE_ENV: str(key.parent / "runner-pool"), sc.DATABASE_DIR_ENV: str(make_creds(key.parent))}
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


# ---- fail fast: refused token mints in a row exit 1, and a repository that is not its configured name is refused at start (#1197)


def until_exit(call, docker, key, *extra, polls=100):
    """The scaler's loop (no --once) until main returns or `polls` pauses passed; (exit code or None, the pauses, stdout, stderr)."""
    pauses, out, err, old = [], io.StringIO(), io.StringIO(), (sys.stdout, sys.stderr)

    def sleep(s):
        pauses.append(s)
        if len(pauses) >= polls:
            raise _Stop
    sys.stdout, sys.stderr = out, err
    env = {sc.KEY_ENV: str(key), sc.STATE_ENV: str(key.parent / "runner-pool"), sc.DATABASE_DIR_ENV: str(make_creds(key.parent))}
    try:
        rc = sc.main(["--docker", "docker", *extra], environ=env, run=docker, sleep=sleep, clock=lambda: NOW, call=call, sign=fake_sign)
    except _Stop:
        rc = None
    finally:
        sys.stdout, sys.stderr = old
    return rc, pauses, out.getvalue(), err.getvalue()


def through_the_request(monkeypatch, fail, method, url, auth, body):
    """as_app's own request (_call) over a urlopen that raises fail(): the AppError the scaler would get."""
    def urlopen(req, timeout=None):
        raise fail()
    monkeypatch.setattr(sc.as_app.urllib.request, "urlopen", urlopen)
    return sc.as_app._call(method, url, auth, body, sleep=lambda s: None)


def http_error(code, reason):
    return lambda: urllib.error.HTTPError("u", code, reason, {}, None)


def scoped_mints(fake, monkeypatch, outcomes):
    """FakeGitHub, but each scoped token request (the one with `repositories`) takes the next of `outcomes` while any are left: None is a
    good mint, anything else a failure raised through as_app's request."""
    def call(method, url, auth, body=None):
        if method == "POST" and "repositories" in (body or {}) and outcomes:
            fail = outcomes.pop(0)
            if fail is not None:
                return through_the_request(monkeypatch, fail, method, url, auth, body)
        return fake(method, url, auth, body)
    return call


def no_secret(text, key):
    assert TOKEN not in text and "Bearer" not in text and "eyJ" not in text and str(key) not in text
    assert not any(i in text for i in fake_sign.inputs)                                              # nor the JWT


def test_refused_mints_in_a_row_are_one_fatal_line_and_exit_1_after_the_limit_with_no_runner_started(key, monkeypatch):
    fake_sign.inputs.clear()
    docker = FakeDocker()
    call = scoped_mints(FakeGitHub([run_job(1)], {1: [job(11)]}), monkeypatch, [http_error(422, "Unprocessable Entity")] * 25)
    rc, pauses, out, err = until_exit(call, docker, key)
    assert rc == 1 and sc.MAX_TOKEN_FAILURES == 20
    assert pauses == [sc.INTERVAL_S] * 19, "the 20th refused mint ends the process, with no pause after it"
    assert out.count(" error ") == 19 and out.count(" fatal ") == 1 and " transient " not in out
    fatal = next(ln for ln in out.splitlines() if " fatal " in ln)
    assert "HTTP 422" in fatal and " failures=20 " in fatal and fatal.endswith(f" repositories={REPO}")
    assert not docker.verbs("run")
    no_secret(out + err, key)


def test_the_limit_is_a_flag_of_at_least_1(key, monkeypatch, capsys):
    call = scoped_mints(FakeGitHub(), monkeypatch, [http_error(401, "Unauthorized")] * 5)
    rc, pauses, out, _ = until_exit(call, FakeDocker(), key, "--max-token-failures", "3")
    assert rc == 1 and len(pauses) == 2 and " failures=3 " in out
    with pytest.raises(SystemExit):
        sc.parse(["--max-token-failures", "0"], {})
    assert "at least 1" in capsys.readouterr().err


def test_a_good_mint_resets_the_count(key, monkeypatch):
    """token_life 0: every request mints again, so the poll after the good mint fails at its next mint (the count's first)."""
    refused = http_error(422, "Unprocessable Entity")
    call = scoped_mints(FakeGitHub(token_life=0), monkeypatch, [refused] * 19 + [None] + [refused] * 19)
    rc, pauses, out, _ = until_exit(call, FakeDocker(), key, polls=45)
    assert rc is None and " fatal " not in out and out.count(" error ") == 38
    assert len(pauses) == 45 and " poll " in out


@pytest.mark.parametrize("fail", [
    http_error(502, "Bad Gateway"), http_error(429, "Too Many Requests"), lambda: http.client.IncompleteRead(b"", 10),
], ids=["HTTP 502", "HTTP 429", "IncompleteRead"])
def test_transient_mint_failures_never_count_and_keep_the_backoff(key, monkeypatch, fail):
    call = scoped_mints(FakeGitHub([run_job(1)], {1: [job(11)]}), monkeypatch, [fail] * 25)
    docker = FakeDocker()
    rc, pauses, out, _ = until_exit(call, docker, key, polls=26)
    assert rc is None and " fatal " not in out and " error " not in out and out.count(" transient ") == 25
    assert pauses == [30, 60, 120] + [sc.BACKOFF_MAX_S] * 22 + [sc.INTERVAL_S]
    assert len(docker.verbs("run")) == 1                                                            # the good poll started the runner


def scoped_token_requests(gh):
    return [c for c in gh.made("POST", "/access_tokens") if "repositories" in (c[3] or {})]


@pytest.mark.parametrize("extra", [("--once",), ("--once", "--dry-run"), ("--dry-run",), ()], ids=["once", "once dry run", "dry run", "loop"])
def test_a_renamed_repository_is_refused_at_start_with_2_before_any_poll(key, extra):
    fake_sign.inputs.clear()
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11)]}, full_name=f"{ORG}/a-new-name"), FakeDocker()
    rc, pauses, out, err = until_exit(gh, docker, key, *extra)
    assert rc == 2 and not pauses
    assert err.startswith(f"refused: {REPO} resolves to {ORG}/a-new-name on GitHub (renamed?)") and "PGDT_RUNNER_REPOSITORIES" in err
    assert not docker.calls and not gh.made("GET", "/actions/") and not scoped_token_requests(gh)
    assert " poll " not in out and " repository " not in out
    no_secret(out + err, key)


def test_the_check_s_token_has_no_repositories_and_only_metadata_read_and_a_match_lets_the_loop_run(key):
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11)]}), FakeDocker()
    rc, out = scale(gh, docker, key)
    assert rc == 0 and len(docker.verbs("run")) == 1
    check = gh.calls[0]
    assert check[:2] == ("POST", "/app/installations/188247194/access_tokens") and check[3] == {"permissions": {"metadata": "read"}}
    assert gh.calls[1][:2] == ("GET", f"/repos/{REPO}") and gh.calls[1][2] == f"Bearer {TOKEN}1"   # read with the check's own token
    lines = out.splitlines()
    assert sum(f" repository full_name={REPO}" in ln for ln in lines) == 1
    assert [i for i, ln in enumerate(lines) if " repository " in ln][0] < [i for i, ln in enumerate(lines) if " poll " in ln][0]


@pytest.mark.parametrize("where, code, reason", [("repo", 404, "Not Found"), ("token", 422, "Unprocessable Entity"),
                                                  ("token", 401, "Unauthorized")])
def test_a_repository_github_will_not_show_or_a_refused_check_token_is_refused_with_2(key, monkeypatch, where, code, reason):
    fake, docker = FakeGitHub(), FakeDocker()

    def call(method, url, auth, body=None):
        if (where == "repo" and url == f"{sc.as_app.API}/repos/{REPO}") or (where == "token" and passes_the_check(method, url, body)
                                                                             and method == "POST"):
            return through_the_request(monkeypatch, http_error(code, reason), method, url, auth, body)
        return fake(method, url, auth, body)
    rc, pauses, out, err = until_exit(call, docker, key, "--dry-run")
    assert rc == 2 and not pauses and not docker.calls
    assert err.startswith(f"refused: {REPO} could not be checked on GitHub: ") and f"HTTP {code}" in err
    assert not scoped_token_requests(fake)
    no_secret(out + err, key)


def test_a_transient_failure_at_the_check_is_retried_with_the_backoff_then_passes(key, monkeypatch):
    fake, left = FakeGitHub([run_job(1)], {1: [job(11)]}), [http_error(502, "Bad Gateway"), lambda: http.client.IncompleteRead(b"", 1)]

    def call(method, url, auth, body=None):
        if url == f"{sc.as_app.API}/repos/{REPO}" and left:
            return through_the_request(monkeypatch, left.pop(0), method, url, auth, body)
        return fake(method, url, auth, body)
    docker = FakeDocker()
    rc, pauses, out, _ = until_exit(call, docker, key, polls=3)
    assert rc is None and pauses == [30, 60, sc.INTERVAL_S]
    assert out.count(" transient ") == 2 and out.count(f" repository full_name={REPO}") == 1 and len(docker.verbs("run")) == 1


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
                 f"Environment={sc.DATABASE_DIR_ENV}=%h/{'/'.join(sc.DATABASE_DIR_DEFAULT)}", "RestartPreventExitStatus=2",
                 f"Environment={sc.RELAY_ENV}=%t/{sc.RELAY_DIR}"):
        assert want in lines, want
    unit = lines[lines.index("[Unit]"):lines.index("[Service]")]                 # systemd reads the start limit in [Unit] only
    assert "StartLimitIntervalSec=3600" in unit and "StartLimitBurst=5" in unit
    run = next(ln for ln in lines if ln.startswith("ExecStart="))
    assert run.startswith("ExecStart=/usr/bin/python3 ") and " -m orchestration.runners" in run and "--dry-run" not in run
    assert sc.parse(run.split(" -m orchestration.runners", 1)[1].split(), {}).label == "esi-db"    # the unit's flags are the scaler's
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


# ---- the database: the label esi-db, the network and the read-only role's files


def test_a_pool_runner_takes_only_a_job_within_its_labels_and_the_retired_flags_are_refused():
    db = ["self-hosted", "linux", "x64", "esi-db"]
    assert sc.takes(db) and not sc.takes(["self-hosted", "linux", "x64", "esi"]) and not sc.takes([*db, "esi"])
    assert sc.parse([], {}).label == "esi-db" and sc.parse(["--label", "esi-db"], {}).label == "esi-db"
    for retired in (["--label", "esi"], ["--warm-runners", "1"], ["--max-runners", "4"]):
        with pytest.raises(SystemExit):
            sc.parse(retired, {})


def test_a_runner_joins_the_network_and_gets_the_read_only_files_by_a_read_only_mount(key, creds):
    gh, docker = FakeGitHub([run_job(1)], {1: [job(12)]}), FakeDocker()
    rc, out = scale(gh, docker, key, creds=creds)
    assert rc == 0, out
    (argv, env), = docker.verbs("run")
    assert [c[3]["labels"] for c in gh.made("POST", "generate-jitconfig")] == [["self-hosted", "linux", "x64", "esi-db"]]
    assert argv[argv.index("--network") + 1] == "pgdt-dev"
    assert [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"] == [meta_mount(key), creds_mount(creds)]
    assert f"{sc.DSN_FILE_ENV}=/etc/pgdt/ci-ro/dsn" in argv
    assert DB_SECRET not in " ".join(argv) and DB_SECRET not in " ".join(env.values())                       # the password is never read
    assert "pgpass" not in " ".join(argv)
    assert DB_SECRET not in out and " refuse-start " not in out
    assert re.search(r"\bpoll label=esi-db queued=1 running=0 busy=0 to_start=1 started=1\b", out), out


def test_run_argv_never_starts_a_runner_without_its_pool_s_folder():
    argv = sc.Docker.run_argv("pgdt-esi-db-x", "pgdt-runner", NOW, (sc.DATABASE_LABEL, "/home/a/.config/pgdt/dev-db/runner"))
    assert "--network" in argv and argv[-1] == "pgdt-runner"
    for pool in (None, "/home/a/.config/pgdt/dev-db/runner", (sc.DATABASE_LABEL, None), ("esi", "/x")):
        with pytest.raises(sc.ScalerError, match="its pool's folder"):
            sc.Docker.run_argv("pgdt-esi-db-x", "pgdt-runner", NOW, pool)


RELAY = "/run/user/1000/pgdt-db-relay"


def test_a_terraform_runner_mounts_the_relay_alone_and_a_database_runner_never_does():
    """#1432: the relay's socket reaches the esi-tfstate runners alone; they get no database network and no read-only role's files."""
    tf = sc.Docker.run_argv("pgdt-esi-tfstate-x", "pgdt-runner", NOW, (sc.TFSTATE_LABEL, RELAY))
    assert [tf[i + 1] for i, a in enumerate(tf) if a == "--mount"] == [f"type=bind,source={RELAY},target=/run/pgdt-db,readonly"]
    assert "--network" not in tf and not [a for a in tf if sc.DATABASE_MOUNT in a or sc.DSN_FILE_ENV in a]
    assert f"{sc.POOL_LABEL_KEY}={sc.TFSTATE_LABEL}" in tf
    db = sc.Docker.run_argv("pgdt-esi-db-x", "pgdt-runner", NOW, (sc.DATABASE_LABEL, "/home/a/runner"))
    assert not [a for a in db if sc.RELAY_MOUNT in a or sc.RELAY_DIR in a] and f"{sc.POOL_LABEL_KEY}={sc.DATABASE_LABEL}" in db
    assert sc.takes(["self-hosted", "linux", "x64", "esi-tfstate"]) == sc.TFSTATE_LABEL and sc.takes(sc.RUNNER_LABELS) == sc.DATABASE_LABEL
    assert not sc.takes(["self-hosted", "linux", "x64", "esi-db", "esi-tfstate"])                      # no runner carries both


def test_terraform_s_job_gets_an_esi_tfstate_runner_and_another_job_of_that_label_none(key, creds, monkeypatch):
    monkeypatch.setattr(sc, "relay_dir", lambda path: path)                                          # a socket file is POSIX's; checked below
    tf = ".github/workflows/terraform.yml"
    tf_labels = (*sc.BASE_LABELS, sc.TFSTATE_LABEL)
    runs = [run_job(1, path=tf), run_job(2), run_job(3, path=tf)]
    jobs = {1: [job(11, labels=tf_labels, name=sc.TERRAFORM_JOBS[1])], 2: [job(21, labels=tf_labels)],
            3: [job(31, name=sc.TERRAFORM_JOBS[0])]}                                                # gates' job asks for esi-tfstate; terraform's for esi-db
    gh, docker = FakeGitHub(runs, jobs), FakeDocker()
    rc, out = scale(gh, docker, key, "--db-relay", RELAY, creds=creds)
    assert rc == 0, out
    assert [c[3]["labels"] for c in gh.made("POST", "generate-jitconfig")] == [list(tf_labels)]
    assert [c[3]["name"].startswith("pgdt-esi-tfstate-") for c in gh.made("POST", "generate-jitconfig")] == [True]
    (argv, _), = docker.verbs("run")
    assert f"type=bind,source={RELAY},target=/run/pgdt-db,readonly" in argv and "--network" not in argv
    assert "job=21" in out and "job=31" in out and out.count(" refuse ") == 2


@pytest.mark.skipif(os.name != "posix", reason="a Unix socket file is POSIX's")
def test_the_relay_folder_must_hold_the_socket(tmp_path):
    import socket
    folder = tmp_path / "pgdt-db-relay"
    folder.mkdir()
    with pytest.raises(sc.ScalerError, match="no socket"):
        sc.relay_dir(folder)
    (folder / sc.RELAY_SOCKET).write_text("", encoding="utf-8")
    with pytest.raises(sc.ScalerError, match="no socket"):
        sc.relay_dir(folder)                                                                          # a plain file is no socket
    (folder / sc.RELAY_SOCKET).unlink()
    s = socket.socket(socket.AF_UNIX)
    try:
        s.bind(str(folder / sc.RELAY_SOCKET))
        assert sc.relay_dir(folder) == folder
    finally:
        s.close()


@pytest.mark.parametrize("fault", ["missing", "extra file", "the folder itself", "comma"])
def test_a_database_folder_that_is_not_exactly_the_two_files_is_refused_once_and_no_runner_starts(key, creds, tmp_path, fault):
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
    gh, docker = FakeGitHub([run_job(1)], {1: [job(12)]}), FakeDocker()
    rc, out = scale(gh, docker, key, creds=folder)
    assert rc == 0, out
    assert not gh.made("POST", "generate-jitconfig") and not docker.verbs("run")                      # no JIT configuration for the refused one
    assert out.count(" refuse-start label=esi-db ") == 1
    cfg = sc.parse(["--docker", "docker"], {sc.DATABASE_DIR_ENV: str(folder)})
    said = set()
    for _ in range(3):
        sc.poll(cfg, api(gh, key), sc.Docker("docker", FakeDocker(), {}), set(), lambda: NOW, set(), said)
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


def test_the_database_runners_have_their_cap(key, creds):
    jobs = {1: [job(10 + i) for i in range(5)]}
    gh, docker = FakeGitHub([run_job(1)], jobs), FakeDocker()
    assert scale(gh, docker, key, creds=creds)[0] == 0
    assert len(docker.verbs("run")) == sc.MAX_DATABASE_RUNNERS == 2
    gh2, docker2 = FakeGitHub([run_job(1)], jobs), FakeDocker({"pgdt-esi-db-a": NOW - 5, "pgdt-esi-db-b": NOW - 5, "pgdt-esi-db-c": NOW - 5})
    assert scale(gh2, docker2, key, "--max-database-runners", "4", creds=creds)[0] == 0
    assert len(docker2.verbs("run")) == 1                                                             # three running leave room for one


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
    runs = [run_job(1), run_job(2, path=".github/workflows/e2e.yml"), run_job(3), run_job(4, head=FORK, event="pull_request")]
    jobs = {1: [job(11)], 2: [job(21)], 3: [job(31, name="a job that only asks for the label")],
            4: [job(41, status="completed")]}                          # a fork's queued esi-db job would hold the label (fork safety)
    gh, docker = FakeGitHub(runs, jobs), FakeDocker()
    rc, out = scale(gh, docker, key, creds=creds)
    assert rc == 0, out
    assert len(gh.made("POST", "generate-jitconfig")) == 1                                                  # run 1's job alone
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
    jobs = {1: [job(11, name=sc.AGENT_WORK_JOB_PREFIX + "447")],
            2: [job(21, name="agent job: check and open the pull request for issue #447")],
            3: [job(31, name=sc.AGENT_WORK_JOB_PREFIX + "447")]}
    gh, docker = FakeGitHub(runs, jobs), FakeDocker()
    rc, out = scale(gh, docker, key, creds=creds)
    assert rc == 0, out
    assert len(gh.made("POST", "generate-jitconfig")) == 1                                                  # run 1's work job alone
    assert re.search(r"\bpoll label=esi-db queued=1 ", out), out
    assert "job=21" in out and "job=31" in out and out.count(" refuse ") == 2
    assert sc.database_job({"path": agent + "@refs/heads/main"}, {"name": sc.AGENT_WORK_JOB_PREFIX + "1"})
    assert not sc.database_job({"path": agent}, {"name": "agent job: check and open the pull request for issue #1"})
    assert not sc.database_job({"path": ".github/workflows/gates.yml"}, {"name": sc.AGENT_WORK_JOB_PREFIX + "1"})


def test_terraform_yml_s_two_jobs_are_named_as_the_scaler_expects_and_no_pull_request_starts_them():
    wf = yaml.safe_load((ROOT / sc.TERRAFORM_WORKFLOW).read_text(encoding="utf-8"))
    assert sorted(j["name"] for j in wf["jobs"].values()) == sorted(sc.TERRAFORM_JOBS)
    assert all(j["runs-on"][-1] == sc.TFSTATE_LABEL for j in wf["jobs"].values())
    on = wf.get("on", wf.get(True))
    assert not {"pull_request", "pull_request_target", "merge_group"} & set(on)
    assert all(sc.terraform_job({"path": sc.TERRAFORM_WORKFLOW + "@refs/heads/main"}, {"name": n}) for n in sc.TERRAFORM_JOBS)
    assert not any(sc.database_job({"path": sc.TERRAFORM_WORKFLOW}, {"name": n}) for n in sc.TERRAFORM_JOBS)
    assert not sc.terraform_job({"path": sc.DATABASE_WORKFLOW}, {"name": sc.TERRAFORM_JOBS[0]})


def test_the_push_and_the_schedule_wait_for_the_flag_and_a_dispatch_always_runs():
    """A staged rollout: main stays green until the state database is reachable (RUNBOOK's one-time setup ends by setting the flag)."""
    jobs = yaml.safe_load((ROOT / sc.TERRAFORM_WORKFLOW).read_text(encoding="utf-8"))["jobs"]
    for name, event in (("apply", "push"), ("drift", "schedule")):
        cond = jobs[name]["if"]
        assert f"(github.event_name == '{event}' && vars.TERRAFORM_APPLY_ENABLED == 'true')" in cond, name
        assert f"(github.event_name == 'workflow_dispatch' && inputs.run == '{name}')" in cond, name
    runbook = (ROOT / "RUNBOOK.md").read_text(encoding="utf-8")
    assert "TERRAFORM_APPLY_ENABLED" in runbook.split("One-time setup, by the project lead", 1)[1].split("###", 1)[0]


def test_the_database_agent_job_s_work_job_is_named_as_the_scaler_expects():
    wf = yaml.safe_load((ROOT / sc.AGENT_WORKFLOW).read_text(encoding="utf-8"))
    assert wf["jobs"]["work"]["name"].startswith(sc.AGENT_WORK_JOB_PREFIX)
    assert wf["jobs"]["work"]["runs-on"][-1] == sc.DATABASE_LABEL
    assert "publish" not in wf["jobs"]                                       # publish is its own workflow_run workflow, hosted: no database, the App's key
    publish = yaml.safe_load((ROOT / ".github" / "workflows" / "claude_publish.yml").read_text(encoding="utf-8"))
    assert wf["name"] in publish.get("on", publish.get(True))["workflow_run"]["workflows"]
    assert publish["jobs"]["publish"]["runs-on"] == "ubuntu-latest"


# ---- the scaler's copy of GitHub's /meta (RUNBOOK.md, "Runner pool on ESI"; the 2026-12-04 outage)


def meta_mount(key):
    return f"type=bind,source={key.parent / 'runner-pool' / sc.META_FILE},target={sc.META_MOUNT},readonly"


def meta_reads(gh):
    return gh.made("GET", "/meta")


def fresh_gh():
    """A FakeGitHub whose token is already minted, for GitHubMeta alone."""
    gh = FakeGitHub()
    return gh, sc.GitHub(sc.InstallationToken("1", "2", "k", ["power-demand-digital-twin"], sign=fake_sign, call=gh, clock=lambda: NOW), gh)


def test_every_runner_mounts_one_copy_read_with_the_installation_token_once_a_round(key):
    gh, docker = FakeGitHub([run_job(1)], {1: [job(11), job(12), job(13), job(14)]}), FakeDocker()
    rc, out = scale(gh, docker, key, "--max-database-runners", "4")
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
    gh, api_ = fresh_gh()
    meta = sc.GitHubMeta(tmp_path / "state")
    assert meta.current(api_, NOW) == meta.path and meta.age(NOW) == 0
    assert meta.current(api_, NOW + sc.META_MAX_AGE_S) == meta.path and len(meta_reads(gh)) == 1     # an hour old: still good
    gh.meta = {**META, "git": ["192.30.253.0/24"]}
    assert meta.current(api_, NOW + sc.META_MAX_AGE_S + 1) == meta.path and len(meta_reads(gh)) == 2
    assert json.loads(meta.path.read_text(encoding="utf-8"))["git"] == ["192.30.253.0/24"]
    assert meta.age(NOW + sc.META_MAX_AGE_S + 1) == 0 and not list(meta.folder.glob("*.tmp"))       # renamed into place


@pytest.mark.parametrize("fault", ["http 403", "network", "no ranges", "no runner names", "not an object"])
def test_a_failed_read_keeps_the_last_good_copy_and_is_tried_again_only_after_the_retry(tmp_path, monkeypatch, fault):
    gh, api_ = fresh_gh()
    meta = sc.GitHubMeta(tmp_path / "state")
    meta.current(api_, NOW)
    gh.meta = {"http 403": sc.as_app.AppError("[as_app] GET /meta: HTTP 403 rate limit exceeded"),
               "network": sc.as_app.AppError("[as_app] GET /meta: the network failed (URLError)"),
               "no ranges": {**META, "api": []},
               "no runner names": {**META, "domains": {"actions_inbound": {}}},
               "not an object": ["140.82.112.0/20"]}[fault]
    lines = []
    monkeypatch.setattr(sc, "log", lambda action, **f: lines.append((action, f)))
    later = NOW + sc.META_MAX_AGE_S + 10
    assert meta.current(api_, later) == meta.path                                                     # the old copy still goes in
    assert json.loads(meta.path.read_text(encoding="utf-8")) == META
    assert [a for a, _ in lines] == ["meta-failed"] and lines[0][1]["kept"] == "the last copy"
    assert meta.current(api_, later + sc.META_RETRY_S - 1) == meta.path and len(meta_reads(gh)) == 2   # not tried again yet
    gh.meta = META
    assert meta.current(api_, later + sc.META_RETRY_S) == meta.path and len(meta_reads(gh)) == 3
    assert [a for a, _ in lines] == ["meta-failed", "meta"]


def test_with_no_copy_and_a_failed_read_runners_start_without_the_mount_as_before(key):
    gh = FakeGitHub([run_job(1)], {1: [job(11)]}, meta=sc.as_app.AppError("[as_app] GET /meta: HTTP 403 rate limit exceeded"))
    docker = FakeDocker()
    rc, out = scale(gh, docker, key)
    assert rc == 0 and " error " not in out, out
    (argv, _), = docker.verbs("run")
    assert [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"] == [creds_mount(key.parent / "dev-db" / "runner")]
    assert " meta-failed " in out and "runners read api.github.com themselves" in out


@pytest.mark.skipif(os.name != "posix", reason="file modes are POSIX's")
def test_the_copy_is_0600_in_a_0700_folder(tmp_path):
    folder = tmp_path / "state"
    folder.mkdir(mode=0o755)
    folder.chmod(0o755)
    _gh, api_ = fresh_gh()
    meta = sc.GitHubMeta(folder)
    meta.current(api_, NOW)
    assert folder.stat().st_mode & 0o777 == 0o700 and meta.path.stat().st_mode & 0o777 == 0o600


def test_run_argv_mounts_the_meta_copy_read_only_first():
    copy = "/home/a/.config/pgdt/runner-pool/github-meta.json"
    want = f"type=bind,source={copy},target=/etc/pgdt/github-meta.json,readonly"
    argv = sc.Docker.run_argv("pgdt-esi-db-x", "pgdt-runner", NOW, (sc.DATABASE_LABEL, "/home/a/.config/pgdt/dev-db/runner"), meta=copy)
    assert [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"][0] == want and argv[-1] == "pgdt-runner"
    assert not any(sc.META_MOUNT in a for a in argv if a.startswith(("--env", "PGDT_")))
    assert not any(sc.META_MOUNT in a for a in sc.Docker.run_argv("pgdt-esi-db-x", "pgdt-runner", NOW, (sc.DATABASE_LABEL, "/home/a/runner")))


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
