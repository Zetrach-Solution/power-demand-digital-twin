"""The one HTTP client every fetcher under dt/ingest uses for a publisher's site.

The data-engineer charter (section 3) sets the rules, and this is where they are kept:
  - a user agent that names the project, never a browser's;
  - robots.txt is read once per host and obeyed. A missing robots.txt (4xx) allows everything, as
    the robots exclusion standard says; any other failure to read it (5xx, timeout) refuses the host;
  - one request at a time, and a fixed gap between two requests to the same host;
  - a timeout on every request.
It also refuses what is not a file: a non-200 reply, an empty body, or an HTML page where a data
file was expected.

Mainstream equivalent: urllib.robotparser for robots.txt, as Python ships it, and a plain
urllib request. A crawling framework (Scrapy) would do the same with more machinery than a handful of
annual files needs.
"""

import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser

# The project and where to reach it (the naming registry's stage 2: no person or academic name in the identity public servers see).
USER_AGENT = (
    "PGDT-data-engineer/1.0 (+https://github.com/Zetrach-Solution/power-demand-digital-twin)"
)
GAP_SECONDS = 6.0
TIMEOUT = 60


def _urlopen(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    return urllib.request.urlopen(req, timeout=timeout)


class PoliteClient:
    """`get(url)` returns (body, lower-cased headers) or raises. `opener`, `clock` and `sleep` are
    injectable so the rules can be tested without a network."""

    def __init__(
        self,
        gap=GAP_SECONDS,
        timeout=TIMEOUT,
        opener=_urlopen,
        clock=time.monotonic,
        sleep=time.sleep,
    ):
        self.gap, self.timeout = gap, timeout
        self._open, self._clock, self._sleep = opener, clock, sleep
        self._robots, self._last = {}, {}

    def _wait(self, host):
        t = self._last.get(host)
        if t is not None:
            d = self.gap - (self._clock() - t)
            if d > 0:
                self._sleep(d)
        self._last[host] = self._clock()

    def _robots_for(self, scheme, host):
        if host in self._robots:
            return self._robots[host]
        rp = urllib.robotparser.RobotFileParser()
        self._wait(host)
        try:
            with self._open(f"{scheme}://{host}/robots.txt", self.timeout) as r:
                rp.parse(r.read().decode("utf-8", "replace").splitlines())
        except urllib.error.HTTPError as e:
            if 400 <= e.code < 500:
                rp.parse([])  # no robots.txt: everything is allowed
            else:
                rp = None  # the site could not say: refuse it
        except (urllib.error.URLError, OSError):
            rp = None
        self._robots[host] = rp
        return rp

    def allowed(self, url):
        p = urllib.parse.urlsplit(url)
        rp = self._robots_for(p.scheme, p.netloc)
        return rp is not None and rp.can_fetch(USER_AGENT, url)

    def get(self, url):
        p = urllib.parse.urlsplit(url)
        if p.scheme not in ("http", "https"):
            raise RuntimeError(f"{url}: not an http(s) address")
        if not self.allowed(url):
            raise RuntimeError(f"{url}: refused by robots.txt (or robots.txt could not be read)")
        self._wait(p.netloc)
        with self._open(url, self.timeout) as r:
            status = getattr(r, "status", 200)
            if status != 200:
                raise RuntimeError(f"{url}: HTTP {status}")
            body = r.read()
            headers = {k.lower(): v for k, v in r.headers.items()}
        if not body:
            raise RuntimeError(f"{url}: empty body")
        if body[:200].lstrip().lower().startswith((b"<!doctype html", b"<html")):
            raise RuntimeError(f"{url}: an HTML page, not the declared file")
        return body, headers
