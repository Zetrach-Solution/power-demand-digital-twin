"""Availability checks for the outside dead-man switch (Healthchecks.io): do the members' site and its API answer, do the Docker engine and the
publication database answer.

    python orchestration/availability_ping.py

It runs four probes and sends each result to its own check: a success ping when the service answered, a `/fail` ping with a short reason when it did not.
Healthchecks alerts at once on a `/fail`, and after the check's period plus grace (300 + 600 s) when no ping comes at all, which is what happens when this
program stops running. It runs every 5 minutes as the action of the scheduled task `PGDT_LivenessPing` (RUNBOOK, "The outside dead-man switch").

  members-site   check pgdt-members-site.  GET <origin>/healthz answers 200 within 10 s. The origin is the setting PGDT_MEMBERS_ORIGIN (`https://<host>:<port>`, no
                 path); without it the probe counts as down. PGDT_MEMBERS_CONNECT, when set, is the address the connection is made to, the origin's host
                 kept for TLS and Host (curl --resolve): the production account's unit sets it to the site's bind address, PGDT_MEMBERS_SITE_ADDRESS.
                 The certificate is verified against the PEM file PGDT_MEMBERS_CA names when set, and not otherwise (as `promote.probe_members` does).
                 On the members' site `/healthz` is not routed to the API: the proxy answers it from the web application's fallback, so a 200 says the engine,
                 the gateway's proxy and its web files are up, not the API or the publication database.
  members-api    check pgdt-members-api.  GET <origin><API_PROBE_PATH> answers 200 within 10 s, with the same origin and certificate rule. The path is
                 `conf/deploy/promote.py` API_PROBE_PATH, the API's unauthenticated path that the deploy-time probe asks (`/api/v1/copy`): the gateway routes it
                 to the API without a token, and the API answers it from `pub.product_copy`, so a 200 says the proxy, the API and its read of the
                 publication database answered.
  docker-engine  check pgdt-docker-engine.  `docker info` exits 0 within 20 s.
  pub-database   check pgdt-pub-database.  `docker exec <container> pg_isready -U <admin> -d <database> -t 10` exits 0 within 20 s: the publication database
                 accepts connections. The container, the role and the database are `db/pub/apply_pub.py`'s (container(): DT_PUB_CONTAINER, default pgdt_pub;
                 ADMIN; DATABASE). pg_isready opens no session and needs no password, so the probe holds no credential; it reads nothing and writes nothing.

A timeout counts as down. The ping URLs are the files `healthchecks_<check>.url` in `$PGDT_STATE_DIR/secrets` (members-site, members-api, docker-engine,
pub-database), written from the output of `infra/terraform/healthchecks` and read through `liveness_ping.py`; they are never printed. A check whose URL file is
missing is reported `no url file` and nothing is sent for it. A reason holds a status code, an exit code, an exception's class or the word timeout: never a URL,
a header or a command's output.

It prints one line per check, `<check>: up|down (<reason>), ping <ok|failed|no url file>`; exit 0 only when all four are up and all four pings went out.

It is also the one probe module (the concern service_probes). Every HTTP service probe of the repository asks a URL for its status through `http_status`, and
a probe that needs several URLs to answer 200 calls `probe_urls`. Each caller keeps its own URLs, timeout, User-Agent and reasons:
  conf/deploy/promote.py         probe_members: RUNBOOK's availability probe of the members' site (8443) before `finish` records a grid success.
  conf/deploy/staging_deploy.py  probe: the same probe on staging (18443) after a deploy, retried while the proxy starts; on production, connected to
                                 the bind address the proxy publishes on (probe_urls' `connect`), whatever the host name resolves to on the host.
A caller that loads this file sends nothing: only `run_all` (and `main`) ping Healthchecks. It imports the standard library and `liveness_ping.py`; the API
path and the publication container are read from `promote.py` and `apply_pub.py`, each loaded when its probe runs (loading either one runs nothing).
"""
import http.client
import importlib.util
import os
import pathlib
import socket
import ssl
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import liveness_ping as lp  # noqa: E402

REPO = pathlib.Path(__file__).resolve().parents[1]
PROMOTE = REPO / "conf" / "deploy" / "promote.py"     # API_PROBE_PATH, the API path of the deploy-time probe
APPLY_PUB = REPO / "db" / "pub" / "apply_pub.py"       # container(), ADMIN and DATABASE of the publication database
MEMBERS_PATH = "/healthz"
HTTP_TIMEOUT = 10
DOCKER_TIMEOUT = 20
DOCKER_CMD = ("docker", "info")
PUB_READY_TIMEOUT = 10                                 # pg_isready's own wait, inside DOCKER_TIMEOUT
CHECKS = ("members-site", "members-api", "docker-engine", "pub-database")


def members_origin(env):
    o = (env.get("PGDT_MEMBERS_ORIGIN") or "").strip().rstrip("/")
    return o if o.startswith("https://") else ""


def unverified_context():
    """A TLS context that checks neither the certificate nor the host name: the LAN sites serve their own certificate (curl -k in the RUNBOOK)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    return ctx


def tls_context(env):
    """The members' CA when PGDT_MEMBERS_CA names one; no verification otherwise. Used by this probe only."""
    ca = (env.get("PGDT_MEMBERS_CA") or "").strip()
    if ca:
        return ssl.create_default_context(cafile=ca)
    return unverified_context()


def _cause(e):
    """The exception that says what went wrong: a URLError's reason when it is one, the error itself otherwise."""
    reason = getattr(e, "reason", None)
    return reason if isinstance(reason, BaseException) else e


def _load(name, path):
    """A repository file loaded as a module, for its constants and functions; loading runs nothing of its command line."""
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"{name} cannot be loaded")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def http_status(url, fetch, timeout, user_agent):
    """The status one GET of `url` is answered with; an HTTP error status is a status, not an exception. fetch(request, timeout) opens the request.
    Any other failure (a refused connection, the TLS handshake, the DNS, a timeout) is raised, and the caller names it in its own words."""
    req = urllib.request.Request(url, method="GET", headers={"User-Agent": user_agent})
    try:
        with fetch(req, timeout=timeout) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def connecting_opener(connect, ctx):
    """An opener whose HTTPS connection to a host named in `connect` ({host: address}) is made to that address, with no proxy, while the TLS server name
    and the Host header stay the URL's host: curl --resolve <host>:<port>:<address>."""
    class Connection(http.client.HTTPSConnection):
        def __init__(self, host, *args, **kwargs):
            super().__init__(host, *args, **kwargs)
            address = connect.get(self.host)
            if address:
                self._create_connection = lambda host_port, *rest: socket.create_connection((address, host_port[1]), *rest)

    class Handler(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(Connection, req, context=ctx)
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), Handler(context=ctx))


def probe_urls(urls, timeout, user_agent, fetch=None, connect=None):
    """(ok, detail): ok when every URL answers 200; detail is `answered <status> ...` in the order of the URLs. A URL that does not answer at all (an
    OSError) ends the probe with (False, `<url>: <exception class>`); any other error is raised. fetch is urlopen without certificate verification
    unless the caller gives its own. connect ({host: address}) makes the connection to such a host at that address (connecting_opener)."""
    if fetch is None:
        ctx = unverified_context()
        opener = connecting_opener(connect, ctx) if connect else None

        def fetch(req, timeout):
            if opener is not None:
                return opener.open(req, timeout=timeout)
            return urllib.request.urlopen(req, context=ctx, timeout=timeout)
    codes = []
    for u in urls:
        try:
            codes.append(http_status(u, fetch, timeout, user_agent))
        except OSError as e:
            return False, f"{u}: {e.__class__.__name__}"
    return all(c == 200 for c in codes), "answered " + " ".join(str(c) for c in codes)


def probe_path(path, env=None, fetch=None):
    """(up, reason) for GET <PGDT_MEMBERS_ORIGIN><path>: up when it answers 200 within HTTP_TIMEOUT s. fetch(request, timeout) is urlopen with the
    probe's TLS context, made to PGDT_MEMBERS_CONNECT when that names an address (connecting_opener), unless a test gives its own. Never raises."""
    env = os.environ if env is None else env
    origin = members_origin(env)
    if not origin:
        return False, "PGDT_MEMBERS_ORIGIN not set"
    if fetch is None:
        try:
            ctx = tls_context(env)
        except (OSError, ssl.SSLError):
            return False, "PGDT_MEMBERS_CA unreadable"
        address = (env.get("PGDT_MEMBERS_CONNECT") or "").strip()
        opener = connecting_opener({urllib.parse.urlsplit(origin).hostname: address}, ctx) if address else None
        fetch = ((lambda req, timeout: opener.open(req, timeout=timeout)) if opener  # by keyword: OpenerDirector.open's second parameter is the body
                 else lambda req, timeout: urllib.request.urlopen(req, context=ctx, timeout=timeout))
    try:
        status = http_status(origin + path, fetch, HTTP_TIMEOUT, "pgdt-availability")
    except Exception as e:  # noqa: BLE001  (a refused connection, the TLS handshake, the DNS: each one means the site did not answer)
        cause = _cause(e)
        return False, "timeout" if isinstance(cause, TimeoutError) else f"unreachable ({type(cause).__name__})"
    return (True, "HTTP 200") if status == 200 else (False, f"HTTP {status}")


def probe_members(env=None, fetch=None):
    """(up, reason) for the members' site's /healthz, answered by the gateway's proxy. Never raises."""
    return probe_path(MEMBERS_PATH, env, fetch)


def api_path():
    """The API's unauthenticated path of the deploy-time probe: conf/deploy/promote.py API_PROBE_PATH."""
    return _load("promote", PROMOTE).API_PROBE_PATH


def probe_api(env=None, fetch=None):
    """(up, reason) for the API's own answer through the members' site, at the deploy-time probe's API path. Never raises."""
    try:
        path = api_path()
    except Exception as e:  # noqa: BLE001
        return False, f"API path unreadable ({type(e).__name__})"
    return probe_path(path, env, fetch)


def _probe_command(cmd, what, run):
    """(up, reason): up when `cmd` exits 0 within DOCKER_TIMEOUT s; the reason names `what` and the exit code, never the command's output. Never raises."""
    kw = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "timeout": DOCKER_TIMEOUT}
    if os.name == "nt":
        kw["creationflags"] = subprocess.CREATE_NO_WINDOW     # the task runs pythonw; a console client must not open a window
    try:
        code = run(list(cmd), **kw).returncode
    except subprocess.TimeoutExpired:
        return False, f"timeout after {DOCKER_TIMEOUT} s"
    except FileNotFoundError:
        return False, "docker client not found"
    except Exception as e:  # noqa: BLE001
        return False, f"not started ({type(e).__name__})"
    return (True, "exit 0") if code == 0 else (False, f"{what} exit {code}")


def probe_docker(run=subprocess.run):
    """(up, reason). run is subprocess.run unless a test gives its own. Never raises."""
    return _probe_command(DOCKER_CMD, "docker info", run)


def pub_command():
    """pg_isready inside the publication database's container, with the container, role and database db/pub/apply_pub.py names. SystemExit when
    apply_pub refuses the container setting (a name that is not pgdt_pub*)."""
    pub = _load("apply_pub", APPLY_PUB)
    return ("docker", "exec", pub.container(), "pg_isready", "-U", pub.ADMIN, "-d", pub.DATABASE, "-t", str(PUB_READY_TIMEOUT))


def probe_pub(run=subprocess.run):
    """(up, reason). pg_isready exits 1 while the server refuses connections (starting up), 2 when it does not answer and 3 when no attempt was made;
    docker exec exits 1 too when the container is not running. Never raises."""
    try:
        cmd = pub_command()
    except SystemExit:
        return False, "DT_PUB_CONTAINER refused by apply_pub"
    except Exception as e:  # noqa: BLE001
        return False, f"pub container unreadable ({type(e).__name__})"
    return _probe_command(cmd, "pg_isready", run)


def run_all(state=None, env=None, fetch=None, run=subprocess.run, opener=urllib.request.urlopen):
    """{check: (up, reason, ping result)}, in the order of CHECKS. A service that is down gets a /fail ping that carries the reason."""
    probes = {"members-site": lambda: probe_members(env, fetch), "members-api": lambda: probe_api(env, fetch),
              "docker-engine": lambda: probe_docker(run), "pub-database": lambda: probe_pub(run)}
    out = {}
    for name in CHECKS:
        up, reason = probes[name]()
        sent = lp.ping(name, state, opener=opener, signal="" if up else "fail", body="" if up else reason)
        out[name] = (up, reason, sent)
    return out


def main(**fakes):
    results = run_all(**fakes)
    for name, (up, reason, sent) in results.items():
        print(f"{name}: {'up' if up else 'down'} ({reason}), ping {sent}")
    return 0 if all(up and sent == "ok" for up, _, sent in results.values()) else 1


if __name__ == "__main__":
    sys.exit(main())
