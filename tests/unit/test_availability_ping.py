"""orchestration/availability_ping.py: the members' site, its API, the Docker engine and the publication database, probed every 5 minutes. Up sends a success
ping, down a /fail with the reason, a timeout is down, and a check without its URL file sends nothing. HTTP and the docker client are fakes; nothing here
reaches a network or a process."""
import contextlib
import pathlib
import ssl
import subprocess
import sys
import types
import urllib.error

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "orchestration"))
import availability_ping as ap  # noqa: E402
import healthchecks_tf  # noqa: E402

ORIGIN = "https://members.example:8443"
ENV = {"PGDT_MEMBERS_ORIGIN": ORIGIN}
URLS = {"members-site": "https://hc-ping.com/secret-uuid-members", "members-api": "https://hc-ping.com/secret-uuid-api",
        "docker-engine": "https://hc-ping.com/secret-uuid-docker", "pub-database": "https://hc-ping.com/secret-uuid-pub"}
PUB_CMD = ["docker", "exec", "pgdt_pub", "pg_isready", "-U", "postgres", "-d", "pgdt_pub", "-t", "10"]


@pytest.fixture(autouse=True)
def pub_defaults(monkeypatch):
    """The publication container and role as apply_pub.py defaults them, whatever the shell running the tests has set."""
    monkeypatch.delenv("DT_PUB_CONTAINER", raising=False)
    monkeypatch.delenv("DT_PUB_ADMIN_USER", raising=False)


def state_with(tmp_path, names=tuple(URLS)):
    d = tmp_path / "secrets"
    d.mkdir(exist_ok=True)
    for n in names:
        (d / f"healthchecks_{n}.url").write_text(URLS[n] + "\n", encoding="utf-8")
    return tmp_path


def fetch_with(status=200, boom=None):
    """The members' site: answers with a status, or raises."""
    seen = []

    @contextlib.contextmanager
    def fetch(req, timeout):
        seen.append((req.full_url, timeout))
        if boom is not None:
            raise boom
        if status != 200:
            raise urllib.error.HTTPError(req.full_url, status, "x", {}, None)
        yield types.SimpleNamespace(status=status)
    fetch.seen = seen
    return fetch


def run_with(code=0, boom=None):
    """The docker client: exits with a code, or raises."""
    seen = []

    def run(cmd, **kw):
        seen.append((cmd, kw))
        if boom is not None:
            raise boom
        return types.SimpleNamespace(returncode=code)
    run.seen = seen
    return run


def pinger():
    """Healthchecks: records each ping as (url, method, body)."""
    seen = []

    @contextlib.contextmanager
    def opener(req, timeout):
        seen.append((req.full_url, req.get_method(), (req.data or b"").decode("utf-8")))
        yield types.SimpleNamespace(status=200)
    opener.seen = seen
    return opener


def test_up_sends_a_success_ping_to_each_check_and_exits_0(tmp_path, capsys):
    hc, fetch, run = pinger(), fetch_with(), run_with()
    assert ap.main(state=state_with(tmp_path), env=ENV, fetch=fetch, run=run, opener=hc) == 0
    assert hc.seen == [(URLS[k], "GET", "") for k in ("members-site", "members-api", "docker-engine", "pub-database")]
    assert fetch.seen == [(ORIGIN + "/healthz", 10), (ORIGIN + "/api/v1/copy", 10)]
    assert [cmd for cmd, _ in run.seen] == [["docker", "info"], PUB_CMD] and all(kw["timeout"] == 20 for _, kw in run.seen)
    out = capsys.readouterr().out
    assert out.splitlines() == ["members-site: up (HTTP 200), ping ok", "members-api: up (HTTP 200), ping ok", "docker-engine: up (exit 0), ping ok",
                                "pub-database: up (exit 0), ping ok"]


def test_down_sends_a_fail_ping_with_the_reason_and_exits_1(tmp_path, capsys):
    hc = pinger()
    assert ap.main(state=state_with(tmp_path), env=ENV, fetch=fetch_with(status=502), run=run_with(code=1), opener=hc) == 1
    assert hc.seen == [(URLS["members-site"] + "/fail", "POST", "HTTP 502"), (URLS["members-api"] + "/fail", "POST", "HTTP 502"),
                       (URLS["docker-engine"] + "/fail", "POST", "docker info exit 1"), (URLS["pub-database"] + "/fail", "POST", "pg_isready exit 1")]
    out = capsys.readouterr().out
    assert "members-api: down (HTTP 502), ping ok" in out and "pub-database: down (pg_isready exit 1), ping ok" in out


def test_one_down_is_enough_for_exit_1(tmp_path):
    hc = pinger()
    assert ap.main(state=state_with(tmp_path), env=ENV, fetch=fetch_with(), run=run_with(code=1), opener=hc) == 1
    assert [u for u, _, _ in hc.seen] == [URLS["members-site"], URLS["members-api"], URLS["docker-engine"] + "/fail", URLS["pub-database"] + "/fail"]


def test_the_api_check_asks_the_path_of_the_deploy_time_probe():
    pr = ap._load("promote_for_test", ap.PROMOTE)
    assert ap.api_path() == pr.API_PROBE_PATH == "/api/v1/copy"
    assert pr.API_PROBE_PATH in pr.PROBE_PATHS and pr.members_probe({pr.MEMBERS_SITE_SETTING: "192.0.2.53"}) == tuple("https://192.0.2.53:8443" + p for p in pr.PROBE_PATHS)
    fetch = fetch_with(status=401)
    assert ap.probe_api(ENV, fetch) == (False, "HTTP 401") and fetch.seen == [(ORIGIN + "/api/v1/copy", 10)]


def test_an_unreadable_api_path_is_down_and_asks_nothing(monkeypatch):
    monkeypatch.setattr(ap, "PROMOTE", ap.REPO / "conf" / "deploy" / "no_such_file.py")
    never = fetch_with()
    up, reason = ap.probe_api(ENV, never)
    assert up is False and reason.startswith("API path unreadable (") and never.seen == []


def test_the_pub_check_names_the_container_role_and_database_as_apply_pub_does(monkeypatch):
    pub = ap._load("apply_pub_for_test", ap.APPLY_PUB)
    assert list(ap.pub_command()) == ["docker", "exec", pub.container(), "pg_isready", "-U", pub.ADMIN, "-d", pub.DATABASE, "-t", "10"] == PUB_CMD
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    assert ap.pub_command()[2] == "pgdt_pub_rehearsal"
    assert not {"psql", "PGPASSWORD", "-W", "--password"} & set(ap.pub_command())


def test_a_refused_pub_container_is_down_and_runs_nothing(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt-db")
    run = run_with()
    assert ap.probe_pub(run) == (False, "DT_PUB_CONTAINER refused by apply_pub") and run.seen == []


def test_a_pub_database_that_does_not_answer_or_times_out_is_down():
    assert ap.probe_pub(run_with(code=2)) == (False, "pg_isready exit 2")
    assert ap.probe_pub(run_with(boom=subprocess.TimeoutExpired(PUB_CMD, 20))) == (False, "timeout after 20 s")
    assert ap.probe_pub(run_with(boom=FileNotFoundError())) == (False, "docker client not found")


@pytest.mark.parametrize("boom", [TimeoutError("timed out"), urllib.error.URLError(TimeoutError("timed out"))])
def test_a_site_that_times_out_is_down(tmp_path, boom):
    hc = pinger()
    got = ap.run_all(state=state_with(tmp_path), env=ENV, fetch=fetch_with(boom=boom), run=run_with(), opener=hc)
    assert got["members-site"] == got["members-api"] == (False, "timeout", "ok")
    assert hc.seen[:2] == [(URLS["members-site"] + "/fail", "POST", "timeout"), (URLS["members-api"] + "/fail", "POST", "timeout")]


def test_an_engine_that_times_out_is_down(tmp_path):
    hc = pinger()
    run = run_with(boom=subprocess.TimeoutExpired(["docker", "info"], 20))
    up, reason, _ = ap.run_all(state=state_with(tmp_path), env=ENV, fetch=fetch_with(), run=run, opener=hc)["docker-engine"]
    assert (up, reason) == (False, "timeout after 20 s") and hc.seen[2][0] == URLS["docker-engine"] + "/fail"


def test_a_refused_connection_a_missing_client_and_no_origin_are_down_with_a_short_reason():
    assert ap.probe_members(ENV, fetch_with(boom=urllib.error.URLError(ConnectionRefusedError()))) == (False, "unreachable (ConnectionRefusedError)")
    assert ap.probe_members(ENV, fetch_with(boom=urllib.error.URLError("no host"))) == (False, "unreachable (URLError)")
    assert ap.probe_docker(run_with(boom=FileNotFoundError())) == (False, "docker client not found")
    never = fetch_with()
    assert ap.probe_members({}, never) == (False, "PGDT_MEMBERS_ORIGIN not set") and never.seen == []
    assert ap.probe_api({}, never) == (False, "PGDT_MEMBERS_ORIGIN not set") and never.seen == []
    assert ap.probe_members({"PGDT_MEMBERS_ORIGIN": "http://members.example:8443"}, never)[0] is False and never.seen == []


def test_no_url_file_is_a_clear_error_and_no_ping(tmp_path, capsys):
    hc = pinger()
    assert ap.main(state=state_with(tmp_path, names=("docker-engine",)), env=ENV, fetch=fetch_with(), run=run_with(), opener=hc) == 1
    assert hc.seen == [(URLS["docker-engine"], "GET", "")]
    out = capsys.readouterr().out
    assert "members-site: up (HTTP 200), ping no url file" in out and "pub-database: up (exit 0), ping no url file" in out
    hc = pinger()
    assert ap.main(state=tmp_path / "empty", env=ENV, fetch=fetch_with(), run=run_with(), opener=hc) == 1 and hc.seen == []


def test_no_ping_url_and_no_origin_reach_the_output(tmp_path, capsys):
    ap.main(state=state_with(tmp_path), env=ENV, fetch=fetch_with(status=503), run=run_with(code=1), opener=pinger())
    ap.main(state=state_with(tmp_path), env=ENV, fetch=fetch_with(), run=run_with(), opener=pinger())
    out = capsys.readouterr().out
    assert "secret-uuid" not in out and "hc-ping" not in out and "members.example" not in out


def test_the_certificate_is_checked_against_the_members_ca_when_one_is_named_and_not_otherwise(tmp_path):
    off = ap.tls_context({})
    assert off.verify_mode == ssl.CERT_NONE and off.check_hostname is False
    with pytest.raises(OSError):
        ap.tls_context({"PGDT_MEMBERS_CA": str(tmp_path / "missing.pem")})
    assert ap.probe_members({**ENV, "PGDT_MEMBERS_CA": str(tmp_path / "missing.pem")}) == (False, "PGDT_MEMBERS_CA unreadable")
    assert ap.probe_api({**ENV, "PGDT_MEMBERS_CA": str(tmp_path / "missing.pem")}) == (False, "PGDT_MEMBERS_CA unreadable")


def test_the_site_probes_connect_to_the_named_address_with_the_origins_host_and_as_resolved_without_one(monkeypatch):
    """#468: production on ESI listens only on its bind address, so its unit names that address (PGDT_MEMBERS_CONNECT) and the probe connects
    there with the origin's host name, as the deploy's probe does; without it the origin is asked as its name resolves."""
    made, opened = [], []

    @contextlib.contextmanager
    def answer(req, timeout=None, context=None):
        opened.append((req.full_url, timeout, context is not None))
        yield types.SimpleNamespace(status=200)

    @contextlib.contextmanager
    def director_open(fullurl, data=None, timeout=None):            # OpenerDirector.open's signature: a positional timeout would be the body
        assert data is None
        opened.append((fullurl.full_url, timeout, False))
        yield types.SimpleNamespace(status=200)

    def opener(connect, ctx):
        made.append((connect, ctx.verify_mode))
        return types.SimpleNamespace(open=director_open)
    monkeypatch.setattr(ap, "connecting_opener", opener)
    monkeypatch.setattr(ap.urllib.request, "urlopen", answer)
    assert ap.probe_members({**ENV, "PGDT_MEMBERS_CONNECT": " 192.0.2.53 "}) == (True, "HTTP 200")
    assert ap.probe_api({**ENV, "PGDT_MEMBERS_CONNECT": "192.0.2.53"}) == (True, "HTTP 200")
    assert made == [({"members.example": "192.0.2.53"}, ssl.CERT_NONE)] * 2
    assert opened == [(ORIGIN + "/healthz", 10, False), (ORIGIN + "/api/v1/copy", 10, False)]
    opened.clear()
    assert ap.probe_members({**ENV, "PGDT_MEMBERS_CONNECT": ""}) == (True, "HTTP 200") and len(made) == 2
    assert opened == [(ORIGIN + "/healthz", 10, True)]                                      # urlopen with the probe's TLS context


def test_the_four_checks_are_in_the_monitors_table_every_5_minutes_with_10_minutes_grace():
    declared = healthchecks_tf.checks()                           # each period is PGDT_LivenessPing's trigger, every PT5M (test_healthchecks_terraform.py)
    assert {k: declared[k][:3] for k in ap.CHECKS} == {k: (f"pgdt-{k}", 300, 600) for k in ("members-site", "members-api", "docker-engine", "pub-database")}


# ---- the probe library: the HTTP status and the every-URL-200 probe the deploy scripts call ----

def test_http_status_takes_an_error_status_as_a_status_and_raises_anything_else():
    fetch = fetch_with(status=404)
    assert ap.http_status(ORIGIN + "/x", fetch, 7, "agent") == 404 and fetch.seen == [(ORIGIN + "/x", 7)]
    assert ap.http_status(ORIGIN + "/x", fetch_with(), 7, "agent") == 200
    with pytest.raises(ConnectionRefusedError):
        ap.http_status(ORIGIN + "/x", fetch_with(boom=ConnectionRefusedError()), 7, "agent")


def test_probe_urls_needs_every_url_to_answer_200_and_stops_at_one_that_does_not_answer():
    seen = []

    def fetch_of(codes):
        it = iter(codes)

        @contextlib.contextmanager
        def fetch(req, timeout):
            seen.append((req.full_url, req.get_method(), req.get_header("User-agent"), timeout))
            c = next(it)
            if isinstance(c, BaseException):
                raise c
            if c != 200:
                raise urllib.error.HTTPError(req.full_url, c, "x", {}, None)
            yield types.SimpleNamespace(status=c)
        return fetch
    urls = (ORIGIN + "/a", ORIGIN + "/b")
    assert ap.probe_urls(urls, 15, "pgdt-x", fetch_of([200, 200])) == (True, "answered 200 200")
    assert seen == [(ORIGIN + "/a", "GET", "pgdt-x", 15), (ORIGIN + "/b", "GET", "pgdt-x", 15)]
    assert ap.probe_urls(urls, 15, "pgdt-x", fetch_of([502, 200])) == (False, "answered 502 200")
    seen.clear()
    assert ap.probe_urls(urls, 15, "pgdt-x", fetch_of([urllib.error.URLError(ConnectionRefusedError()), 200])) == (False, ORIGIN + "/a: URLError")
    assert len(seen) == 1
    with pytest.raises(ValueError):
        ap.probe_urls(urls, 15, "pgdt-x", fetch_of([ValueError("not a network error")]))


def test_probe_urls_does_not_verify_the_lan_certificate_by_default(monkeypatch):
    seen = []

    @contextlib.contextmanager
    def urlopen(req, context=None, timeout=None):
        seen.append((context.verify_mode, context.check_hostname, timeout))
        yield types.SimpleNamespace(status=200)
    monkeypatch.setattr(ap.urllib.request, "urlopen", urlopen)
    assert ap.probe_urls((ORIGIN + "/a",), 15, "pgdt-x") == (True, "answered 200")
    assert seen == [(ssl.CERT_NONE, False, 15)]


def test_probe_urls_connects_to_the_given_address_with_the_urls_host_for_tls_and_the_host_header(tmp_path, monkeypatch):
    """curl --resolve: a loopback TLS listener stands in for the proxy's bind address; members.example.test resolves nowhere, so only `connect`
    reaches it, and the listener sees the URL's host as the TLS server name and the Host header."""
    import datetime
    import http.server
    import threading

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "members.example.test")])
    now = datetime.datetime.now(datetime.UTC)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key()).serial_number(1)
            .not_valid_before(now - datetime.timedelta(minutes=1)).not_valid_after(now + datetime.timedelta(hours=1)).sign(key, hashes.SHA256()))
    (tmp_path / "site.crt").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp_path / "site.key").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    seen = {"sni": [], "host": []}
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(tmp_path / "site.crt", tmp_path / "site.key")
    server_ctx.sni_callback = lambda sock, server_name, ctx: seen["sni"].append(server_name)

    class Site(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen["host"].append(self.headers["Host"])
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args):
            pass

    server = http.server.HTTPServer(("127.0.0.1", 0), Site)
    server.socket = server_ctx.wrap_socket(server.socket, server_side=True)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    for proxy in ("HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(proxy, raising=False)
    try:
        url = f"https://members.example.test:{port}/api/v1/copy"
        assert ap.probe_urls((url,), 5, "pgdt-x", connect={"members.example.test": "127.0.0.1"}) == (True, "answered 200")
        assert seen == {"sni": ["members.example.test"], "host": [f"members.example.test:{port}"]}
        other = ap.probe_urls((f"https://127.0.0.1:{port}/",), 5, "pgdt-x", connect={"members.example.test": "192.0.2.10"})
        assert other == (True, "answered 200")                                        # a host the mapping does not name connects as before
    finally:
        server.shutdown()
        server.server_close()
