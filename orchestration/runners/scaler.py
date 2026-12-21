"""The runner pool's scaler (RUNBOOK.md, "Runner pool on ESI"): one ephemeral GitHub Actions runner container for each queued job labelled
esi-db or esi-tfstate, on the ESI server's rootless Docker. Every other job runs on GitHub-hosted runners.

    python3 -m orchestration.runners                 # the user unit pgdt-runner-scaler.service: poll every 15 s, for ever
    python3 -m orchestration.runners --once          # one poll, then exit (0, or 1 when the poll failed)
    python3 -m orchestration.runners --dry-run       # reads GitHub and Docker; starts, stops and deletes nothing, and says what it would

GitHub's own form, an ephemeral runner with a just-in-time (JIT) configuration, Actions Runner Controller's loop without Kubernetes (RUNBOOK).

The label esi-db (--label takes it and only it) serves the gates workflow's database job and the database agent job's `work` job alone:
a runner is started only for a queued job of .github/workflows/gates.yml whose name is that job's (DATABASE_WORKFLOW, DATABASE_JOB), or
of .github/workflows/claude_db.yml whose name begins AGENT_WORK_JOB_PREFIX, of a run whose head repository is the run's own. Its
containers join the development database's network and mount the read-only role's files (Docker.run_argv, database_credentials; RUNBOOK,
"The database job's runners"). The label esi-tfstate (TFSTATE_LABEL) serves terraform.yml's TERRAFORM_JOBS alone: its containers mount
the folder of the relay's socket to pgdt-db read-only (relay_dir) and nothing of the development database (RUNBOOK, "The pool's path to
pgdt-db"). The cap counts both labels' containers.
Each poll (poll; RUNBOOK, "What a poll does"): stops a pool container older than --max-age; deletes a runner of this pool (pool_label) that
is offline with no running container; reads the queued jobs of the configured repositories a pool runner can take (queued_jobs), refusing
a fork's run or another repository's; and, unless a refused run holds the label (fork safety), starts min(queued - idle,
--max-database-runners - running) runners. A job queued past --stale-minutes with no idle online runner is logged `stale` and gets one more
runner. --rebuild-image (the unit sets it) rebuilds the image when one of its build inputs changes on main (ensure_image). Every runner
mounts the scaler's copy of GitHub's `/meta` (GitHubMeta; RUNBOOK, "GitHub's addresses come from the scaler").

Fork safety (RUNBOOK, "Fork safety"): while a refused run's queued job could be taken by a pool runner, no runner is registered, the idle
containers are stopped and the label is held; failing closed costs the database jobs that wait, never a fork's job on a runner.

Secrets. The GitHub App pgdt-runners's private key is named by path only (PGDT_RUNNER_APP_KEY, default ~/.config/pgdt/runner-app.pem,
refused when anyone but its owner may read it): governance/as_app.py's signer hands the path to openssl, so the key never enters this
process. The JWT, the installation token and each JIT configuration are never printed or logged; a JIT configuration reaches `docker run`
in its environment, never as an argument (Docker.run_argv). The installation token is scoped to the configured repositories and to the two
permissions the scaler uses, and minted again TOKEN_MARGIN_S before it expires. The HTTP and JWT path is governance/as_app.py's, so the
scaler needs only the standard library and the host's own Python 3.10 or later. Each action is one line on standard output (the journal).

A failed poll is one line and the next poll tries again. One that failed for a passing reason (as_app's AppError.transient: the network
failed or an answer was cut short, or GitHub answered a 5xx or 429) is logged `transient`, and the next poll waits twice as long as the
last, from twice the interval up to BACKOFF_MAX_S; a good poll goes back to the interval. Any other failure (a 4xx but 429) is logged
`error` and tried again after the interval, but a token mint GitHub refused --max-token-failures times in a row (MAX_TOKEN_FAILURES; a good
mint resets the count, a transient failure does not count) is one `fatal` line and exit 1, for systemd to restart and count.

Start check (also under --once and --dry-run). Before the first poll, each configured repository is read (`GET /repos/{owner}/{name}`,
which follows a renamed repository's 301) with a token of no `repositories` and CHECK_PERMISSIONS: one `repository` line when its
`full_name` is the configured name, else a `refused:` line on standard error and exit 2, which the unit does not restart; a transient
failure is retried with the poll's backoff.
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
import stat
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
CHECK_PERMISSIONS = {"metadata": "read"}                              # the start check's token: the permission every App has
TOKEN_MARGIN_S = 300                                                  # a token is minted again this long before it expires
MAX_TOKEN_FAILURES = 20                                               # refused mints in a row that end the process: 5 minutes at 15 s

DATABASE_LABEL = "esi-db"                                             # the database jobs: the pool's runners alone reach the database
TFSTATE_LABEL = "esi-tfstate"                                         # terraform.yml's jobs: these runners alone reach the Terraform state
POOLS = (DATABASE_LABEL, TFSTATE_LABEL)                               # each runner carries BASE_LABELS and one of these
BASE_LABELS = ("self-hosted", "linux", "x64")
RUNNER_LABELS = (*BASE_LABELS, DATABASE_LABEL)                        # every label a database runner carries
PREFIX = f"pgdt-{DATABASE_LABEL}-"                                    # the name every database runner and container begins with
RUNNER_GROUP_ID = 3                                                   # esi: this repository only; public repositories only by the project lead's word (RUNBOOK)
INTERVAL_S = 15
BACKOFF_MAX_S = 240                                                   # the longest wait after transient failures (15 s doubled four times)
MAX_DATABASE_RUNNERS = 2                                              # one database: as many as the Windows host had contracts runners
MAX_AGE_S = 6 * 3600
STALE_MINUTES = 10                                                    # a job queued this long with no idle runner of its label: the watchdog
IMAGE = "pgdt-runner"                                                 # docker buildx build --target runner -t pgdt-runner (RUNBOOK)
DOCKERFILE = ".devcontainer/Dockerfile"
DOCKERIGNORE = ".devcontainer/Dockerfile.dockerignore"               # its `!` lines are the build context's files (build_inputs)
INPUTS_ARG = "PGDT_RUNNER_INPUTS"                                     # the Dockerfile's build argument, carried as the label INPUTS_LABEL
INPUTS_LABEL = "pgdt.runner.inputs"
MAIN_REF = "origin/main"
IMAGE_CHECK_S = 300                                                   # --rebuild-image looks at main's build inputs this often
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
# The Terraform jobs' runners (label esi-tfstate): the folder of pgdt-db-relay.socket (conf/deploy/host_tasks.yaml), in the account's runtime
# folder, mounted read-only where `host=/run/pgdt-db` of PG_CONN_STR finds libpq's socket file.
RELAY_ENV = "PGDT_RUNNER_DB_RELAY"
RELAY_DIR = "pgdt-db-relay"                                           # under $XDG_RUNTIME_DIR, systemd's %t
RELAY_SOCKET = ".s.PGSQL.5432"
RELAY_MOUNT = "/run/pgdt-db"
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
# terraform.yml's apply and drift plan of infra/terraform/github (decision 0088): the state is on pgdt-db, so they run here; no pull request
# starts either (a test holds the workflow and the names).
TERRAFORM_WORKFLOW = ".github/workflows/terraform.yml"
TERRAFORM_JOBS = ("terraform apply (infra/terraform/github)", "terraform drift plan (infra/terraform/github)")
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


def relay_dir(path):
    """`path` when it may be mounted into a Terraform runner, else ScalerError: a folder (not a link) whose RELAY_SOCKET is a socket, which
    pgdt-db-relay.socket listens on. Nothing in it is read."""
    path = pathlib.Path(path)
    if "," in str(path):
        raise ScalerError(f"{path} has a comma, which a --mount option cannot carry")
    sock = path / RELAY_SOCKET
    if path.is_symlink() or not path.is_dir() or not stat.S_ISSOCK(sock.lstat().st_mode if sock.exists() else 0):
        raise ScalerError(f"{sock} is no socket: `systemctl --user enable --now pgdt-db-relay.socket` (install_user_env.sh does it)")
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


def next_backoff(backoff, interval):
    """The wait after one more transient failure: twice the last, from twice the interval up to BACKOFF_MAX_S."""
    return min(max(backoff * 2, interval * 2), max(BACKOFF_MAX_S, interval))


def check_repositories(cfg, gh, sleep=time.sleep):
    """ScalerError unless every configured repository answers to its own name on GitHub (the module's docstring). `gh`'s token has no
    `repositories` key and only CHECK_PERMISSIONS, as the scoped token's mint is what a stale name fails. A transient failure is retried."""
    backoff = 0.0
    while True:
        try:
            names = [(gh.request("GET", f"/repos/{r}") or {}).get("full_name") for r in cfg.repositories]
        except as_app.AppError as e:
            if not e.transient:
                raise ScalerError(f"{','.join(cfg.repositories)} could not be checked on GitHub: {e.code}") from None
            backoff = next_backoff(backoff, cfg.interval)
            log("transient", why=e.code, retry_s=backoff)
            sleep(backoff)
            continue
        for r, name in zip(cfg.repositories, names, strict=True):
            if name != r:
                raise ScalerError(f"{r} resolves to {name} on GitHub (renamed?); set PGDT_RUNNER_REPOSITORIES or bring this checkout to main")
            log("repository", full_name=name)
        return


class InstallationToken:
    """The App installation's token, minted on first use and again TOKEN_MARGIN_S before it expires. Its value is never shown."""

    def __init__(self, app_id, installation, key, repositories, sign=None, call=None, clock=time.time, margin=TOKEN_MARGIN_S,
                 permissions=PERMISSIONS):                     # `repositories` None: every one the installation sees (the start check)
        self._app_id, self._installation, self._key = str(app_id), str(installation), key
        self._body = {"permissions": permissions, **({} if repositories is None else {"repositories": list(repositories)})}
        self._sign, self._call, self._clock, self._margin = sign, call, clock, margin
        self._token, self._expires = None, 0.0
        self.minted = self.failures = 0                # failures: consecutive mints GitHub refused (not transient), for main's limit

    def __repr__(self):
        return f"<installation token of App {self._app_id} (not shown)>"

    def value(self):
        now = self._clock()
        if self._token is None or self._expires - now < self._margin:
            self._mint(now)
        return self._token

    def _mint(self, now):
        try:
            jwt = (self._sign or as_app.sign)(as_app.jwt_signing_input(self._app_id, now), str(self._key))
            tok = (self._call or as_app._call)("POST", f"{as_app.API}/app/installations/{self._installation}/access_tokens", f"Bearer {jwt}",
                                               self._body)
        except as_app.AppError as e:
            self.failures += 0 if e.transient else 1
            raise
        self._token, self._expires = tok["token"], expires_at(tok["expires_at"])
        self.minted, self.failures = self.minted + 1, 0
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

    def running(self, label=DATABASE_LABEL):
        """{container name: start time in Unix seconds (0 when the label is missing)} of the running containers of the pool `label`."""
        p = self._run(["ps", "--filter", f"label={POOL_LABEL_KEY}={label}", "--format", "{{.Names}} {{.Label \"" + STARTED_KEY + "\"}}"])
        if p.returncode:
            raise ScalerError(f"docker ps failed (exit {p.returncode}): {(p.stderr or '').strip()[:200]}")
        out = {}
        for line in (p.stdout or "").splitlines():
            name, _, started = line.strip().partition(" ")
            if name:
                out[name] = int(started) if started.strip().isdigit() else 0
        return out

    @staticmethod
    def run_argv(name, image, started, pool, cpus=CPUS, memory=MEMORY, pids_limit=PIDS_LIMIT, meta=None):
        """`docker run`'s arguments for one runner. The JIT configuration is named here, never given: its value is in the environment.
        The CPU quota goes in as CPUS_ENV too: a job sizes its workers by it, since nproc counts the host's cores and the job's user
        cannot read the container's cgroup cpu.max. `pool`, (its label, the folder poll checked): for DATABASE_LABEL the folder
        database_credentials() passed, so the network pgdt-dev, the folder mounted read-only at DATABASE_MOUNT, and DSN_FILE_ENV naming
        the DSN file there (a path: the DSN holds no password, and no command line or environment names the password file's content); for
        TFSTATE_LABEL the folder relay_dir() passed, mounted read-only at RELAY_MOUNT, and no database network or file. `meta`, the
        scaler's copy of GitHub's /meta (GitHubMeta.current), is mounted read-only at META_MOUNT when there is one."""
        label, folder = pool if isinstance(pool, tuple) else (None, None)
        if label not in POOLS or folder is None:
            raise ScalerError("a pool runner starts only with its pool's folder, as database_credentials() or relay_dir() passed it")
        extra = []
        if meta is not None:
            extra = ["--mount", f"type=bind,source={meta},target={META_MOUNT},readonly"]
        if label == DATABASE_LABEL:
            extra += ["--network", DATABASE_NETWORK,
                      "--mount", f"type=bind,source={folder},target={DATABASE_MOUNT},readonly",
                      "--env", f"{DSN_FILE_ENV}={DATABASE_MOUNT}/{DATABASE_FILES[0]}"]
        else:
            extra += ["--mount", f"type=bind,source={folder},target={RELAY_MOUNT},readonly"]
        return ["run", "--detach", "--rm", "--name", name,
                "--label", f"{POOL_LABEL_KEY}={label}", "--label", f"{STARTED_KEY}={int(started)}",
                f"--cpus={cpus}", f"--memory={memory}", f"--pids-limit={pids_limit}",
                *CONTAINER_CAPS, *extra, "--env", JIT_ENV, "--env", f"{CPUS_ENV}={cpus}", image]

    def start(self, name, jit, image, started, pool, cpus=CPUS, memory=MEMORY, pids_limit=PIDS_LIMIT, meta=None):
        env = dict(self._environ)
        env[JIT_ENV] = jit
        p = self._run(self.run_argv(name, image, started, pool, cpus, memory, pids_limit, meta), env=env)
        if p.returncode:
            raise ScalerError(f"docker run {name} failed (exit {p.returncode}): {(p.stderr or '').strip()[:200]}")

    def built_inputs(self, image):
        """The input digest `image` carries (its label INPUTS_LABEL), or None when there is no such image or label."""
        p = self._run(["image", "inspect", "--format", "{{index .Config.Labels \"" + INPUTS_LABEL + "\"}}", image])
        value = (p.stdout or "").strip()
        return value if p.returncode == 0 and len(value) == 64 and all(c in "0123456789abcdef" for c in value) else None

    def build(self, image, context, keep_previous, inputs):
        """Builds the runner stage of DOCKERFILE from the tar `context` (stdin), as RUNBOOK's "Build the image" does, with the input digest
        as INPUTS_ARG; BuildKit's layer cache runs again only the layers whose inputs changed. The old image is kept as <image>:prev first."""
        if keep_previous:
            p = self._run(["tag", f"{image}:latest", f"{image}:prev"])
            if p.returncode:
                raise ScalerError(f"docker tag {image}:prev failed (exit {p.returncode}): {(p.stderr or '').strip()[:200]}")
        with open(context, "rb") as fh:
            p = self._run_fn([self.exe, "buildx", "build", "--load", "--target", "runner", "-t", image, "-f", DOCKERFILE,
                              "--build-arg", f"{INPUTS_ARG}={inputs}", "-"],
                             stdin=fh, capture_output=True, text=True, env=self._environ, timeout=IMAGE_BUILD_TIMEOUT_S)
        if p.returncode:
            raise ScalerError(f"docker build {image} failed (exit {p.returncode}): {(p.stderr or '').strip()[-200:]}")

    def stop(self, name):
        p = self._run(["stop", "--time", "30", name])
        if p.returncode:
            raise ScalerError(f"docker stop {name} failed (exit {p.returncode}): {(p.stderr or '').strip()[:200]}")


def build_inputs(dockerignore):
    """The files the build context lets in: the `!` lines of DOCKERIGNORE's text."""
    return [ln[1:].strip() for ln in dockerignore.splitlines() if ln.startswith("!")]


def ensure_image(cfg, docker, run, now, state):
    """Rebuilds the runner image when the digest of its build inputs on main differs from the one it carries (--rebuild-image): a sha256 of
    `git ls-tree` of main over DOCKERFILE, DOCKERIGNORE and every file the latter lets in, so each one's blob id and mode. Checked at most
    every IMAGE_CHECK_S (`state` keeps the time); `git archive` makes the build context from main's tree. A failure is one `image-failed`
    line, never raised: the pool goes on with the image it has."""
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
        paths = [DOCKERFILE, DOCKERIGNORE, *build_inputs(g("show", f"{MAIN_REF}:{DOCKERIGNORE}").stdout.decode())]
        tree = g("ls-tree", MAIN_REF, "--", *paths).stdout
        if len(tree.splitlines()) != len(set(paths)):
            raise ScalerError(f"main lacks a build input of {DOCKERIGNORE}")
        wanted = hashlib.sha256(tree).hexdigest()
        baked = docker.built_inputs(cfg.image)
        if baked == wanted:
            return
        if cfg.dry_run:
            log("would-build", image=cfg.image, baked=baked or "none", main=wanted)
            return
        log("image-build", image=cfg.image, baked=baked or "none", main=wanted)
        with tempfile.TemporaryDirectory() as tmp:
            context = os.path.join(tmp, "context.tar")
            g("archive", "--format=tar", "-o", context, MAIN_REF)
            docker.build(cfg.image, context, keep_previous=baked is not None, inputs=wanted)
        log("image-built", image=cfg.image, inputs=wanted)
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


def prefix(label):
    """The name every runner and container of the pool `label` begins with."""
    return f"pgdt-{label}-"


def takes(job_labels):
    """The label of the pool whose runners can take a job with these labels (its label among them, and none its runners lack), or None."""
    wanted = {str(x).lower() for x in job_labels}
    return next((p for p in POOLS if p in wanted and wanted <= {*BASE_LABELS, p}), None)


def pool_label(runner):
    """The pool's label for a registered runner of a pool of the scaler, else None: it carries that label and its name begins with the
    pool's prefix, as every runner the scaler registers does. A runner of another pool of the organisation is never the scaler's."""
    names = {str(x.get("name", "")).lower() for x in runner.get("labels") or [] if isinstance(x, dict)}
    return next((p for p in POOLS if p in names and str(runner.get("name", "")).startswith(prefix(p))), None)


def database_job(run, job):
    """True for the jobs an esi-db runner is started for: DATABASE_JOB of a run of DATABASE_WORKFLOW, and the `work` job of a run of
    AGENT_WORKFLOW."""
    path, name = str(run.get("path") or "").split("@", 1)[0], str(job.get("name") or "")
    return (path == DATABASE_WORKFLOW and name == DATABASE_JOB) or (path == AGENT_WORKFLOW and name.startswith(AGENT_WORK_JOB_PREFIX))


def terraform_job(run, job):
    """True for the jobs an esi-tfstate runner is started for: TERRAFORM_JOBS of a run of TERRAFORM_WORKFLOW."""
    return str(run.get("path") or "").split("@", 1)[0] == TERRAFORM_WORKFLOW and str(job.get("name") or "") in TERRAFORM_JOBS


POOL_JOBS = {DATABASE_LABEL: database_job, TFSTATE_LABEL: terraform_job}


def created_s(job):
    """A job's `created_at` (when it was queued) as Unix seconds, or None when it has none or GitHub's form changed."""
    try:
        return expires_at(str(job.get("created_at")))
    except ValueError:
        return None


def queued_jobs(gh, repositories, refused, foreign=None, ages=None):
    """[(repository, run id, job id, job name, pool label)]: every queued job a pool runner can take, from one read of the runs and their
    jobs. A refused run, and a job of a pool's label that is not one of that pool's jobs (POOL_JOBS), is logged once (`refused` holds what
    was logged).

    `foreign`, when given, is filled with what a refused run of a configured repository holds: under "queued" [(repository, run id, job
    id)] for each of its queued jobs a pool runner could take (whatever its name: a runner takes any queued job its labels match), and
    under "running" [(repository, run id, job id, runner name)] for each of its jobs in progress. Its jobs are read as data and never
    counted for a runner.

    The runs are those GitHub lists as queued or in progress, and also the newest page of all runs not completed: the status filter can
    leave out a run with a queued job (2026-12-06). `ages`, when given, is filled with {job id: Unix seconds it was queued}."""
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
                label = takes(job.get("labels") or [])
                if job.get("status") != "queued" or not label:
                    continue
                if not POOL_JOBS[label](run, job):
                    if ("job", job["id"]) not in refused:
                        refused.add(("job", job["id"]))
                        only = (f"{DATABASE_WORKFLOW}'s job {json.dumps(DATABASE_JOB)} and {AGENT_WORKFLOW}'s `work` job"
                                if label == DATABASE_LABEL else f"{TERRAFORM_WORKFLOW}'s two jobs")
                        log("refuse", repository=repo, run=run_id, job=job["id"], label=label, why=f"only {only} get a runner of {label}")
                    continue
                out.append((repo, run_id, job["id"], job.get("name", ""), label))
                if ages is not None and created_s(job) is not None:
                    ages[job["id"]] = created_s(job)
    return out


def plan(queued, running, busy, max_runners):
    """How many runners to start: the queued jobs the idle containers do not cover, within what the maximum leaves."""
    idle = max(running - busy, 0)
    return max(min(queued - idle, max_runners - running), 0)


def start_one(cfg, gh, docker, now, pool, meta=None):
    name = f"{prefix(pool[0])}{time.strftime('%Y%m%d%H%M%S', time.gmtime(now))}-{secrets.token_hex(3)}"
    labels = [*BASE_LABELS, pool[0]]
    if cfg.dry_run:
        log("would-start", name=name, labels=",".join(labels), group=cfg.runner_group_id, image=cfg.image,
            mount=DATABASE_MOUNT if pool[0] == DATABASE_LABEL else RELAY_MOUNT)
        return False
    got = gh.request("POST", f"/orgs/{cfg.org}/actions/runners/generate-jitconfig",
                     {"name": name, "runner_group_id": cfg.runner_group_id, "labels": labels, "work_folder": "_work"})
    runner_id = got["runner"]["id"]
    try:
        docker.start(name, got["encoded_jit_config"], cfg.image, now, pool, cfg.cpus, cfg.memory, cfg.pids_limit, meta)
    except ScalerError as e:
        log("start-failed", name=name, runner=runner_id, why=str(e))
        gh.request("DELETE", f"/orgs/{cfg.org}/actions/runners/{runner_id}")
        log("delete", runner=name, id=runner_id, why="its container did not start")
        return False
    log("start", name=name, runner=runner_id, labels=",".join(labels), image=cfg.image)
    return True


def poll(cfg, gh, docker, refused, clock=time.time, held=None, said=None, meta=None):
    """One round: reap, count, start, for each pool of POOLS within one cap. Returns the round's counts. `held` keeps the ids of runners
    whose delete GitHub refused, and `said` the refusals of a pool's folder already logged, across rounds. `meta`, a GitHubMeta, gives the copy of GitHub's /meta
    that every runner started in the round mounts (none when not given)."""
    held = set() if held is None else held
    said = set() if said is None else said
    now = int(clock())
    stopped = 0
    alive = {n: s for label in POOLS for n, s in docker.running(label).items()}
    for name, started in sorted(alive.items()):
        if started and now - started > cfg.max_age:
            if cfg.dry_run:
                log("would-stop", name=name, age_s=now - started)
            else:
                docker.stop(name)
                log("stop", name=name, age_s=now - started, why=f"older than {cfg.max_age} s")
            stopped += 1
    alive = {n: s for n, s in alive.items() if not (s and now - s > cfg.max_age)}

    runners = [r for r in gh.pages(f"/orgs/{cfg.org}/actions/runners", "runners") if pool_label(r)]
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
    wants, folders = {}, {}
    for label in POOLS:
        mine = {n for n in alive if n.startswith(prefix(label))}
        jobs = [q for q in queued if q[4] == label]
        room = cap - (len(alive) - len(mine)) - sum(wants.values())
        want = 0 if held_jobs else plan(len(jobs), len(mine), sum(1 for r in runners if r.get("busy") and r["name"] in mine), room)
        # Watchdog: a job queued longer than --stale-minutes while no runner of its pool is online and idle (a container that has not
        # connected, or that took another job, is no such runner) gets one more runner, once for each job, and is logged `stale`.
        idle_online = any(r.get("status") == "online" and not r.get("busy") and r["name"] in mine for r in runners)
        for _, _, job_id, _, _ in jobs:
            if job_id in ages and now - ages[job_id] > cfg.stale_minutes * 60 and not idle_online and not held_jobs:
                if ("stale", job_id) not in refused:
                    refused.add(("stale", job_id))
                    log("stale", label=label, job=job_id, queued_s=now - ages[job_id], idle_runners=0)
                    if want == 0 and len(mine) < room:
                        want = 1
        if want:
            try:
                folders[label] = (database_credentials(cfg.database_credentials) if label == DATABASE_LABEL else relay_dir(cfg.db_relay))
            except ScalerError as e:
                if (label, str(e)) not in said:
                    said.add((label, str(e)))
                    log("refuse-start", label=label, queued=len(jobs), why=str(e))
                want = 0
            else:
                said.difference_update({s for s in said if s[0] == label})
        wants[label] = want
    meta_path = meta.current(gh, now, cfg.dry_run) if any(wants.values()) and meta is not None else None   # read once a round, only for a start
    started = sum(1 for label in POOLS for _ in range(wants[label]) if start_one(cfg, gh, docker, now, (label, folders[label]), meta_path))
    return {"queued": len(queued), "running": len(alive), "busy": busy, "to_start": sum(wants.values()), "started": started,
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
                    help="rebuild --image from origin/main of the scaler's checkout when its build inputs differ from those the image carries")
    ap.add_argument("--interval", type=float, default=INTERVAL_S, help="seconds between polls")
    ap.add_argument("--max-database-runners", type=int, default=MAX_DATABASE_RUNNERS, help="the most running containers")
    ap.add_argument("--database-credentials", default=str(database_dir(environ)),
                    help=f"the folder mounted into the runners (default: {DATABASE_DIR_ENV}, else ~/{'/'.join(DATABASE_DIR_DEFAULT)})")
    ap.add_argument("--db-relay", default=environ.get(RELAY_ENV) or os.path.join(environ.get("XDG_RUNTIME_DIR") or "/run/user", RELAY_DIR),
                    help=f"the relay's socket folder mounted into the {TFSTATE_LABEL} runners (default: {RELAY_ENV}, else $XDG_RUNTIME_DIR/{RELAY_DIR})")
    ap.add_argument("--state", default=str(state_dir(environ)),
                    help=f"the scaler's state folder, which keeps its copy of GitHub's /meta (default: {STATE_ENV}, else ~/{'/'.join(STATE_DEFAULT)})")
    ap.add_argument("--stale-minutes", type=float, default=STALE_MINUTES,
                    help="minutes after which a queued job with no online idle runner is logged `stale` and gets one more runner")
    ap.add_argument("--max-age", type=int, default=MAX_AGE_S, help="seconds after which a runner container is stopped")
    ap.add_argument("--max-token-failures", type=int, default=MAX_TOKEN_FAILURES, help="refused token mints in a row that end the scaler (exit 1)")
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
    if cfg.max_token_failures < 1:
        ap.error("--max-token-failures must be at least 1")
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
        check_repositories(cfg, GitHub(InstallationToken(cfg.app_id, cfg.installation, key, None, sign, call, clock,
                                                         permissions=CHECK_PERMISSIONS), call), sleep)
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
                backoff = pause = next_backoff(backoff, cfg.interval)
                log("transient", why=msg, retry_s=pause)
            elif token.failures >= cfg.max_token_failures:
                log("fatal", why=msg, failures=token.failures, repositories=",".join(cfg.repositories))
                return 1
            else:
                log("error", why=msg)
        if cfg.once:
            return 1 if failed else 0
        sleep(pause)
