"""orchestration/http_probe.py: the deploy-time HTTP probe the deploy scripts call, the HTTP status and the every-URL-200 probe. HTTP is a fake,
except for one loopback TLS listener that stands in for the proxy's bind address."""
import contextlib
import pathlib
import ssl
import sys
import types
import urllib.error

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "orchestration"))
import http_probe as hp  # noqa: E402

ORIGIN = "https://members.example:8443"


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


def test_http_status_takes_an_error_status_as_a_status_and_raises_anything_else():
    fetch = fetch_with(status=404)
    assert hp.http_status(ORIGIN + "/x", fetch, 7, "agent") == 404 and fetch.seen == [(ORIGIN + "/x", 7)]
    assert hp.http_status(ORIGIN + "/x", fetch_with(), 7, "agent") == 200
    with pytest.raises(ConnectionRefusedError):
        hp.http_status(ORIGIN + "/x", fetch_with(boom=ConnectionRefusedError()), 7, "agent")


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
    assert hp.probe_urls(urls, 15, "pgdt-x", fetch_of([200, 200])) == (True, "answered 200 200")
    assert seen == [(ORIGIN + "/a", "GET", "pgdt-x", 15), (ORIGIN + "/b", "GET", "pgdt-x", 15)]
    assert hp.probe_urls(urls, 15, "pgdt-x", fetch_of([502, 200])) == (False, "answered 502 200")
    seen.clear()
    assert hp.probe_urls(urls, 15, "pgdt-x", fetch_of([urllib.error.URLError(ConnectionRefusedError()), 200])) == (False, ORIGIN + "/a: URLError")
    assert len(seen) == 1
    with pytest.raises(ValueError):
        hp.probe_urls(urls, 15, "pgdt-x", fetch_of([ValueError("not a network error")]))


def test_probe_urls_does_not_verify_the_lan_certificate_by_default(monkeypatch):
    seen = []

    @contextlib.contextmanager
    def urlopen(req, context=None, timeout=None):
        seen.append((context.verify_mode, context.check_hostname, timeout))
        yield types.SimpleNamespace(status=200)
    monkeypatch.setattr(hp.urllib.request, "urlopen", urlopen)
    assert hp.probe_urls((ORIGIN + "/a",), 15, "pgdt-x") == (True, "answered 200")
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
        assert hp.probe_urls((url,), 5, "pgdt-x", connect={"members.example.test": "127.0.0.1"}) == (True, "answered 200")
        assert seen == {"sni": ["members.example.test"], "host": [f"members.example.test:{port}"]}
        other = hp.probe_urls((f"https://127.0.0.1:{port}/",), 5, "pgdt-x", connect={"members.example.test": "192.0.2.10"})
        assert other == (True, "answered 200")                                        # a host the mapping does not name connects as before
    finally:
        server.shutdown()
        server.server_close()
