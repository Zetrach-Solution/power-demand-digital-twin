"""The one HTTP client every fetcher under dt/ingest uses for a publisher's site.

The data-engineer charter (section 3) sets the rules, and this is where they are kept:
  - a user agent that names the project, never a browser's;
  - robots.txt is read once per host and obeyed. A missing robots.txt (4xx) allows everything, as
    the robots exclusion standard says; any other failure to read it (5xx, timeout) refuses the host;
  - one request at a time, and a fixed gap between two requests to the same host;
  - a timeout on every request.
It also refuses what is not a file: a non-200 reply, an empty body, or an HTML page where a data
file was expected. `get_page` reads the HTML page that lists a publisher's files. `post_form` sends a site's own download form
(a POST of application/x-www-form-urlencoded fields) and refuses what `get` refuses. `get_range` asks for a byte range of a file (an HTTP range request, RFC 9110 section 14)
under the same rules, and refuses a reply that is not 206 with the range asked for.

Mainstream equivalent: urllib.robotparser for robots.txt, as Python ships it, and a plain
urllib request. A crawling framework (Scrapy) would do the same with more machinery than a handful of
annual files needs.
"""

import re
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


def _urlopen(url, timeout, headers=None, data=None):
    req = urllib.request.Request(
        url, data=data, headers={**(headers or {}), "User-Agent": USER_AGENT}
    )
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

    def _ready(self, url):
        p = urllib.parse.urlsplit(url)
        if p.scheme not in ("http", "https"):
            raise RuntimeError(f"{url}: not an http(s) address")
        if not self.allowed(url):
            raise RuntimeError(f"{url}: refused by robots.txt (or robots.txt could not be read)")
        self._wait(p.netloc)

    def _read(self, url, **form):
        self._ready(url)
        with self._open(url, self.timeout, **form) as r:
            status = getattr(r, "status", 200)
            if status != 200:
                raise RuntimeError(f"{url}: HTTP {status}")
            body = r.read()
            headers = {k.lower(): v for k, v in r.headers.items()}
        if not body:
            raise RuntimeError(f"{url}: empty body")
        return body, headers

    @staticmethod
    def _file(url, body, headers):
        if body[:200].lstrip().lower().startswith((b"<!doctype html", b"<html")):
            raise RuntimeError(f"{url}: an HTML page, not the declared file")
        return body, headers

    def get(self, url):
        return self._file(url, *self._read(url))

    def post_form(self, url, fields):
        """(body, lower-cased headers) of the file a site's own download form returns for `fields` ({name: value}), sent
        as one application/x-www-form-urlencoded POST under the rules of `get`."""
        data = urllib.parse.urlencode(fields).encode("ascii")
        headers = {"Content-Type": "application/x-www-form-urlencoded"}
        return self._file(url, *self._read(url, headers=headers, data=data))

    def get_page(self, url):
        """(text, lower-cased headers) of a publisher's HTML page, the one that lists its files, under the same rules as
        `get`; decoded by the Content-Type's charset, else UTF-8."""
        body, headers = self._read(url)
        m = re.search(r"charset=([A-Za-z0-9_-]+)", headers.get("content-type", ""))
        return body.decode(m.group(1) if m else "utf-8", "replace"), headers

    def get_range(self, url, start, stop=None):
        """(bytes, the file's whole size) of bytes [start, stop) of `url`, by one range request; with a negative `start` and no `stop`,
        the last -start bytes. Refused unless the reply is 206 with a Content-Range that starts where asked and holds what it says."""
        if stop is None and start >= 0 or stop is not None and not 0 <= start < stop:
            raise ValueError(f"range [{start}, {stop}) is not a range of bytes")
        self._ready(url)
        want = f"bytes={start}" if stop is None else f"bytes={start}-{stop - 1}"
        with self._open(url, self.timeout, headers={"Range": want}) as r:
            status = getattr(r, "status", 200)
            body = r.read()
            got = {k.lower(): v for k, v in r.headers.items()}.get("content-range", "")
        m = re.fullmatch(r"bytes (\d+)-(\d+)/(\d+)", got.strip())
        if status != 206 or not m:
            raise RuntimeError(
                f"{url}: asked for {want}, the reply is HTTP {status} with Content-Range {got!r}"
            )
        first, last, size = (int(g) for g in m.groups())
        if (stop is not None and first != start) or len(body) != last - first + 1:
            raise RuntimeError(f"{url}: asked for {want}, got {got!r} and {len(body)} bytes")
        return body, size
