"""The HTTP probe the deploy scripts run once, after a deploy or a promotion: does each URL answer 200.

The continuous probe of the members' site is the Prometheus blackbox exporter (conf/observability/blackbox.yml, the unit
pgdt-blackbox.service); this module is only the deploy-time check, which must answer before a deploy records its outcome. Every caller
asks a URL for its status through `http_status`, and a probe that needs several URLs to answer 200 calls `probe_urls`. Each caller keeps
its own URLs, timeout, User-Agent and reasons:
  conf/deploy/promote.py         probe_members: RUNBOOK's availability probe of the members' site (8443) before `finish` records a grid success.
  conf/deploy/staging_deploy.py  probe: the same probe on staging (18443) after a deploy, retried while the proxy starts; on production, connected to
                                 the bind address the proxy publishes on (probe_urls' `connect`), whatever the host name resolves to on the host.
It imports the standard library only and sends nothing anywhere but the URLs it is given.
"""

import http.client
import socket
import ssl
import urllib.error
import urllib.request


def unverified_context():
    """A TLS context that checks neither the certificate nor the host name: the LAN sites serve their own certificate (curl -k in the RUNBOOK)."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    return ctx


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
                self._create_connection = lambda host_port, *rest: socket.create_connection(
                    (address, host_port[1]), *rest
                )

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
