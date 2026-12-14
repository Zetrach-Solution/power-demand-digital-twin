"""dt/ingest/polite_http.py: the rules every fetcher keeps against a publisher's site (data-engineer charter
section 3). No network: the opener, the clock and the sleep are injected."""
import io
import pathlib
import re
import sys
import urllib.error

import pytest
import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from dt.ingest import polite_http as ph  # noqa: E402


class _Resp:
    def __init__(self, body, status=200, headers=None):
        self._b, self.status, self.headers = body, status, headers or {}

    def read(self):
        return self._b

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class _Site:
    """A fake site: robots.txt is `robots` (bytes), an HTTPError code, or an OSError; every other path is `body`."""

    def __init__(self, robots=b"", body=b"a,b\n1,2\n", status=200):
        self.robots, self.body, self.status, self.calls = robots, body, status, []

    def __call__(self, url, timeout):
        self.calls.append(url)
        if url.endswith("/robots.txt"):
            if isinstance(self.robots, int):
                raise urllib.error.HTTPError(url, self.robots, "x", {}, io.BytesIO(b""))
            if isinstance(self.robots, Exception):
                raise self.robots
            return _Resp(self.robots)
        return _Resp(self.body, self.status, {"Last-Modified": "Mon"})


class _Clock:
    def __init__(self):
        self.t, self.slept = 0.0, []

    def now(self):
        return self.t

    def sleep(self, d):
        self.slept.append(d)
        self.t += d


def _client(site, gap=6.0):
    c = _Clock()
    return ph.PoliteClient(gap=gap, opener=site, clock=c.now, sleep=c.sleep), c


def test_the_user_agent_names_the_project_and_is_not_a_browser():
    assert ph.USER_AGENT.startswith("PGDT-data-engineer/") and "+https://" in ph.USER_AGENT        # the project, and where to reach it
    assert not re.search(r"laborator|universit", ph.USER_AGENT, re.I)                                   # no academic setting (naming registry)
    config = yaml.safe_load((pathlib.Path(__file__).resolve().parents[2] / ".pre-commit-config.yaml").read_text(encoding="utf-8"))
    retired = next(h["entry"] for r in config["repos"] for h in r["hooks"] if h["id"] == "retired-names")
    assert not re.search(retired, ph.USER_AGENT)                                                           # and none of the retired names
    assert "Mozilla" not in ph.USER_AGENT and "Chrome" not in ph.USER_AGENT


def test_the_default_opener_sends_the_project_user_agent(monkeypatch):
    seen = {}

    def fake(req, timeout=None):
        seen["ua"], seen["timeout"] = req.get_header("User-agent"), timeout
        return _Resp(b"x")
    monkeypatch.setattr(ph.urllib.request, "urlopen", fake)
    ph._urlopen("https://example.org/a.csv", 60)
    assert seen == {"ua": ph.USER_AGENT, "timeout": 60}


def test_robots_txt_is_read_once_per_host_and_a_disallowed_path_is_refused_without_a_request():
    site = _Site(robots=b"User-agent: *\nDisallow: /private/\n")
    c, _ = _client(site, gap=0)
    body, headers = c.get("https://example.org/data/a.csv")
    assert body == b"a,b\n1,2\n" and headers == {"last-modified": "Mon"}
    with pytest.raises(RuntimeError, match="robots"):
        c.get("https://example.org/private/b.csv")
    assert site.calls == ["https://example.org/robots.txt", "https://example.org/data/a.csv"]


def test_a_missing_robots_txt_allows_and_an_unreadable_one_refuses_the_host():
    c, _ = _client(_Site(robots=404), gap=0)
    assert c.get("https://example.org/a.csv")[0]
    for robots in (503, OSError("timed out")):
        site = _Site(robots=robots)
        c, _ = _client(site, gap=0)
        with pytest.raises(RuntimeError, match="robots"):
            c.get("https://example.org/a.csv")
        assert site.calls == ["https://example.org/robots.txt"]       # the file itself was never requested


def test_two_requests_to_one_site_are_spaced_by_the_gap_and_other_sites_are_not_delayed():
    site = _Site()
    c, clock = _client(site, gap=6.0)
    c.get("https://a.example/x.csv")        # robots, then the file: one gap between them
    c.get("https://a.example/y.csv")        # another gap
    assert clock.slept == [6.0, 6.0]
    c.get("https://b.example/z.csv")        # a new host: its robots.txt is the first request there
    assert clock.slept == [6.0, 6.0, 6.0]   # robots then file on b: one gap, none carried from a


def test_what_is_not_a_file_is_refused():
    for body, status in ((b"", 200), (b"<!DOCTYPE html><html>404</html>", 200), (b"  <html>moved</html>", 200),
                         (b"a,b\n", 503)):
        c, _ = _client(_Site(body=body, status=status), gap=0)
        with pytest.raises(RuntimeError):
            c.get("https://example.org/a.csv")
    c, _ = _client(_Site(), gap=0)
    with pytest.raises(RuntimeError, match="http"):
        c.get("file:///etc/passwd")
