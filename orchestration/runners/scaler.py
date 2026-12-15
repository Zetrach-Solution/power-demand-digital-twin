"""The runner pool's scaler (RUNBOOK.md, "Runner pool on ESI"): one ephemeral GitHub Actions runner container for each queued job labelled
esi-db, on the ESI server's rootless Docker. Every other job runs on GitHub-hosted runners.

    python3 -m orchestration.runners                 # the user unit pgdt-runner-scaler.service: poll every 15 s, for ever
    python3 -m orchestration.runners --once          # one poll, then exit (0, or 1 when the poll failed)
    python3 -m orchestration.runners --dry-run       # reads GitHub and Docker; starts, stops and deletes nothing, and says what it would

The mainstream form, GitHub's own: an ephemeral runner with a just-in-time (JIT) configuration. For each runner the scaler asks
`POST /orgs/{org}/actions/runners/generate-jitconfig` for a configuration that registers one runner for one job, and starts one container
of the runner image (the `runner` stage of .devcontainer/Dockerfile) with it; the runner takes one job, deregisters itself and exits, and
`docker run --rm` removes the container. GitHub's Actions Runner Controller does the same on Kubernetes, which the ESI server does not have.

The label esi-db (--label takes it and only it) serves the gates workflow's database job and the database agent job's `work` job alone: a
runner is started only for a queued job of .github/workflows/gates.yml whose name is that job's (DATABASE_WORKFLOW, DATABASE_JOB), or of
.github/workflows/claude_db.yml whose name begins AGENT_WORK_JOB_PREFIX, of a run whose head repository is the run's own. Its containers
join the network pgdt-dev, where the development database answers as pgdt-dev-db:5432 (db/dev_database.py), and get the read-only role's
two files, `dsn` and `pgpass`, by a read-only mount at /etc/pgdt/ci-ro of the folder db/dev_database.py writes for them
(PGDT_RUNNER_DB_CREDENTIALS, default ~/.config/pgdt/dev-db/runner); PGDT_CI_RO_DSN_FILE names the DSN file there (dt/db/client.py's
read-only route). The folder is checked before a runner starts, and never read: it must hold those two files and nothing else, inside a
secrets folder only this account may enter.
Each poll, in order:
  1. Docker: the running containers labelled pgdt.runner-pool=esi-db. One older than --max-age (6 h) is stopped.
  2. GitHub: the organisation's runners of this pool, each told by the label it was registered with and its name's prefix together
     (pool_label), so a runner of another pool of the organisation is never touched. One that is offline and has no running container
     (its container died, or the scaler stopped it) is deleted. A runner whose container is still running is never deleted, so a runner
     that has not connected yet is safe.
  3. GitHub: the queued jobs of each configured repository (its runs queued or in progress, then each run's jobs) whose labels hold esi-db
     and no label its runners lack. A run whose head repository is not the run's own repository (a pull request from a fork, or a run a
     fork's run chained to), or whose repository is not configured, is refused and logged once. A refused run of a configured
     repository still has its jobs read, as data: a JIT runner takes the next queued job its labels match, not the job it was started
     for, so while a refused run holds a queued job a pool runner could take, the label is held (fork safety, below).
  4. Unless the label is held, starts min(queued - idle, --max-database-runners - running) runners, where idle is the running containers
     whose runner is not busy (a container whose runner has not taken a job yet will take one of the queued jobs, so it is not started
     twice).

GitHub's published addresses. Every runner's egress allowlist (.devcontainer/egress-allowlist.sh) needs GitHub's `/meta`: its address
ranges and the names a runner reaches. Read without a token, as the script does outside the pool, it counts against GitHub's 60 requests
an hour for one address, which every container of the server shares: on 2026-12-04 the pool started about 260 containers in 25 minutes,
`/meta` answered 403, and every container exited at its start. So the scaler reads `/meta` itself, with the installation token (5,000
an hour), when a runner is about to start and its copy is older than META_MAX_AGE_S; it keeps the copy in its state folder
(PGDT_RUNNER_STATE, default ~/.config/pgdt/runner-pool, mode 0700) as github-meta.json (0600, written to a temporary file and renamed
over it), and mounts it read-only at META_MOUNT into every runner. A failed read keeps the last good copy and is tried
again after META_RETRY_S; with no copy at all a runner starts without the mount and the script reads `/meta` itself, as before.

Fork safety. The runner group (esi: this repository only), the same-repository `if` on every self-hosted job (tests/unit/
test_runner_labels.py) and the approval of a fork's runs come first; a fork's pull_request run executes the fork's own copy of the
workflow, so the `if` binds only an honest fork. The scaler is the part a fork cannot edit: while a refused run's queued job could be
taken by a pool runner (any job the label matches, not only the database job), it registers no runner (no JIT configuration is asked
for), stops the idle containers, which would take the job, and logs `hold` once for each such job; a pool container found running a
refused run's job is stopped. The hold lasts until the refused run is cancelled or its jobs leave the queue (GitHub drops a job no
runner takes after 24 hours): failing closed costs the database jobs that wait, never a fork's job on a runner.

Secrets. The GitHub App pgdt-runners's private key is named by path only (PGDT_RUNNER_APP_KEY, default ~/.config/pgdt/runner-app.pem,
refused when anyone but its owner may read it): governance/as_app.py's signer hands the path to openssl, so the key never enters this
process. The JWT, the installation token and each JIT configuration are never printed or logged. A JIT configuration reaches `docker run` in
that one process's environment (`--env ACTIONS_RUNNER_INPUT_JITCONFIG`, the name alone on the command line), never as an argument, which any
account of the server could read in the process list; the runner reads it from there, as Actions Runner Controller passes it. The
installation token is scoped to the configured repositories and to the two permissions the scaler uses, and minted again five minutes
before it expires.

The HTTP and JWT path is governance/as_app.py's (one mechanism per concern: the App's JWT, openssl's signature, the retrying request), so
the scaler needs only the standard library and runs on the host's own Python 3.10 or later. Each action is one line on standard output,
which the unit's journal keeps.

Image rebuild (--rebuild-image, the host's unit sets it). At most every IMAGE_CHECK_S, before a poll, the scaler fetches origin/main in its own
checkout and compares the sha256 of main's requirements_lock.txt with the one baked in the image (/opt/venv/.pgdt-lock-sha256). When they differ
it tags the image :prev and builds the runner stage from `git archive origin/main`; Docker's cache keys the environment's layer on the lock, so
only that layer and the ones after it run again. The next runner started uses the new image. A failed check or build is one `image-failed` line.

Watchdog (--stale-minutes, 10). A job queued longer than that while no pool runner is online and idle is logged `stale` with its
job id, once, and gets one more runner (within the cap). The runs are read from the queued and in-progress lists and from the newest page
of every run not completed, since on 2026-12-06 a database job stayed queued for 30 minutes and no poll listed it.

A failed poll is one line and the next poll tries again. One that failed for a passing reason (as_app's AppError.transient: the network
failed or an answer was cut short, or GitHub answered a 5xx or 429) is logged `transient`, and the next poll waits twice as long as the
last, from twice the interval up to BACKOFF_MAX_S; a good poll goes back to the interval. Any other failure (a 4xx but 429: a bad token, a
missing permission) is logged `error` and tried again after the interval, as before. On 2026-12-04 an answer cut short after a GitHub 502
(http.client.IncompleteRead) escaped as_app's request and stopped the scaler, and CI waited about 25 minutes.
"""
from __future__ import annotations

import argparse
import calendar
import hashlib
import importlib.util
import json
import os
import pathlib
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
_AS_APP_SPEC = importlib.util.spec_from_file_location("pgdt_as_app", ROOT / "governance" / "as_app.py")
as_app = importlib.util.module_from_spec(_AS_APP_SPEC)
_AS_APP_SPEC.loader.exec_module(as_app)

# The GitHub App pgdt-runners (organisation self-hosted runners: write; actions: read), installed on the organisation. Not secrets.
APP_ID = "6025156"
INSTALLATION = "188247194"
KEY_ENV = "PGDT_RUNNER_APP_KEY"
KEY_DEFAULT = (".config", "pgdt", "runner-app.pem")                  # under the account's home
PERMISSIONS = {"organization_self_hosted_runners": "write", "actions": "read"}
TOKEN_MARGIN_S = 300                                                  # a token is minted again this long before it expires

DATABASE_LABEL = "esi-db"                                             # the database jobs: the pool's runners alone reach the database
RUNNER_LABELS = ("self-hosted", "linux", "x64", DATABASE_LABEL)       # every label a pool runner carries
PREFIX = f"pgdt-{DATABASE_LABEL}-"                                    # the name every pool runner and container begins with
RUNNER_GROUP_ID = 3                                                   # esi: this repository only; public repositories only by the project lead's word (RUNBOOK)
INTERVAL_S = 15
BACKOFF_MAX_S = 240                                                   # the longest wait after transient failures (15 s doubled four times)
MAX_DATABASE_RUNNERS = 2                                              # one database: as many as the Windows host had contracts runners
MAX_AGE_S = 6 * 3600
STALE_MINUTES = 10                                                    # a job queued this long with no idle runner of its label: the watchdog
IMAGE = "pgdt-runner"                                                 # docker buildx build --target runner -t pgdt-runner (RUNBOOK)
DOCKERFILE = ".devcontainer/Dockerfile"
LOCK_FILE = "requirements_lock.txt"
BAKED_LOCK = "/opt/venv/.pgdt-lock-sha256"                            # the Dockerfile writes the lock's sha256 here
MAIN_REF = "origin/main"
IMAGE_CHECK_S = 300                                                   # --rebuild-image looks at main's lock this often
IMAGE_BUILD_TIMEOUT_S = 3600
CPUS = "6"
MEMORY = "16g"
PIDS_LIMIT = "4096"
# The agent sandbox's runArgs (.devcontainer/devcontainer.json; a test holds them equal): the egress allowlist script sets iptables and an
# ipset at each start, which needs NET_ADMIN and NET_RAW, and IPv6 is off so that it fails closed.
CONTAINER_CAPS = ("--cap-add=NET_ADMIN", "--cap-add=NET_RAW", "--sysctl=net.ipv6.conf.all.disable_ipv6=1")
JIT_ENV = "ACTIONS_RUNNER_INPUT_JITCONFIG"
CPUS_ENV = "PGDT_CPUS"  # the container's CPU quota, for a job to size its workers by
POOL_LABEL_KEY = "pgdt.runner-pool"                                   # the container labels the clean-up selects by
STARTED_KEY = "pgdt.runner-pool.started"                              # the start time, Unix seconds
# The database job's runners (label esi-db). The network is db/dev_database.py's DEVDB.network, the variable dt/db/client.py's READ_ONLY_DSN_SETTING,
# and the mount point the folder whose presence makes the egress allowlist (.devcontainer/egress-allowlist.sh) admit pgdt-dev-db:5432. A test
# holds each equal to its source, since this file imports nothing of the repository but governance/as_app.py.
DATABASE_NETWORK = "pgdt-dev"
DATABASE_DIR_ENV = "PGDT_RUNNER_DB_CREDENTIALS"
DATABASE_DIR_DEFAULT = (".config", "pgdt", "dev-db", "runner")      # under the account's home; db/dev_database.py writes it
DATABASE_FILES = ("dsn", "pgpass")
DATABASE_MOUNT = "/etc/pgdt/ci-ro"
DSN_FILE_ENV = "PGDT_CI_RO_DSN_FILE"
# The scaler's copy of GitHub's /meta (the module's docstring), mounted into every runner. META_MOUNT is egress-allowlist.sh's GITHUB_META_FILE,
# and META_KEYS and META_DOMAINS its GITHUB_META_KEYS and RUNNER_META_DOMAINS (a test holds each equal). No variable names the file in the
# container: sudo resets the environment, so the script, run as root, reads only its fixed path.
STATE_ENV = "PGDT_RUNNER_STATE"
STATE_DEFAULT = (".config", "pgdt", "runner-pool")                    # under the account's home
META_FILE = "github-meta.json"
META_MOUNT = "/etc/pgdt/github-meta.json"
META_KEYS = ("web", "api", "git")
META_DOMAINS = ("actions_inbound", "full_domains")
META_MAX_AGE_S = 3600
META_RETRY_S = 300
# The one job an esi-db runner is started for: the workflow file of its run and the job's name (gates.yml's `gates` job; a test holds both).
DATABASE_WORKFLOW = ".github/workflows/gates.yml"
DATABASE_JOB = "contracts, golden, imports (needs the database)"
# The database agent job's `work` job (decision 0066) is the second one: it reads the database as the same read-only role. Its name carries
# the issue number, so the name is matched by its prefix (a test holds the workflow and the name).
AGENT_WORKFLOW = ".github/workflows/claude_db.yml"
AGENT_WORK_JOB_PREFIX = "agent job: the model's work on issue #"
PER_PAGE = 100
MAX_PAGES = 50


class ScalerError(Exception):
    """A refusal or a failed step, with a message that holds no secret."""


def stamp(clock=time.time):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(clock()))


def log(action, **fields):
    """One line per action. Values with a space are quoted. Never given a secret."""
    parts = [f"{k}={json.dumps(v) if ' ' in str(v) else v}" for k, v in fields.items()]
    print(" ".join([stamp(), action, *parts]), flush=True)


def database_dir(environ=None, home=None):
    """The folder of the read-only role's files for the database job's runners: PGDT_RUNNER_DB_CREDENTIALS, else ~/.config/pgdt/dev-db/runner."""
    environ = os.environ if environ is None else environ
    return pathlib.Path(environ.get(DATABASE_DIR_ENV) or pathlib.Path(home or pathlib.Path.home()).joinpath(*DATABASE_DIR_DEFAULT))


def database_credentials(path):
    """`path` when it may be mounted into a database runner, else ScalerError. Its entries are listed and their modes read; no file is read.

    It must be a folder (not a link) holding exactly DATABASE_FILES, each a plain file (not a link, which could name the superuser's password
    beside it), none writable by group or others and all this account's, inside a folder no other account may enter. The files are 0644
    so that the container's user, whom rootless Docker maps to another id, can read them; the folder around them keeps the server's other
    accounts out (db/dev_database.py writes them so)."""
    path = pathlib.Path(path)
    if "," in str(path):
        raise ScalerError(f"{path} has a comma, which a --mount option cannot carry")
    if path.is_symlink() or not path.is_dir():
        raise ScalerError(f"{path} is not a folder: `archive_warehouse.py devdb runner-files` writes it (RUNBOOK, \"Runner pool on ESI\")")
    names = sorted(p.name for p in path.iterdir())
    if names != sorted(DATABASE_FILES):
        raise ScalerError(f"{path} must hold {' and '.join(DATABASE_FILES)} and nothing else; it holds {len(names)} entries")
    files = [path / n for n in DATABASE_FILES]
    if any(f.is_symlink() or not f.is_file() for f in files):
        raise ScalerError(f"{path}: {' and '.join(DATABASE_FILES)} must be plain files, not links")
    if os.name == "posix":
        if path.parent.stat().st_mode & 0o077:
            raise ScalerError(f"{path.parent} may be entered by other accounts (mode {path.parent.stat().st_mode & 0o777:o}): chmod 700 it")
        for p in (path, *files):
            st = p.stat()
            if st.st_mode & 0o022 or st.st_uid != os.getuid():
                raise ScalerError(f"{p} is writable by others or is not this account's (mode {st.st_mode & 0o777:o}): refused")
    return path


def state_dir(environ=None, home=None):
    """The scaler's state folder: PGDT_RUNNER_STATE, else ~/.config/pgdt/runner-pool."""
    environ = os.environ if environ is None else environ
    return pathlib.Path(environ.get(STATE_ENV) or pathlib.Path(home or pathlib.Path.home()).joinpath(*STATE_DEFAULT))


def check_meta(meta):
    """`meta` when it holds what egress-allowlist.sh reads (META_KEYS' ranges, and the names under domains.<META_DOMAINS>), else
    ScalerError. The script checks each entry again; this keeps a broken answer from replacing a good copy."""
    def strings(value):
        return isinstance(value, list) and value and all(isinstance(x, str) and x for x in value)
    if not isinstance(meta, dict):
        raise ScalerError("GitHub's /meta answered with no object")
    missing = [k for k in META_KEYS if not strings(meta.get(k))]
    names = meta.get("domains")
    for part in META_DOMAINS:
        names = names.get(part) if isinstance(names, dict) else None
    if not strings(names):
        missing.append("domains." + ".".join(META_DOMAINS))
    if missing:
        raise ScalerError(f"GitHub's /meta has no list under {', '.join(missing)}")
    return meta


class GitHubMeta:
    """The copy of GitHub's /meta in the state folder (the module's docstring). Its file's modification time is the time it was read."""

    def __init__(self, folder, fetch_retry=META_RETRY_S, max_age=META_MAX_AGE_S):
        self.folder = pathlib.Path(folder)
        self.path = self.folder / META_FILE
        self._retry, self._max_age, self._failed = fetch_retry, max_age, None

    def age(self, now):
        """Seconds since the copy was read, or None when there is none."""
        return now - self.path.stat().st_mtime if self.path.is_file() else None

    def current(self, gh, now, dry_run=False):
        """The copy's path for a runner to mount, read again first when it is older than max_age (or missing) and no read failed within
        the last fetch_retry seconds; None when there is no copy. A dry run reads and writes nothing."""
        age = self.age(now)
        stale = age is None or age > self._max_age
        if stale and not dry_run and (self._failed is None or now - self._failed >= self._retry):
            try:
                if "," in str(self.path):
                    raise ScalerError(f"{self.path} has a comma, which a --mount option cannot carry")
                meta = check_meta(gh.request("GET", "/meta"))
                self._write(json.dumps(meta, separators=(",", ":")) + "\n", now)
            except (ScalerError, as_app.AppError, OSError, ValueError) as e:
                self._failed = now
                why = e.code if isinstance(e, as_app.AppError) and isinstance(e.code, str) else str(e)
                log("meta-failed", why=why, kept="the last copy" if age is not None else "none: runners read api.github.com themselves")
            else:
                self._failed = None
                log("meta", file=str(self.path), ranges=sum(len(meta[k]) for k in META_KEYS))
        if "," in str(self.path) or not self.path.is_file():
            return None
        return self.path

    def _write(self, text, now):
        self.folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        os.chmod(self.folder, 0o700)              # mkdir's mode is cut by the umask, and a folder that exists keeps its own
        tmp = self.path.with_name(self.path.name + ".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.chmod(tmp, 0o600)
        os.utime(tmp, (now, now))
        os.replace(tmp, self.path)


def key_file(environ=None, home=None):
    """The App key's path: PGDT_RUNNER_APP_KEY, else ~/.config/pgdt/runner-app.pem. Checked for existence and for its mode; never read."""
    environ = os.environ if environ is None else environ
    path = pathlib.Path(environ.get(KEY_ENV) or pathlib.Path(home or pathlib.Path.home()).joinpath(*KEY_DEFAULT))
    if not path.is_file():
        raise ScalerError(f"{KEY_ENV} names no file: {path} (the pgdt-runners App's key, by path)")
    if os.name == "posix" and path.stat().st_mode & 0o077:
        raise ScalerError(f"the App key {path} may be read by others than its owner: chmod 600 it")
    return path


def expires_at(text):
    """GitHub's `expires_at` (2026-12-02T14:00:00Z) as Unix seconds."""
    return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ"))


class InstallationToken:
    """The App installation's token, minted on first use and again TOKEN_MARGIN_S before it expires. Its value is never shown."""

    def __init__(self, app_id, installation, key, repositories, sign=None, call=None, clock=time.time, margin=TOKEN_MARGIN_S):
        self._app_id, self._installation, self._key = str(app_id), str(installation), key
        self._repositories = list(repositories)
        self._sign, self._call, self._clock, self._margin = sign, call, clock, margin
        self._token, self._expires = None, 0.0
        self.minted = 0

    def __repr__(self):
        return f"<installation token of App {self._app_id} (not shown)>"

    def value(self):
        now = self._clock()
        if self._token is None or self._expires - now < self._margin:
            self._mint(now)
        return self._token

    def _mint(self, now):
        sign = self._sign or as_app.sign
        call = self._call or as_app._call
        jwt = sign(as_app.jwt_signing_input(self._app_id, now), str(self._key))
        tok = call("POST", f"{as_app.API}/app/installations/{self._installation}/access_tokens", f"Bearer {jwt}",
                   {"repositories": self._repositories, "permissions": PERMISSIONS})
        self._token, self._expires = tok["token"], expires_at(tok["expires_at"])
        self.minted += 1
        log("token", minted=self.minted, expires=tok["expires_at"])


class GitHub:
    """GitHub's REST API with the installation token, through governance/as_app.py's request (retries a 5xx; a 4xx is the answer)."""

    def __init__(self, token, call=None):
        self._token, self._call = token, call

    def request(self, method, path, body=None):
        call = self._call or as_app._call
        return call(method, f"{as_app.API}{path}", f"Bearer {self._token.value()}", body)

    def pages(self, path, key):
        """Every item of a paginated list: `key` of each page, PER_PAGE at a time."""
        out, sep = [], "&" if "?" in path else "?"
        for page in range(1, MAX_PAGES + 1):
            got = (self.request("GET", f"{path}{sep}per_page={PER_PAGE}&page={page}") or {}).get(key) or []
            out += got
            if len(got) < PER_PAGE:
                break
        return out


class Docker:
    """The docker CLI of the account's rootless Docker (DOCKER_HOST from the environment)."""

    def __init__(self, exe, run=subprocess.run, environ=None):
        self.exe, self._run_fn = exe, run
        self._environ = dict(os.environ if environ is None else environ)

    def _run(self, args, env=None):
        return self._run_fn([self.exe, *args], capture_output=True, text=True, env=env or self._environ, timeout=120)

    def running(self):
        """{container name: start time in Unix seconds (0 when the label is missing)} of the pool's running containers."""
        p = self._run(["ps", "--filter", f"label={POOL_LABEL_KEY}={DATABASE_LABEL}", "--format", "{{.Names}} {{.Label \"" + STARTED_KEY + "\"}}"])
        if p.returncode:
            raise ScalerError(f"docker ps failed (exit {p.returncode}): {(p.stderr or '').strip()[:200]}")
        out = {}
        for line in (p.stdout or "").splitlines():
            name, _, started = line.strip().partition(" ")
            if name:
                out[name] = int(started) if started.strip().isdigit() else 0
        return out

    @staticmethod
    def run_argv(name, image, started, database, cpus=CPUS, memory=MEMORY, pids_limit=PIDS_LIMIT, meta=None):
        """`docker run`'s arguments for one runner. The JIT configuration is named here, never given: its value is in the environment.
        The CPU quota goes in as CPUS_ENV too: a job sizes its workers by it, since nproc counts the host's cores and the job's user
        cannot read the container's cgroup cpu.max. `database`, the folder database_credentials() passed: the network pgdt-dev, the folder
        mounted read-only at DATABASE_MOUNT, and DSN_FILE_ENV naming the DSN file there (a path: the DSN holds no password, and no command
        line or environment names the password file's content). `meta`, the scaler's copy of GitHub's /meta (GitHubMeta.current), is
        mounted read-only at META_MOUNT when there is one."""
        if database is None:
            raise ScalerError("a pool runner starts only with the database folder database_credentials() passed")
        extra = []
        if meta is not None:
            extra = ["--mount", f"type=bind,source={meta},target={META_MOUNT},readonly"]
        extra += ["--network", DATABASE_NETWORK,
                  "--mount", f"type=bind,source={database},target={DATABASE_MOUNT},readonly",
                  "--env", f"{DSN_FILE_ENV}={DATABASE_MOUNT}/{DATABASE_FILES[0]}"]
        return ["run", "--detach", "--rm", "--name", name,
                "--label", f"{POOL_LABEL_KEY}={DATABASE_LABEL}", "--label", f"{STARTED_KEY}={int(started)}",
                f"--cpus={cpus}", f"--memory={memory}", f"--pids-limit={pids_limit}",
                *CONTAINER_CAPS, *extra, "--env", JIT_ENV, "--env", f"{CPUS_ENV}={cpus}", image]

    def start(self, name, jit, image, started, database, cpus=CPUS, memory=MEMORY, pids_limit=PIDS_LIMIT, meta=None):
        env = dict(self._environ)
        env[JIT_ENV] = jit
        p = self._run(self.run_argv(name, image, started, database, cpus, memory, pids_limit, meta), env=env)
        if p.returncode:
            raise ScalerError(f"docker run {name} failed (exit {p.returncode}): {(p.stderr or '').strip()[:200]}")

    def baked_lock(self, image):
        """The lock sha256 baked into `image` (BAKED_LOCK), or None when there is no such image or file."""
        p = self._run(["run", "--rm", "--entrypoint", "cat", image, BAKED_LOCK])
        return (p.stdout or "").strip() or None if p.returncode == 0 else None

    def build(self, image, context, keep_previous):
        """Builds the runner stage of DOCKERFILE from the tar `context` (stdin), as RUNBOOK's "Build the image" does; the build cache keys the
        environment's layer on the lock, so only that layer and the ones after it run again. The old image is kept as <image>:prev first."""
        if keep_previous:
            p = self._run(["tag", f"{image}:latest", f"{image}:prev"])
            if p.returncode:
                raise ScalerError(f"docker tag {image}:prev failed (exit {p.returncode}): {(p.stderr or '').strip()[:200]}")
        with open(context, "rb") as fh:
            p = self._run_fn([self.exe, "buildx", "build", "--load", "--target", "runner", "-t", image, "-f", DOCKERFILE, "-"],
                             stdin=fh, capture_output=True, text=True, env=self._environ, timeout=IMAGE_BUILD_TIMEOUT_S)
        if p.returncode:
            raise ScalerError(f"docker build {image} failed (exit {p.returncode}): {(p.stderr or '').strip()[-200:]}")

    def stop(self, name):
        p = self._run(["stop", "--time", "30", name])
        if p.returncode:
            raise ScalerError(f"docker stop {name} failed (exit {p.returncode}): {(p.stderr or '').strip()[:200]}")


def ensure_image(cfg, docker, run, now, state):
    """Rebuilds the runner image when main's requirements_lock.txt differs from the sha256 baked in it (--rebuild-image). Checked at most
    every IMAGE_CHECK_S (`state` keeps the time); the checkout's `git fetch` and `git show` read main's lock, `git archive` makes the build
    context from main's tree. A failure is one `image-failed` line, never raised: the pool goes on with the image it has."""
    if not cfg.rebuild_image or now - state.get("checked", -IMAGE_CHECK_S) < IMAGE_CHECK_S:
        return
    state["checked"] = now
    git = shutil.which("git") or "git"
    try:
        def g(*args, **kw):
            p = run([git, "-C", str(ROOT), *args], capture_output=True, timeout=300, **kw)
            if p.returncode:
                raise ScalerError(f"git {args[0]} failed (exit {p.returncode}): {(p.stderr or b'').decode(errors='replace').strip()[:200]}")
            return p
        g("fetch", "--quiet", "origin", "main")
        wanted = hashlib.sha256(g("show", f"{MAIN_REF}:{LOCK_FILE}").stdout).hexdigest()
        baked = docker.baked_lock(cfg.image)
        if baked == wanted:
            return
        if cfg.dry_run:
            log("would-build", image=cfg.image, baked=baked or "none", main=wanted)
            return
        log("image-build", image=cfg.image, baked=baked or "none", main=wanted)
        with tempfile.TemporaryDirectory() as tmp:
            context = os.path.join(tmp, "context.tar")
            g("archive", "--format=tar", "-o", context, MAIN_REF)
            docker.build(cfg.image, context, keep_previous=baked is not None)
        log("image-built", image=cfg.image, lock=wanted)
    except (ScalerError, OSError, subprocess.SubprocessError) as e:
        log("image-failed", why=str(e)[:300])


def refusal(run, repository):
    """Why a workflow run gets no runner, or None. Only a run of a configured repository whose code is that repository's own."""
    base = (run.get("repository") or {}).get("full_name")
    head = (run.get("head_repository") or {}).get("full_name")
    if base != repository:
        return f"its repository {base} is not {repository}"
    if head != base:
        return f"its head repository {head} is not {base} (a fork's code)"
    return None


def takes(job_labels):
    """True when a pool runner can take a job with these labels: the pool's label is among them, and none the pool's runners lack."""
    wanted = {str(x).lower() for x in job_labels}
    return DATABASE_LABEL in wanted and wanted <= {x.lower() for x in RUNNER_LABELS}


def pool_label(runner):
    """DATABASE_LABEL for a registered runner of this pool, else None: it carries that label and its name begins PREFIX, as every runner
    the scaler registers does. A runner of another pool of the organisation (its label or its name another) is never the scaler's."""
    names = {str(x.get("name", "")).lower() for x in runner.get("labels") or [] if isinstance(x, dict)}
    return DATABASE_LABEL if DATABASE_LABEL in names and str(runner.get("name", "")).startswith(PREFIX) else None


def database_job(run, job):
    """True for the jobs an esi-db runner is started for: DATABASE_JOB of a run of DATABASE_WORKFLOW, and the `work` job of a run of
    AGENT_WORKFLOW."""
    path, name = str(run.get("path") or "").split("@", 1)[0], str(job.get("name") or "")
    return (path == DATABASE_WORKFLOW and name == DATABASE_JOB) or (path == AGENT_WORKFLOW and name.startswith(AGENT_WORK_JOB_PREFIX))


def created_s(job):
    """A job's `created_at` (when it was queued) as Unix seconds, or None when it has none or GitHub's form changed."""
    try:
        return expires_at(str(job.get("created_at")))
    except ValueError:
        return None


def queued_jobs(gh, repositories, refused, foreign=None, ages=None):
    """[(repository, run id, job id, job name)]: every queued job a pool runner can take, from one read of the runs and their jobs. A
    refused run, and a job labelled esi-db that is not a database job, is logged once (`refused` holds what was logged).

    `foreign`, when given, is filled with what a refused run of a configured repository holds: under "queued" [(repository, run id, job
    id)] for each of its queued jobs a pool runner could take (whatever its name: a runner takes any queued job its labels match), and
    under "running" [(repository, run id, job id, runner name)] for each of its jobs in progress. Its jobs are read as data and never
    counted for a runner.

    The runs are those GitHub lists as queued or in progress, and also the newest page of all runs whose status is anything but completed:
    on 2026-12-06 a database job stayed queued for 30 minutes while no poll listed it (its run was `queued` while other jobs of it had
    completed), so the status filter alone is not trusted. `ages`, when given, is filled with {job id: Unix seconds it was queued} for
    each queued job counted."""
    out = []
    if foreign is not None:
        foreign.update({"queued": [], "running": []})
    for repo in repositories:
        runs = {}
        for status in ("queued", "in_progress"):
            for r in gh.pages(f"/repos/{repo}/actions/runs?status={status}", "workflow_runs"):
                runs[r["id"]] = r
        newest = (gh.request("GET", f"/repos/{repo}/actions/runs?per_page={PER_PAGE}&page=1") or {}).get("workflow_runs") or []
        for r in newest:
            if r.get("status") != "completed":
                runs.setdefault(r["id"], r)
        for run_id, run in sorted(runs.items()):
            why = refusal(run, repo)
            if why:
                if run_id not in refused:
                    refused.add(run_id)
                    log("refuse", repository=repo, run=run_id, event=run.get("event"), why=why)
                if foreign is not None and (run.get("repository") or {}).get("full_name") == repo:
                    for job in gh.pages(f"/repos/{repo}/actions/runs/{run_id}/jobs?filter=latest", "jobs"):
                        if job.get("status") == "queued" and takes(job.get("labels") or []):
                            foreign["queued"].append((repo, run_id, job["id"]))
                        elif job.get("status") == "in_progress" and job.get("runner_name"):
                            foreign["running"].append((repo, run_id, job["id"], str(job["runner_name"])))
                continue
            for job in gh.pages(f"/repos/{repo}/actions/runs/{run_id}/jobs?filter=latest", "jobs"):
                if job.get("status") != "queued" or not takes(job.get("labels") or []):
                    continue
                if not database_job(run, job):
                    if ("job", job["id"]) not in refused:
                        refused.add(("job", job["id"]))
                        log("refuse", repository=repo, run=run_id, job=job["id"], label=DATABASE_LABEL,
                            why=f"only {DATABASE_WORKFLOW}'s job {json.dumps(DATABASE_JOB)} and {AGENT_WORKFLOW}'s `work` job "
                                f"gets a runner of {DATABASE_LABEL}")
                    continue
                out.append((repo, run_id, job["id"], job.get("name", "")))
                if ages is not None and created_s(job) is not None:
                    ages[job["id"]] = created_s(job)
    return out


def plan(queued, running, busy, max_runners):
    """How many runners to start: the queued jobs the idle containers do not cover, within what the maximum leaves."""
    idle = max(running - busy, 0)
    return max(min(queued - idle, max_runners - running), 0)


def start_one(cfg, gh, docker, now, database, meta=None):
    name = f"{PREFIX}{time.strftime('%Y%m%d%H%M%S', time.gmtime(now))}-{secrets.token_hex(3)}"
    labels = list(RUNNER_LABELS)
    if cfg.dry_run:
        log("would-start", name=name, labels=",".join(labels), group=cfg.runner_group_id, image=cfg.image,
            network=DATABASE_NETWORK, mount=DATABASE_MOUNT)
        return False
    got = gh.request("POST", f"/orgs/{cfg.org}/actions/runners/generate-jitconfig",
                     {"name": name, "runner_group_id": cfg.runner_group_id, "labels": labels, "work_folder": "_work"})
    runner_id = got["runner"]["id"]
    try:
        docker.start(name, got["encoded_jit_config"], cfg.image, now, database, cfg.cpus, cfg.memory, cfg.pids_limit, meta)
    except ScalerError as e:
        log("start-failed", name=name, runner=runner_id, why=str(e))
        gh.request("DELETE", f"/orgs/{cfg.org}/actions/runners/{runner_id}")
        log("delete", runner=name, id=runner_id, why="its container did not start")
        return False
    log("start", name=name, runner=runner_id, labels=",".join(labels), image=cfg.image)
    return True


def poll(cfg, gh, docker, refused, clock=time.time, held=None, said=None, meta=None):
    """One round: reap, count, start. Returns the round's counts. `held` keeps the ids of runners whose delete GitHub refused, and `said`
    the refusals of the database runners' folder already logged, across rounds. `meta`, a GitHubMeta, gives the copy of GitHub's /meta
    that every runner started in the round mounts (none when not given)."""
    held = set() if held is None else held
    said = set() if said is None else said
    now = int(clock())
    stopped = 0
    alive = docker.running()
    for name, started in sorted(alive.items()):
        if started and now - started > cfg.max_age:
            if cfg.dry_run:
                log("would-stop", name=name, age_s=now - started)
            else:
                docker.stop(name)
                log("stop", name=name, age_s=now - started, why=f"older than {cfg.max_age} s")
            stopped += 1
    alive = {n: s for n, s in alive.items() if not (s and now - s > cfg.max_age)}

    runners = [r for r in gh.pages(f"/orgs/{cfg.org}/actions/runners", "runners") if pool_label(r) == DATABASE_LABEL]
    deleted = 0
    for r in runners:
        if r.get("status") == "offline" and r["name"] not in alive:
            if cfg.dry_run:
                log("would-delete", runner=r["name"], id=r["id"])
            else:
                try:
                    gh.request("DELETE", f"/orgs/{cfg.org}/actions/runners/{r['id']}")
                except as_app.AppError as e:
                    # GitHub refuses (HTTP 422) while it still counts the runner as busy, as after a container died mid-job. The round
                    # goes on, so one such runner never stops the pool; the refusal is logged once and the delete is tried again each round.
                    if r["id"] not in held:
                        held.add(r["id"])
                        log("delete-refused", runner=r["name"], id=r["id"], why=e.code if isinstance(e.code, str) else str(e))
                    continue
                held.discard(r["id"])
                log("delete", runner=r["name"], id=r["id"], why="offline with no running container")
            deleted += 1
    foreign = {}
    ages = {}
    queued = queued_jobs(gh, cfg.repositories, refused, foreign, ages)

    def stop(name, **why):
        nonlocal stopped
        if cfg.dry_run:
            log("would-stop", name=name, **why)
        else:
            docker.stop(name)
            log("stop", name=name, **why)
        alive.pop(name, None)
        stopped += 1

    # A pool container running a refused run's job (it took it before a hold could): stopped, every round it is seen.
    for repo, run_id, job_id, runner_name in foreign["running"]:
        if runner_name in alive:
            stop(runner_name, repository=repo, run=run_id, job=job_id, why="it runs a job of a refused run")

    # The label is held while a refused run has a queued job a pool runner could take: no runner is registered, and the idle containers,
    # which would take the job, are stopped.
    held_jobs = foreign["queued"]
    for repo, run_id, job_id in held_jobs:
        if ("hold", job_id) not in refused:
            refused.add(("hold", job_id))
            log("hold", label=DATABASE_LABEL, repository=repo, run=run_id, job=job_id,
                why=f"a refused run's queued job a runner of {DATABASE_LABEL} could take: no runner is registered while it is queued; "
                    "cancelling the run releases the label")
    if held_jobs:
        for name in [n for n in alive if not any(r["name"] == n and r.get("busy") for r in runners)]:
            stop(name, why=f"idle while a refused run's job of {DATABASE_LABEL} is queued")

    cap = cfg.max_database_runners
    busy = sum(1 for r in runners if r.get("busy") and r["name"] in alive)
    want = 0 if held_jobs else plan(len(queued), len(alive), busy, cap)
    # Watchdog: a job queued longer than --stale-minutes while no pool runner is online and idle (a container that has not connected, or
    # that took another job, is no such runner) gets one more runner, once for each job, and is logged `stale`.
    idle_online = any(r.get("status") == "online" and not r.get("busy") and r["name"] in alive for r in runners)
    for _, _, job_id, _ in queued:
        if job_id in ages and now - ages[job_id] > cfg.stale_minutes * 60 and not idle_online and not held_jobs:
            if ("stale", job_id) not in refused:
                refused.add(("stale", job_id))
                log("stale", label=DATABASE_LABEL, job=job_id, queued_s=now - ages[job_id], idle_runners=0)
                if want == 0 and len(alive) < cap:
                    want = 1
    database = None
    if want:
        try:
            database = database_credentials(cfg.database_credentials)
        except ScalerError as e:
            if str(e) not in said:
                said.add(str(e))
                log("refuse-start", label=DATABASE_LABEL, queued=len(queued), why=str(e))
            want = 0
        else:
            said.clear()
    meta_path = meta.current(gh, now, cfg.dry_run) if want and meta is not None else None     # read once a round, only for a start
    started = sum(1 for _ in range(want) if start_one(cfg, gh, docker, now, database, meta_path))
    return {"queued": len(queued), "running": len(alive), "busy": busy, "to_start": want, "started": started,
            "stopped": stopped, "held": len(held_jobs), "deleted": deleted}


def parse(argv, environ):
    ap = argparse.ArgumentParser(prog="python3 -m orchestration.runners", description=__doc__.splitlines()[0])
    ap.add_argument("--org", default=as_app.OWNER)
    ap.add_argument("--repositories", default=environ.get("PGDT_RUNNER_REPOSITORIES", as_app.full_name()),
                    help="owner/name, comma-separated: the only repositories whose jobs get a runner")
    ap.add_argument("--label", choices=(DATABASE_LABEL,), default=DATABASE_LABEL,
                    help="the label whose queued jobs get a runner, the only one (the unit names it)")
    ap.add_argument("--image", default=IMAGE)
    ap.add_argument("--rebuild-image", action="store_true",
                    help="rebuild --image from origin/main of the scaler's checkout when its requirements_lock.txt differs from the sha256 baked in the image")
    ap.add_argument("--interval", type=float, default=INTERVAL_S, help="seconds between polls")
    ap.add_argument("--max-database-runners", type=int, default=MAX_DATABASE_RUNNERS, help="the most running containers")
    ap.add_argument("--database-credentials", default=str(database_dir(environ)),
                    help=f"the folder mounted into the runners (default: {DATABASE_DIR_ENV}, else ~/{'/'.join(DATABASE_DIR_DEFAULT)})")
    ap.add_argument("--state", default=str(state_dir(environ)),
                    help=f"the scaler's state folder, which keeps its copy of GitHub's /meta (default: {STATE_ENV}, else ~/{'/'.join(STATE_DEFAULT)})")
    ap.add_argument("--stale-minutes", type=float, default=STALE_MINUTES,
                    help="minutes after which a queued job with no online idle runner is logged `stale` and gets one more runner")
    ap.add_argument("--max-age", type=int, default=MAX_AGE_S, help="seconds after which a runner container is stopped")
    ap.add_argument("--runner-group-id", type=int, default=RUNNER_GROUP_ID)
    ap.add_argument("--cpus", default=CPUS)
    ap.add_argument("--memory", default=MEMORY)
    ap.add_argument("--pids-limit", default=PIDS_LIMIT)
    ap.add_argument("--docker", default=shutil.which("docker") or "docker", help="the docker CLI")
    ap.add_argument("--app-id", default=environ.get("PGDT_RUNNER_APP_ID", APP_ID))
    ap.add_argument("--installation", default=environ.get("PGDT_RUNNER_APP_INSTALLATION", INSTALLATION))
    ap.add_argument("--once", action="store_true", help="one poll, then exit")
    ap.add_argument("--dry-run", action="store_true", help="start, stop and delete nothing; say what would be done")
    cfg = ap.parse_args(argv)
    cfg.repositories = [r.strip() for r in str(cfg.repositories).split(",") if r.strip()]
    return cfg


def main(argv=None, environ=None, run=subprocess.run, sleep=time.sleep, clock=time.time, call=None, sign=None, home=None):
    environ = os.environ if environ is None else environ
    cfg = parse(sys.argv[1:] if argv is None else argv, environ)
    foreign = [r for r in cfg.repositories if not r.startswith(f"{cfg.org}/") or r.count("/") != 1]
    if not cfg.repositories or foreign:
        print(f"refused: every repository must be {cfg.org}/<name>: {foreign or 'none given'}", file=sys.stderr)
        return 2
    try:
        key = key_file(environ, home)
    except ScalerError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    token = InstallationToken(cfg.app_id, cfg.installation, key, [r.split("/", 1)[1] for r in cfg.repositories],
                              sign=sign, call=call, clock=clock)
    gh, docker, refused, held, said = GitHub(token, call), Docker(cfg.docker, run, environ), set(), set(), set()
    meta = GitHubMeta(cfg.state)
    log("begin", label=cfg.label, repositories=",".join(cfg.repositories), max_database=cfg.max_database_runners, interval_s=cfg.interval, max_age_s=cfg.max_age, image=cfg.image, dry_run=cfg.dry_run,
        once=cfg.once)
    last, backoff, image_state = None, 0.0, {}
    while True:
        pause = cfg.interval
        ensure_image(cfg, docker, run, int(clock()), image_state)
        try:
            counts = poll(cfg, gh, docker, refused, clock, held, said, meta)
            if counts != last:
                log("poll", label=cfg.label, **counts)
                last = counts
            failed, backoff = False, 0.0
        except (ScalerError, as_app.AppError) as e:
            msg = e.code if isinstance(e, as_app.AppError) and isinstance(e.code, str) else str(e)
            failed, last = True, None
            if getattr(e, "transient", False):
                backoff = min(max(backoff * 2, cfg.interval * 2), max(BACKOFF_MAX_S, cfg.interval))
                pause = backoff
                log("transient", why=msg, retry_s=pause)
            else:
                log("error", why=msg)
        if cfg.once:
            return 1 if failed else 0
        sleep(pause)
