"""conf/gateway/: identity (Keycloak) and the reverse proxy (Caddy) as code, decision 0033. These are static checks of what the files say;
the live proof is conf/gateway/check_gateway.py against a running stack (the dry run, then the Operator's deploy). Each `problems_*` function
is shown to fail on the broken variants it exists to catch, or it proves nothing."""
import base64
import copy
import hashlib
import json
import pathlib
import re

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
GW = ROOT / "conf" / "gateway"
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("check_gateway", GW / "check_gateway.py")
check_gateway = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(check_gateway)

_pf_spec = importlib.util.spec_from_file_location("preflight", GW / "preflight.py")
preflight = importlib.util.module_from_spec(_pf_spec)
_pf_spec.loader.exec_module(preflight)

DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
# ours: a pin by digest when the env file gives one (decision 0051, slice 2; env_check.py refuses anything but <name>@sha256:<hex>), else tagged with the release, never a floating tag
OWN_IMAGE = re.compile(r"^\$\{PGDT_(?P<var>API|WEB|PUBDB)_IMAGE:-pgdt-(?P<name>api|web|pubdb):\$\{PGDT_IMAGE_TAG:\?[^}]+\}\}$")


def own_image(ref):
    """The name of one of our images when the reference is the pin-or-tag form and the pin variable is the image's own; else None."""
    m = OWN_IMAGE.match(ref)
    return f"pgdt-{m['name']}" if m and m["var"].lower() == m["name"] else None


def load_compose():
    return yaml.safe_load((GW / "compose.yaml").read_text(encoding="utf-8"))


def load_realm():
    return json.loads((GW / "realm-pgdt.json").read_text(encoding="utf-8").replace("${GATEWAY_ORIGIN}", "https://host.example"))


def load_caddy():
    return (GW / "Caddyfile").read_text(encoding="utf-8")


def problems_compose(c):
    out = []
    services = c.get("services") or {}
    for name, svc in services.items():
        if not (DIGEST.search(svc.get("image", "")) or own_image(svc.get("image", ""))):
            out.append(f"{name}: the image is not pinned by digest, and is not one of ours tagged with the required PGDT_IMAGE_TAG")
        if name not in ("keycloak", "caddy") and svc.get("ports"):
            out.append(f"{name}: publishes a port: only the proxy and the administration console are reachable from the host")
        for v in svc.get("volumes") or []:
            src = re.sub(r"\$\{[A-Z_]+:-(\./[^}]*)\}", r"\1", str(v)).split(":")[0]      # a default that is relative to the stack's folder is not a host path
            if re.match(r"^(/|[A-Za-z]$|~|\$)", src):
                out.append(f"{name}: mounts a host path ({v!r}): paths are relative to the stack's folder")
        if any("docker.sock" in str(v) for v in svc.get("volumes") or []):
            out.append(f"{name}: mounts the Docker socket")
        if svc.get("privileged") or svc.get("network_mode") == "host":
            out.append(f"{name}: privileged or on the host network")
    admin_port = re.compile(r"^\$\{KEYCLOAK_ADMIN_BIND:-127\.0\.0\.1\}:\$\{KEYCLOAK_ADMIN_PORT:\?[^}]+\}:8080$")
    for pt in services.get("keycloak", {}).get("ports") or []:
        if not admin_port.match(str(pt)):
            out.append(f"keycloak publishes a port other than the loopback administration port: {pt!r} (KEYCLOAK_ADMIN_BIND defaulting to 127.0.0.1, a required KEYCLOAK_ADMIN_PORT, no default)")
    if not services.get("keycloak", {}).get("ports"):
        out.append("keycloak publishes no administration port: the console and the master realm would have no door")
    if not str((services.get("keycloak", {}).get("environment") or {}).get("KC_HOSTNAME_ADMIN", "")).startswith("http://127.0.0.1:${KEYCLOAK_ADMIN_PORT:?"):
        out.append("KC_HOSTNAME_ADMIN is not the loopback administration address: the console would link to the public origin, where Caddy answers 404")
    ports = services.get("caddy", {}).get("ports") or []
    if not ports:
        out.append("caddy publishes no port")
    for p in ports:
        if not str(p).startswith("${GATEWAY_BIND:-127.0.0.1}:"):
            out.append(f"caddy port {p!r} does not start with GATEWAY_BIND defaulting to 127.0.0.1 (a bare port or another default listens everywhere)")
    for name, svc in services.items():
        for k, v in (svc.get("environment") or {}).items():
            if re.search(r"PASSWORD|SECRET|TOKEN|KEY", k) and not str(v).startswith("${"):
                out.append(f"{name}: {k} is a literal, not a host environment variable")
    vol = (c.get("volumes") or {}).get("keycloak_pg") or {}
    if vol.get("external") is not True or not vol.get("name"):
        out.append("keycloak_pg is not an external named volume: `docker compose down -v` would delete the realm's users")
    if services.get("keycloak-db", {}).get("ports"):
        out.append("keycloak-db publishes a port: only Keycloak may reach its database")
    if (services.get("keycloak", {}).get("environment") or {}).get("KC_DB") != "postgres":
        out.append("keycloak does not use its Postgres database (KC_DB is not postgres): accounts would sit in the development file store")
    if "keycloak-db" not in services:
        out.append("there is no keycloak-db service")
    return out


def problems_realm(r):
    out = []
    if r.get("registrationAllowed") is not False:
        out.append("self-registration is on: the realm must be invitation-only")
    if r.get("sslRequired") != "all":
        out.append("sslRequired is not 'all'")
    if r.get("users"):
        out.append("the realm file seeds users: accounts come from invite.sh, never from the repository")
    if "secret" in json.dumps(r).lower():
        out.append("the realm file mentions a secret")
    m = re.search(r"length\((\d+)\)", r.get("passwordPolicy") or "")
    if not m or int(m.group(1)) < 12:
        out.append("the password policy does not require 12 characters")
    if r.get("bruteForceProtected") is not True:
        out.append("brute-force protection is off")
    clients = {c["clientId"]: c for c in r.get("clients") or []}
    web, api = clients.get("pgdt-web"), clients.get("pgdt-api")
    if not web or not api:
        return out + ["the realm needs the clients pgdt-web and pgdt-api"]
    if not (web.get("publicClient") and web.get("standardFlowEnabled")):
        out.append("pgdt-web is not a public authorization-code client")
    if web.get("implicitFlowEnabled") or web.get("directAccessGrantsEnabled") or web.get("serviceAccountsEnabled"):
        out.append("pgdt-web allows the implicit, password or service-account flow")
    if (web.get("attributes") or {}).get("pkce.code.challenge.method") != "S256":
        out.append("pgdt-web does not require PKCE S256")
    for uri in (web.get("redirectUris") or []) + (web.get("webOrigins") or []):
        if "*" in uri or not uri.startswith("https://"):
            out.append(f"pgdt-web redirect or origin {uri!r} is a wildcard or not https")
    if not web.get("redirectUris"):
        out.append("pgdt-web has no redirect URI")
    if not api.get("bearerOnly"):
        out.append("pgdt-api is not bearer-only")
    if api.get("standardFlowEnabled") or api.get("directAccessGrantsEnabled") or api.get("publicClient"):
        out.append("pgdt-api can start a login")
    profile_cfg = (((r.get("components") or {}).get("org.keycloak.userprofile.UserProfileProvider") or [{}])[0].get("config") or {}).get("kc.user.profile.config", ["{}"])[0]
    profile = json.loads(profile_cfg)
    if profile.get("unmanagedAttributePolicy") is not None or not profile.get("attributes") or "audience" in {a["name"] for a in profile.get("attributes") or []}:
        out.append("unmanagedAttributePolicy: the user profile is not the explicit one with the policy absent (absent means disabled), or declares `audience` as a user attribute: a user could set their own audience")
    groups = {g["name"]: (g.get("attributes") or {}).get("audience") for g in r.get("groups") or []}
    if groups != {"audience-internal": ["internal"], "audience-authenticated": ["authenticated"], "audience-partner": ["partner"]}:
        out.append(f"the audience groups are not exactly internal, authenticated and partner: {groups}")
    mappers = {m_["name"]: m_ for m_ in web.get("protocolMappers") or []}
    aud = mappers.get("audience-pgdt-api", {}).get("config", {})
    if aud.get("included.client.audience") != "pgdt-api" or aud.get("access.token.claim") != "true":
        out.append("the access token does not get the pgdt-api audience")
    claim = mappers.get("audience-claim", {}).get("config", {})
    if claim.get("claim.name") != "audience" or claim.get("aggregate.attrs") != "true" or claim.get("multivalued") != "false" or claim.get("access.token.claim") != "true":
        out.append("the `audience` claim is not a single value read from the user's groups into the access token")
    return out


def problems_caddy(t):
    out = []
    if re.search(r"auto_https\s+off", t):
        out.append("auto_https off: a site with `tls internal` then gets no certificate")
    if not re.search(r"^\s*admin off\s*$", t, re.M):
        out.append("Caddy's admin endpoint is not turned off")
    if not re.search(r"encode\s+zstd\s+gzip", t):
        out.append("responses are not compressed (the web application's scale numbers assume it)")
    if not re.search(r"@api path /api /api/\*", t):
        out.append("the /api matcher does not cover both /api and /api/*")
    api = re.search(r"handle @api \{(.*?)\n\t\}", t, re.S)
    if not api:
        out.append("no handle block for /api")
    else:
        body = api.group(1)
        if 'not header Authorization "Bearer *"' not in body or not re.search(r"respond @anonymous .* 401", body):
            out.append("/api does not refuse a request without a bearer token with 401")
        if body.find("respond @anonymous") > body.find("reverse_proxy"):
            out.append("/api proxies before it refuses")
        if not re.search(r"^\s*uri strip_prefix /api\b", body, re.M):
            out.append("/api does not strip its prefix: the API serves /v1/..., so every call through the origin would be a 404")
    pub = re.search(r"@public_api \{(.*?)\n\t\}\n\thandle @public_api \{(.*?)\n\t\}", t, re.S)
    if not pub:
        out.append("no public_api matcher and handle for the two public documents")
    else:
        matcher, handle = pub.group(1), pub.group(2)
        paths = re.findall(r"^\s*path (.+)$", matcher, re.M)
        if paths != ["/api/v1/copy /api/v1/key-numbers"]:
            out.append(f"the paths that pass without a bearer token are not exactly /api/v1/copy and /api/v1/key-numbers: {paths}")
        if not re.search(r"^\s*method GET\s*$", matcher, re.M) or len(re.findall(r"^\s*method ", matcher, re.M)) != 1:
            out.append("the public documents are not limited to GET")
        if "respond" in handle or "uri strip_prefix /api" not in handle or "reverse_proxy {$GATEWAY_API_UPSTREAM}" not in handle:
            out.append("the public handle does not strip the prefix and proxy to the API")
        if t.find("handle @public_api") > t.find("handle @api {"):
            out.append("the public handle comes after the /api refusal, so the refusal would win")
        if t.count("@public_api") != 2:
            out.append("the public matcher is used outside its own handle")
    login = re.search(r"@login path ([^\n]+)", t)
    allowed = set(login.group(1).split()) if login else set()
    if allowed != {"/auth/realms/pgdt", "/auth/realms/pgdt/*", "/auth/resources/*", "/auth/js/*"}:
        out.append(f"the public part of /auth is not exactly the pgdt realm and its assets: {sorted(allowed)}")
    if t.count("reverse_proxy keycloak:8080") != 1:
        out.append("Keycloak is proxied outside the @login handle")
    if not re.search(r"@other_auth path /auth /auth/\*\s*\n\s*handle @other_auth \{\s*\n\s*respond \"not found\" 404", t):
        out.append("the rest of /auth is not answered with 404")
    if re.search(r"^\s*http://", t, re.M) or ":80 " in t:
        out.append("a plain-http site is declared")
    return out + problems_rate_limit(t)


# The rate-limit zones (#1131): name -> (matcher lines, key, window setting, events setting). The matcher lines are compared as written.
TOKEN, CLIENT = "{http.request.header.Authorization}", "{client_ip}"
ZONES = {
    "api_subject": (["path /api/v1/*", 'header Authorization "Bearer *"'], TOKEN, "GATEWAY_RATELIMIT_WINDOW", "GATEWAY_RATELIMIT_SUBJECT_EVENTS"),
    "api_client": (["path /api/v1/*"], CLIENT, "GATEWAY_RATELIMIT_WINDOW", "GATEWAY_RATELIMIT_CLIENT_EVENTS"),
    "scenario_write": (["method POST PUT PATCH DELETE", "path /api/v1/scenarios /api/v1/scenarios/*", 'header Authorization "Bearer *"'], TOKEN,
                       "GATEWAY_RATELIMIT_WRITE_WINDOW", "GATEWAY_RATELIMIT_WRITE_EVENTS"),
}


def rate_limit_zones(t):
    """The site's rate_limit zones as {name: (matcher lines, key, window, events)}, or None when there is no site-level rate_limit block."""
    block = re.search(r"^\trate_limit \{\n(.*?)\n\t\}$", t, re.S | re.M)
    if not block:
        return None
    zones = {}
    for name, body in re.findall(r"^\t\tzone (\w+) \{\n(.*?)\n\t\t\}$", block.group(1), re.S | re.M):
        match = re.search(r"^\t\t\tmatch \{\n(.*?)\n\t\t\t\}$", body, re.S | re.M)
        field = lambda k, body=body: (re.search(rf"^\t\t\t{k} (\S+)$", body, re.M) or [None, None])[1]       # noqa: E731
        zones[name] = ([ln.strip() for ln in match.group(1).splitlines()] if match else [], field("key"), field("window"), field("events"))
    return zones


def problems_rate_limit(t):
    out = []
    options = re.search(r"^\{\n(.*?)^\}$", t, re.S | re.M)                     # the global options: the first block, before any site
    if not options or not re.search(r"^\torder rate_limit before basic_auth$", options.group(1), re.M):
        out.append("rate_limit is not ordered before basic_auth in the global options: the module's directive has no standard place, and Caddy refuses the file without one")
    zones = rate_limit_zones(t)
    if zones is None:
        return out + ["no site-level rate_limit block: the API has no rate limit (OWASP API4)"]
    if t.find("\trate_limit {") > t.find("\thandle "):
        out.append("the rate_limit block comes after a handle block, so the path it sees may already be stripped of /api")
    for name, (matcher, key, window, events) in ZONES.items():
        got = zones.get(name)
        if got is None:
            out.append(f"the rate-limit zone {name} is missing")
            continue
        if got[0] != matcher:
            out.append(f"the rate-limit zone {name} matches {got[0]}, not {matcher}")
        if got[1] != key:
            out.append(f"the rate-limit zone {name} is keyed by {got[1]}, not {key}")
        if (got[2], got[3]) != ("{$" + window + "}", "{$" + events + "}"):
            out.append(f"the rate-limit zone {name}'s window and events are not the settings {window} and {events}")
    return out


# ---- the files as committed ----------------------------------------------------------------------------------------------------

def test_the_committed_files_pass_their_own_checks():
    assert problems_compose(load_compose()) == []
    assert problems_realm(load_realm()) == []
    assert problems_caddy(load_caddy()) == []


def test_the_images_are_the_official_ones():
    images = [s["image"] for s in load_compose()["services"].values()]
    # decision 0033 item 7: no image but ours (tagged with the release) and the two official ones, Keycloak and the `postgres` image for Keycloak's own database, both pinned by digest.
    kinds = [own_image(i) or i.split("@")[0].rsplit(":", 1)[0] for i in images]
    assert kinds == ["pgdt-pubdb", "pgdt-pubdb", "pgdt-api", "postgres", "quay.io/keycloak/keycloak", "pgdt-web"], images


def test_every_third_party_image_is_written_with_tag_and_digest_in_every_compose_file():
    """#799: name:tag@sha256:<digest>. The digest decides what runs; the tag is what Dependabot reads to propose a raise, so a pin without it is never raised."""
    for f in ("compose.yaml", "compose.lan.yaml"):
        c = yaml.safe_load((GW / f).read_text(encoding="utf-8"))
        theirs = [s["image"] for s in c["services"].values() if not own_image(s["image"])]
        assert theirs and all(re.fullmatch(r"\S+:[\w.-]+@sha256:[0-9a-f]{64}", i) for i in theirs), (f, theirs)


def test_our_images_take_a_pin_by_digest_or_the_release_tag_in_every_compose_file():
    """Decision 0051, slice 2: each of our image lines is `${PGDT_<NAME>_IMAGE:-pgdt-<name>:${PGDT_IMAGE_TAG:?...}}`, the pin variable being the image's own."""
    for f in ("compose.yaml", "compose.lan.yaml"):
        c = yaml.safe_load((GW / f).read_text(encoding="utf-8"))
        ours = [s["image"] for s in c["services"].values() if "pgdt-" in s["image"]]
        assert ours and all(own_image(i) for i in ours), (f, ours)
    assert own_image("${PGDT_API_IMAGE:-pgdt-web:${PGDT_IMAGE_TAG:?x}}") is None                  # another image's pin variable
    assert own_image("pgdt-api:${PGDT_IMAGE_TAG:?x}") is None and own_image("${PGDT_API_IMAGE}") is None   # no pin, or no tag to fall back to
    assert own_image("${PGDT_API_IMAGE:-pgdt-api:latest}") is None                                 # a floating tag


def test_every_environment_variable_the_compose_file_reads_is_named_in_the_template():
    text = (GW / "compose.yaml").read_text(encoding="utf-8")
    used = set(re.findall(r"\$\{([A-Z_]+)[:}]", text))
    template = (GW / "env.template").read_text(encoding="utf-8")
    named = set(re.findall(r"^([A-Z_]+)=", template, re.M))
    for identity in (GW / "env").glob("*.env"):                       # the names that make a stack a different stack are committed in env/<env>.env, not asked for in the secrets file
        named |= set(re.findall(r"^([A-Z_]+)=", identity.read_text(encoding="utf-8"), re.M))
    assert used and used <= named, used - named
    assert not (GW / "env.example").exists(), "one template, no second list of the same names"
    assert not re.search(r"^[A-Z_]+=[^\s#]", template, re.M) or all(m in ("127.0.0.1", "8443", "internal", "./certs.empty", "api:8000", "./snapshot", "/audit/series_export.jsonl", *RATE_LIMIT_DEFAULTS.values()) for m in re.findall(r"^[A-Z_]+=([^\s#]+)", template, re.M)), "the template holds names and rules; the only values are the defaults the compose file has too"


RATE_LIMIT_DEFAULTS = {"GATEWAY_RATELIMIT_WINDOW": "1m", "GATEWAY_RATELIMIT_SUBJECT_EVENTS": "600", "GATEWAY_RATELIMIT_CLIENT_EVENTS": "1200",
                       "GATEWAY_RATELIMIT_WRITE_WINDOW": "1m", "GATEWAY_RATELIMIT_WRITE_EVENTS": "30"}


def test_every_rate_limit_setting_is_declared_with_one_default_and_reaches_the_proxy():
    """#1131: each setting the Caddyfile's zones read is in the env template with its default, and both compose files hand it to the proxy with the same default."""
    read = set(re.findall(r"\{\$(GATEWAY_RATELIMIT_\w+)\}", load_caddy()))
    assert read == set(RATE_LIMIT_DEFAULTS), read ^ set(RATE_LIMIT_DEFAULTS)
    template = dict(re.findall(r"^(GATEWAY_RATELIMIT_\w+)=(\S*)", (GW / "env.template").read_text(encoding="utf-8"), re.M))
    assert template == RATE_LIMIT_DEFAULTS, template
    for f in ("compose.yaml", "compose.lan.yaml"):
        env = yaml.safe_load((GW / f).read_text(encoding="utf-8"))["services"]["caddy"]["environment"]
        assert {k: v for k, v in env.items() if k.startswith("GATEWAY_RATELIMIT_")} == {k: f"${{{k}:-{v}}}" for k, v in RATE_LIMIT_DEFAULTS.items()}, f
    for k, v in RATE_LIMIT_DEFAULTS.items():
        assert re.fullmatch(r"\d+[smh]", v) if k.endswith("_WINDOW") else int(v) > 0, (k, v)
    assert int(RATE_LIMIT_DEFAULTS["GATEWAY_RATELIMIT_WRITE_EVENTS"]) < int(RATE_LIMIT_DEFAULTS["GATEWAY_RATELIMIT_SUBJECT_EVENTS"])      # the write zone is the stricter


def zones_for(caddy, method, path, bearer):
    """Which rate-limit zones count a request: a model of the zones' matchers (path as in caddy_path_matches, method, and the bearer header), each zone tried."""
    hit = []
    for name, (matcher, _, _, _) in rate_limit_zones(caddy).items():
        ok = True
        for line in matcher:
            kind, _, args = line.partition(" ")
            if kind == "path":
                ok &= any(caddy_path_matches(p, path) for p in args.split())
            elif kind == "method":
                ok &= method in args.split()
            elif kind == "header":
                ok &= args == 'Authorization "Bearer *"' and bearer
            else:
                raise AssertionError(f"the model knows no matcher {kind!r}")
        if ok:
            hit.append(name)
    return hit


def test_the_zones_cover_the_routes():
    caddy = load_caddy()
    assert zones_for(caddy, "GET", "/api/v1/copy", bearer=False) == ["api_client"]                                    # the public documents: per client address
    assert zones_for(caddy, "GET", "/api/v1/stations", bearer=True) == ["api_subject", "api_client"]                  # a signed-in read: per token, under the address ceiling
    assert zones_for(caddy, "GET", "/api/v1/stations", bearer=False) == ["api_client"]                                # refused 401 after it is counted
    for method in ("POST", "PUT"):
        assert zones_for(caddy, method, "/api/v1/scenarios", bearer=True) == ["api_subject", "api_client", "scenario_write"]
        assert zones_for(caddy, method, "/api/v1/scenarios/42/runs", bearer=True) == ["api_subject", "api_client", "scenario_write"]
    assert "scenario_write" not in zones_for(caddy, "GET", "/api/v1/scenarios", bearer=True)                           # a read of a scenario is a read
    assert "scenario_write" not in zones_for(caddy, "POST", "/api/v1/scenariosx", bearer=True)
    for path in ("/", "/assets/index-abc.js", "/basemap/basemap.pmtiles", "/auth/realms/pgdt/protocol/openid-connect/token"):
        assert zones_for(caddy, "GET", path, bearer=False) == [], path                                                  # the static files and the login are not the API's


def _caddy_with_rate_limit():
    """The path of a caddy binary that holds caddy-ratelimit, or None (the stock binary has no rate_limit directive and could not adapt the file)."""
    import shutil
    import subprocess
    exe = shutil.which("caddy")
    if not exe:
        return None
    mods = subprocess.run([exe, "list-modules"], capture_output=True, text=True, timeout=60)
    return exe if mods.returncode == 0 and "http.handlers.rate_limit" in mods.stdout.split() else None


def test_the_caddyfile_adapts_with_the_rate_limit_module(tmp_path):
    """`caddy adapt` on the committed file, with the settings at their defaults. Skipped where no caddy with the module is on PATH; the image build runs the same
    command (Dockerfile.web), so the release cannot be built from a file that does not adapt."""
    import json as _json
    import os
    import subprocess
    exe = _caddy_with_rate_limit()
    if exe is None:
        pytest.skip("no caddy binary with caddy-ratelimit on PATH")
    env = dict(os.environ, GATEWAY_HOST="localhost", GATEWAY_TLS="internal", GATEWAY_API_UPSTREAM="api:8000", **RATE_LIMIT_DEFAULTS)
    done = subprocess.run([exe, "adapt", "--config", str(GW / "Caddyfile"), "--adapter", "caddyfile"], capture_output=True, text=True, env=env, timeout=60)
    assert done.returncode == 0, done.stderr[-2000:]
    assert '"handler":"rate_limit"' in _json.dumps(_json.loads(done.stdout), separators=(",", ":"))


def test_the_realm_placeholder_is_the_one_compose_passes_to_keycloak():
    compose = (GW / "compose.yaml").read_text(encoding="utf-8")
    realm = (GW / "realm-pgdt.json").read_text(encoding="utf-8")
    assert set(re.findall(r"\$\{([A-Z_]+)\}", realm)) == {"GATEWAY_ORIGIN"}
    assert re.search(r"^\s+GATEWAY_ORIGIN: \$\{GATEWAY_ORIGIN\}", compose, re.M)


LITERAL_SECRET = re.compile(r"(?im)^[^#\n]*\b[A-Z_]*(?:PASSWORD|SECRET|TOKEN)[A-Z_]*[ \t]*[:=][ \t]*[\"']?(?![\"']?\$|[\"']?\s*$|[\"']?[A-Za-z_ ]*\([^)]*\))([^\s\"'#]{6,})")


def test_no_secret_is_in_the_directory():
    for f in (x for x in GW.iterdir() if x.is_file() and x.suffix != ".py"):      # the done-check reads its account from the environment; its variables are not literals
        found = LITERAL_SECRET.findall(f.read_text(encoding="utf-8"))
        assert found == [], (f.name, found)


def test_the_secret_scan_bites():
    assert LITERAL_SECRET.search("      KC_BOOTSTRAP_ADMIN_PASSWORD: hunter2hunter2\n")
    assert LITERAL_SECRET.search("export KEYCLOAK_ADMIN_PASSWORD=hunter2hunter2\n")
    assert not LITERAL_SECRET.search("      KC_BOOTSTRAP_ADMIN_PASSWORD: ${KEYCLOAK_ADMIN_PASSWORD:?set it}\n")
    assert not LITERAL_SECRET.search("KEYCLOAK_ADMIN_PASSWORD=\n")


# ---- mutants: each broken variant must be refused ---------------------------------------------------------------------------------

def test_compose_checks_bite():
    base = load_compose()

    def mut(fn):
        c = copy.deepcopy(base)
        fn(c)
        return problems_compose(c)
    assert any("digest" in p for p in mut(lambda c: c["services"]["caddy"].update(image="caddy:2.11-alpine")))
    assert any("digest" in p for p in mut(lambda c: c["services"]["keycloak"].update(image="quay.io/keycloak/keycloak:latest")))
    assert any("publishes a port" in p for p in mut(lambda c: c["services"]["keycloak"].update(ports=["8080:8080"])))
    for bad in ("0.0.0.0:8081:8080", "8081:8080", "127.0.0.1:8081:8080", "${KEYCLOAK_ADMIN_PORT:?x}:8080", "${KEYCLOAK_ADMIN_BIND:-127.0.0.1}:${KEYCLOAK_ADMIN_PORT:-8081}:8080", "${KEYCLOAK_ADMIN_BIND:-0.0.0.0}:${KEYCLOAK_ADMIN_PORT:?x}:8080", "[::]:${KEYCLOAK_ADMIN_PORT:?x}:8080"):
        assert any("publishes a port" in p for p in mut(lambda c, bad=bad: c["services"]["keycloak"].update(ports=[bad]))), bad
    assert any("no administration port" in p for p in mut(lambda c: c["services"]["keycloak"].pop("ports")))
    assert any("KC_HOSTNAME_ADMIN" in p for p in mut(lambda c: c["services"]["keycloak"]["environment"].pop("KC_HOSTNAME_ADMIN")))
    assert any("KC_HOSTNAME_ADMIN" in p for p in mut(lambda c: c["services"]["keycloak"]["environment"].update(KC_HOSTNAME_ADMIN="https://h.example/auth")))
    assert any("GATEWAY_BIND" in p for p in mut(lambda c: c["services"]["caddy"].update(ports=["443:8443"])))
    assert any("GATEWAY_BIND" in p for p in mut(lambda c: c["services"]["caddy"].update(ports=["${GATEWAY_BIND:-0.0.0.0}:443:8443"])))
    assert any("GATEWAY_BIND" in p for p in mut(lambda c: c["services"]["caddy"].update(ports=["${GATEWAY_BIND:?x}:443:8443"])))
    assert any("literal" in p for p in mut(lambda c: c["services"]["keycloak"]["environment"].update(KC_BOOTSTRAP_ADMIN_PASSWORD="hunter2hunter2")))
    assert any("external named volume" in p for p in mut(lambda c: c["volumes"]["keycloak_pg"].pop("external")))
    assert any("publishes a port" in p and "keycloak-db" in p for p in mut(lambda c: c["services"]["keycloak-db"].update(ports=["5432:5432"])))
    assert any("development file store" in p for p in mut(lambda c: c["services"]["keycloak"]["environment"].update(KC_DB="dev-file")))
    assert any("literal" in p for p in mut(lambda c: c["services"]["keycloak-db"]["environment"].update(POSTGRES_PASSWORD="hunter2hunter2")))
    assert any("Docker socket" in p for p in mut(lambda c: c["services"]["caddy"]["volumes"].append("/var/run/docker.sock:/var/run/docker.sock")))
    assert any("host network" in p for p in mut(lambda c: c["services"]["caddy"].update(network_mode="host")))
    assert any("digest" in p for p in mut(lambda c: c["services"]["api"].update(image="pgdt-api:latest")))
    assert any("publishes a port" in p and "api" in p for p in mut(lambda c: c["services"]["api"].update(ports=["8000:8000"])))
    assert any("publishes a port" in p and "pub-db" in p for p in mut(lambda c: c["services"]["pub-db"].update(ports=["5432:5432"])))
    assert any("host path" in p for p in mut(lambda c: c["services"]["pub-restore"]["volumes"].append("C:/data/snapshot:/snapshot:ro")))
    assert any("host path" in p for p in mut(lambda c: c["services"]["caddy"]["volumes"].append("/srv/web:/srv/web:ro")))


def test_realm_checks_bite():
    base = load_realm()

    def mut(fn):
        r = copy.deepcopy(base)
        fn(r)
        return problems_realm(r)
    web = lambda r: next(c for c in r["clients"] if c["clientId"] == "pgdt-web")      # noqa: E731
    api = lambda r: next(c for c in r["clients"] if c["clientId"] == "pgdt-api")      # noqa: E731
    assert any("invitation-only" in p for p in mut(lambda r: r.update(registrationAllowed=True)))
    assert any("sslRequired" in p for p in mut(lambda r: r.update(sslRequired="external")))
    assert any("seeds users" in p for p in mut(lambda r: r.update(users=[{"username": "x"}])))
    assert any("secret" in p for p in mut(lambda r: web(r).update(secret="abc")))
    assert any("12 characters" in p for p in mut(lambda r: r.update(passwordPolicy="length(8)")))
    assert any("brute" in p for p in mut(lambda r: r.update(bruteForceProtected=False)))
    assert any("PKCE" in p for p in mut(lambda r: web(r)["attributes"].pop("pkce.code.challenge.method")))
    assert any("PKCE" in p for p in mut(lambda r: web(r)["attributes"].update({"pkce.code.challenge.method": "plain"})))
    assert any("implicit, password" in p for p in mut(lambda r: web(r).update(directAccessGrantsEnabled=True)))
    assert any("implicit, password" in p for p in mut(lambda r: web(r).update(implicitFlowEnabled=True)))
    assert any("wildcard" in p for p in mut(lambda r: web(r).update(redirectUris=["https://host.example/*"])))
    assert any("wildcard" in p for p in mut(lambda r: web(r).update(redirectUris=["http://host.example/cb"])))
    assert any("not a public" in p for p in mut(lambda r: web(r).update(publicClient=False)))
    assert any("bearer-only" in p for p in mut(lambda r: api(r).update(bearerOnly=False)))
    assert any("start a login" in p for p in mut(lambda r: api(r).update(standardFlowEnabled=True)))
    assert any("audience groups" in p for p in mut(lambda r: r["groups"].append({"name": "audience-public", "attributes": {"audience": ["public"]}})))
    assert any("audience groups" in p for p in mut(lambda r: r["groups"].pop()))
    assert any("unmanagedAttributePolicy" in p for p in mut(lambda r: r.pop("components")))            # no explicit profile: left to the version's default

    def profile_with(**kw):
        def f(r):
            comp = r["components"]["org.keycloak.userprofile.UserProfileProvider"][0]["config"]
            prof = json.loads(comp["kc.user.profile.config"][0])
            prof.update(kw)
            comp["kc.user.profile.config"] = [json.dumps(prof)]
        return f
    assert any("unmanagedAttributePolicy" in p for p in mut(profile_with(unmanagedAttributePolicy="ENABLED")))
    assert any("unmanagedAttributePolicy" in p for p in mut(profile_with(unmanagedAttributePolicy="ADMIN_EDIT")))
    assert any("unmanagedAttributePolicy" in p for p in mut(profile_with(unmanagedAttributePolicy="ADMIN_VIEW")))
    assert any("pgdt-api audience" in p for p in mut(lambda r: web(r)["protocolMappers"].pop(0)))
    assert any("single value" in p for p in mut(lambda r: next(m for m in web(r)["protocolMappers"] if m["name"] == "audience-claim")["config"].update(multivalued="true")))
    assert any("single value" in p for p in mut(lambda r: next(m for m in web(r)["protocolMappers"] if m["name"] == "audience-claim")["config"].update({"aggregate.attrs": "false"})))


def test_caddy_checks_bite():
    base = load_caddy()
    bad = {
        "auto_https": base.replace("auto_https disable_redirects", "auto_https off"),
        "admin": base.replace("\tadmin off\n", ""),
        "compression": base.replace("encode zstd gzip", "encode gzip"),
        "api_matcher": base.replace("@api path /api /api/*", "@api path /api/*"),
        "api_refusal": base.replace('respond @anonymous "authentication required" 401', 'respond @anonymous "authentication required" 200'),
        "api_order": re.sub(r'(\t\theader @anonymous[^\n]*\n\t\trespond @anonymous[^\n]*\n)(\t\treverse_proxy \{\$GATEWAY_API_UPSTREAM\}\n)', r"\2\1", base),
        "strip": base.replace("\t\turi strip_prefix /api            # the API serves /v1/...; the origin's /api is only the door to it\n", ""),
        "admin_console": base.replace("/auth/js/*", "/auth/js/* /auth/admin/*"),
        "master": base.replace("/auth/realms/pgdt /auth/realms/pgdt/*", "/auth/realms/*"),
        "second_proxy": base.replace('\t\trespond "not found" 404', "\t\treverse_proxy keycloak:8080"),
        "plain_http": base + "\nhttp://example.test {\n\trespond \"x\"\n}\n",
        "public_third_path": base.replace("path /api/v1/copy /api/v1/key-numbers", "path /api/v1/copy /api/v1/key-numbers /api/v1/version"),
        "public_wildcard": base.replace("path /api/v1/copy /api/v1/key-numbers", "path /api/v1/*"),
        "public_any_method": base.replace("\t\tmethod GET\n", ""),
        "public_two_methods": base.replace("\t\tmethod GET\n", "\t\tmethod GET POST\n"),
        "public_removed": base.replace("handle @public_api {", "handle @nobody {"),
        "public_after_refusal": base.replace("\t@public_api {", "\thandle @api {\n\t\trespond \"authentication required\" 401\n\t}\n\t@public_api {", 1),
        "rl_order": base.replace("\torder rate_limit before basic_auth\n", ""),
        "rl_removed": base.replace("\trate_limit {", "\trate_limit_off {"),
        "rl_zone_missing": base.replace("zone scenario_write {", "zone scenario_writes {"),
        "rl_subject_by_ip": base.replace("\t\t\tkey {http.request.header.Authorization}\n\t\t\twindow {$GATEWAY_RATELIMIT_WINDOW}",
                                         "\t\t\tkey {client_ip}\n\t\t\twindow {$GATEWAY_RATELIMIT_WINDOW}", 1),
        "rl_client_narrowed": base.replace("\t\t\t\tpath /api/v1/*\n\t\t\t}\n\t\t\tkey {client_ip}", "\t\t\t\tpath /api/v1/copy\n\t\t\t}\n\t\t\tkey {client_ip}"),
        "rl_write_get": base.replace("method POST PUT PATCH DELETE", "method GET"),
        "rl_literal_limit": base.replace("events {$GATEWAY_RATELIMIT_WRITE_EVENTS}", "events 30"),
        "rl_after_handle": base.replace("\trate_limit {", "\thandle /x {\n\t\trespond 204\n\t}\n\trate_limit {", 1),
    }
    wants = {"auto_https": "auto_https off", "admin": "admin endpoint", "compression": "compressed", "api_matcher": "matcher", "api_refusal": "401",
             "api_order": "proxies before", "strip": "strip its prefix", "admin_console": "pgdt realm and its assets", "master": "pgdt realm and its assets",
             "second_proxy": "outside the @login", "plain_http": "plain-http",
             "public_third_path": "not exactly /api/v1/copy", "public_wildcard": "not exactly /api/v1/copy", "public_any_method": "limited to GET",
             "public_two_methods": "limited to GET", "public_removed": "no public_api", "public_after_refusal": "comes after",
             "rl_order": "ordered before basic_auth", "rl_removed": "no site-level rate_limit", "rl_zone_missing": "scenario_write is missing",
             "rl_subject_by_ip": "api_subject is keyed by {client_ip}", "rl_client_narrowed": "api_client matches", "rl_write_get": "scenario_write matches",
             "rl_literal_limit": "scenario_write's window and events", "rl_after_handle": "after a handle block"}
    for k, text in bad.items():
        assert text != base, f"the mutation {k} changed nothing"
        assert any(wants[k] in p for p in problems_caddy(text)), (k, problems_caddy(text))


# ---- the done-check's own helpers ---------------------------------------------------------------------------------------------------

def test_pkce_follows_rfc_7636():
    # RFC 7636 appendix B
    v = "dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"
    assert base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode() == "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    verifier, challenge = check_gateway.pkce_pair()
    assert 43 <= len(verifier) <= 128 and challenge == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    assert check_gateway.pkce_pair()[0] != verifier


def test_the_login_form_is_found_whichever_way_the_attributes_are_ordered_and_entities_are_undone():
    a = '<form id="kc-form-login" onsubmit="x" action="https://h/auth/x?session_code=1&amp;execution=2&amp;client_id=pgdt-web" method="post">'
    b = '<form action="https://h/y?a=1&amp;b=2" id="kc-form-login">'
    assert check_gateway.login_form_action(a) == "https://h/auth/x?session_code=1&execution=2&client_id=pgdt-web"
    assert check_gateway.login_form_action(b) == "https://h/y?a=1&b=2"
    assert check_gateway.login_form_action('<form id="other" action="/x">') is None


def test_jwt_claims_decodes_the_payload_only():
    body = base64.urlsafe_b64encode(json.dumps({"audience": "partner", "aud": ["pgdt-api"]}).encode()).rstrip(b"=").decode()
    assert check_gateway.jwt_claims(f"x.{body}.y") == {"audience": "partner", "aud": ["pgdt-api"]}


def test_the_done_check_refuses_to_run_without_an_account(capsys, monkeypatch):
    monkeypatch.delenv("GATEWAY_CHECK_USER", raising=False)
    assert check_gateway.main(["https://localhost:18443"]) == 2
    assert "GATEWAY_CHECK_USER" in capsys.readouterr().out


def test_invite_refuses_anything_but_the_three_audiences_and_never_prints_the_admin_password():
    t = (GW / "invite.sh").read_text(encoding="utf-8")
    assert "set -euo pipefail" in t and "internal|authenticated|partner" in t
    assert "public" not in re.sub(r"[^\n]*there is no `public`[^\n]*\n", "", t)         # no `public` account can be invited
    assert "KC_BOOTSTRAP_ADMIN" not in t and "KC_CLI_PASSWORD" not in t                       # the bootstrap admin is not used: deleting it breaks nothing
    assert "IFS= read -r KC_CLI_CLIENT_SECRET" in t and "--client pgdt-ops" in t and '< "$ops_secret_file"' in t   # the service account's secret arrives on standard input (test_gateway_invite proves it is never an argument)
    assert '"temporary":true' in t                                                         # the one-time password must be changed at first login
    assert "rm -rf ~/.keycloak" in t and "trap cleanup EXIT" in t                           # the admin session cached in the container is deleted


# ---- the done-check's strict step ------------------------------------------------

def test_the_strict_done_check_step_names_what_each_wrong_status_points_at():
    assert check_gateway.api_verdict(200)[0] is True
    for status, hint in ((401, "token"), (403, "audience"), (404, "prefix"), (502, "running"), (503, "ready"), (500, "unexpected")):
        ok, why = check_gateway.api_verdict(status)
        assert not ok and hint in why and str(status) in why, (status, why)


def caddy_path_matches(pattern, path):
    """Caddy's `path` matcher for the two forms used here: an exact path, or a trailing `*` (a prefix)."""
    return path.startswith(pattern[:-1]) if pattern.endswith("*") else path == pattern


def caddy_answer(caddy, path):
    """Which block of the Caddyfile takes a path under /auth: 'login' (proxied), 'not found' (404), or None. The blocks are tried in the order written."""
    login = re.search(r"@login path ([^\n]+)", caddy).group(1).split()
    if any(caddy_path_matches(x, path) for x in login):
        return "login"
    other = re.search(r"@other_auth path ([^\n]+)", caddy).group(1).split()
    return "not found" if any(caddy_path_matches(x, path) for x in other) else None


def test_the_master_realm_and_the_console_are_not_routed_through_caddy():
    """The service account lives in master, and its safety depends on this: its token endpoint, the console and the admin API must all fall to the 404 block.
    (check_gateway.py asks the running origin for the same paths; this is the static half.) The model matches the text of the path and does not normalise it, so it scores
    a traversal such as /auth/realms/pgdt/../master/... as "login"; whether Caddy cleans such a path before it matches is proved only by the live check, which asks for the plain and the
    percent-encoded forms and expects 404 for each."""
    caddy = load_caddy()
    for path in ("/auth/realms/master/protocol/openid-connect/token", "/auth/realms/master/.well-known/openid-configuration", "/auth/admin/master/console/", "/auth/admin/realms/master/clients",
                 "/auth/admin/realms/pgdt/users", "/auth/metrics", "/auth/realms/masterx/protocol/openid-connect/token", "/auth/realms/pgdt/../master/protocol/openid-connect/token"):
        assert caddy_answer(caddy, path) == ("login" if path.startswith("/auth/realms/pgdt/") else "not found"), path
    assert caddy_answer(caddy, "/auth/realms/pgdt/protocol/openid-connect/auth") == "login"          # the matcher model sees the pgdt realm as public


def test_the_master_realm_checks_bite_on_a_caddyfile_that_routes_master():
    """The mutant: the whole realms tree public. The master token endpoint would then be proxied."""
    caddy = load_caddy().replace("/auth/realms/pgdt /auth/realms/pgdt/*", "/auth/realms/*")
    assert caddy_answer(caddy, "/auth/realms/master/protocol/openid-connect/token") == "login"


def test_the_live_check_asks_for_the_master_token_endpoint_and_the_admin_api():
    t = (GW / "check_gateway.py").read_text(encoding="utf-8")
    assert "/auth/realms/master/protocol/openid-connect/token" in t and "/auth/admin/realms/master/clients" in t
    for traversal in ("/auth/realms/pgdt/../master/protocol/openid-connect/token", "/auth/realms/pgdt/%2e%2e/master/protocol/openid-connect/token", "/auth/realms/pgdt/%2E%2E/master/protocol/openid-connect/token"):
        assert traversal in t, traversal


# ---- caching and the basemap: the text, then the served values on a real Caddy ---------------------------------------------------

def _static_handles(caddy):
    """The `/basemap/*` handle and the web application's handle of the committed Caddyfile, as text."""
    base = re.search(r"\thandle /basemap/\* \{.*?\n\t\}\n", caddy, re.S)
    web = re.search(r"\thandle \{\n\t\troot \* /srv/web.*?\n\t\}\n", caddy, re.S)
    assert base and web, "the basemap handle and the web handle are not both found"
    return base.group(0), web.group(0)


def test_the_shell_is_revalidated_and_the_hashed_assets_are_immutable_in_the_text():
    base, web = _static_handles(load_caddy())
    assert re.search(r'@shell not path /assets/\*\n\s*header @shell Cache-Control "no-cache"', web)
    assert re.search(r'@assets path /assets/\*\n\s*header @assets Cache-Control "public, max-age=31536000, immutable"', web)
    assert not re.search(r'^\s*header Cache-Control', web, re.M), "a header line with no matcher runs after the matched ones and would overwrite the assets rule"
    assert 'root * /srv/basemap' in base and "file_server" in base and "Cache-Control \"public, max-age=31536000, immutable\"" in base
    assert "reverse_proxy" not in base and "Authorization" not in base                     # public static, like web/dist: nothing of ours is behind it
    assert load_caddy().index("handle /basemap/*") < load_caddy().index("root * /srv/web"), "the basemap handle comes before the web fallback"


def test_compose_mounts_the_basemap_volume_read_only():
    vols = yaml.safe_load((GW / "compose.yaml").read_text(encoding="utf-8"))["services"]["caddy"]["volumes"]
    mine = [v for v in vols if v.endswith(":/srv/basemap:ro")]
    assert mine == ["basemap:/srv/basemap:ro"], mine           # the named volume pub-restore fills from the bundle: no host path


def _docker_caddy_image():
    import shutil
    import subprocess
    if not shutil.which("docker"):
        return None
    r = subprocess.run(["docker", "image", "inspect", "caddy:2.11-alpine", "--format", "{{.Id}}"], capture_output=True, timeout=60)
    return "caddy:2.11-alpine" if r.returncode == 0 else None


def test_a_real_caddy_serves_the_headers_and_a_range(tmp_path):
    """The served values, not the text: two `header` lines set one field, so only a running Caddy says which one reaches the client (the first version of the Caddyfile served /assets/* as no-cache; this test is what caught it).
    The check needs the image caddy:2.11-alpine to be present locally (the stack's own image); where it is absent the test skips and the text tests above still hold (CI has no Docker caddy image on every runner). The throwaway site holds the committed handles unchanged; it only swaps the TLS site address for a plain loopback port. Skipped where the Caddy image is not present.
    The files go into the container with `docker cp`, never a bind mount, so the daemon needs no view of this test's folder: under the service account pgdt, Airflow's PrivateTmp puts
    that folder in a /tmp of the unit's own, which Docker Desktop's daemon does not see, and a bind mount of it carries nothing. The host port is Docker's pick of a free one."""
    import os
    import subprocess
    import time
    import urllib.error
    import urllib.request
    import uuid
    image = _docker_caddy_image()
    if image is None:
        pytest.skip("docker or the caddy image is not available here")
    web, basemap = tmp_path / "web", tmp_path / "basemap"
    (web / "assets").mkdir(parents=True)
    basemap.mkdir()
    (web / "index.html").write_text("<html>shell</html>", encoding="utf-8")
    (web / "assets" / "index-abc123.js").write_text("console.log(1)", encoding="utf-8")
    (basemap / "jp-20261101.pmtiles").write_bytes(bytes(range(256)) * 4)
    base, webh = _static_handles(load_caddy())
    cfg = tmp_path / "Caddyfile"
    cfg.write_text("{\n\tadmin off\n\tauto_https off\n}\n:8080 {\n" + base + webh + "}\n", encoding="utf-8")
    # Unique per call, not per second: two gate runs of this host reaching this line in the same second named the container alike and `docker run` exited 125 (2026-11-15).
    name = f"pgdt_caddy_test_{uuid.uuid4().hex[:12]}"
    created = subprocess.run(["docker", "create", "--name", name, "-p", "127.0.0.1::8080", image], capture_output=True, text=True, timeout=120)
    assert created.returncode == 0, f"docker create exited {created.returncode} for {name}: {created.stderr.strip()[-600:]}"      # the next failure names itself
    try:
        for source, target in ((cfg, "/etc/caddy/Caddyfile"), (web, "/srv/web"), (basemap, "/srv/basemap")):
            copied = subprocess.run(["docker", "cp", os.path.join(source, ".") if source.is_dir() else str(source), f"{name}:{target}"], capture_output=True, text=True, timeout=120)
            assert copied.returncode == 0, f"docker cp {source} exited {copied.returncode}: {copied.stderr.strip()[-600:]}"
        started = subprocess.run(["docker", "start", name], capture_output=True, text=True, timeout=120)
        assert started.returncode == 0, f"docker start exited {started.returncode} for {name}: {started.stderr.strip()[-600:]}"
        port = subprocess.run(["docker", "port", name, "8080/tcp"], capture_output=True, text=True, check=True, timeout=30).stdout.strip().splitlines()[0].rsplit(":", 1)[1]

        def get(path, headers=None):
            for _ in range(30):
                try:
                    r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}{path}", headers=headers or {}), timeout=10)
                    return r.status, r.headers, r.read()
                except urllib.error.HTTPError as e:
                    return e.code, e.headers, e.read()
                except OSError:
                    time.sleep(0.5)
            raise AssertionError("caddy did not answer")

        immutable = "public, max-age=31536000, immutable"
        for path in ("/", "/index.html", "/some/client/route"):
            status, h, body = get(path)
            assert status == 200 and body == b"<html>shell</html>" and h["Cache-Control"] == "no-cache", (path, status, h["Cache-Control"])
        status, h, _ = get("/assets/index-abc123.js")
        assert status == 200 and h["Cache-Control"] == immutable, h["Cache-Control"]                  # immutable, not no-cache: the rules match disjoint paths
        status, h, body = get("/basemap/jp-20261101.pmtiles", {"Range": "bytes=10-19"})
        assert status == 206 and body == bytes(range(10, 20)) and h["Content-Range"] == "bytes 10-19/1024", (status, h["Content-Range"])
        assert h["Cache-Control"] == immutable and h["Accept-Ranges"] == "bytes"
        assert get("/basemap/nothing.pmtiles")[0] == 404                                              # a missing tile file is a 404, not the web shell
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=60)


# ---- the bind rule: the tailnet, one admitted IIS address, loopback; nothing else ---------------------------------------------------

def test_the_bind_rule_admits_the_tailnet_loopback_and_exactly_one_iis_address(monkeypatch):
    # The admitted address is a fact of the host, the host setting PGDT_MEMBERS_SITE_ADDRESS: the rule is tested on a documentation address (RFC 5737).
    monkeypatch.setenv(preflight.MEMBERS_SITE_SETTING, "192.0.2.53")
    ok = ["127.0.0.1", "100.100.1.2", "100.64.0.1", "192.0.2.53"]
    no = ["0.0.0.0", "", "localhost", "::", "192.0.2.54", "192.0.2.0", "192.0.3.1", "192.0.0.0/16", "192.168.1.5", "10.0.0.1", "100.63.255.255", "192.0.2.53 "]
    assert [a for a in ok if not preflight.bind_ok(a)] == []
    assert [a for a in no if preflight.bind_ok(a)] == []
    assert preflight.iis_lan() == frozenset({"192.0.2.53"})


def test_the_preflight_admits_no_iis_address_when_the_host_setting_is_unset_or_not_one_plain_address(monkeypatch, tmp_path):
    """Fail closed: conftest points PGDT_HOST_ENV at no file, so the setting is unset and only the tailnet and loopback pass."""
    assert preflight.MEMBERS_SITE_SETTING == "PGDT_MEMBERS_SITE_ADDRESS" and preflight.PATHS == ROOT / "dt" / "paths.py"
    assert preflight.iis_lan() == frozenset() and not preflight.bind_ok("192.0.2.53") and preflight.bind_ok("127.0.0.1")
    for bad in ("0.0.0.0", "127.0.0.2", "100.64.0.9", "224.0.0.1", "169.254.1.1", "240.0.0.1", "192.0.2.0/24", "192.0.2.53:8443", "members.example",
                "192.000.2.53"):
        monkeypatch.setenv(preflight.MEMBERS_SITE_SETTING, bad)
        assert preflight.members_site_problem(bad) and preflight.iis_lan() == frozenset(), bad
        assert not preflight.bind_ok("0.0.0.0"), bad
    monkeypatch.delenv(preflight.MEMBERS_SITE_SETTING)
    host_env = tmp_path / "host.env"
    host_env.write_text("PGDT_MEMBERS_SITE_ADDRESS=192.0.2.53   # the members' site\n", encoding="utf-8")
    monkeypatch.setenv("PGDT_HOST_ENV", str(host_env))                               # the host env file answers when the environment does not
    assert preflight.bind_ok("192.0.2.53") and not preflight.bind_ok("192.0.2.54")


LAN_PS1 = (GW / "lan_firewall.ps1").read_text(encoding="utf-8")


def test_the_lan_firewall_script_is_ascii_scoped_and_has_its_rollback():
    assert LAN_PS1.isascii() and "\r" not in LAN_PS1
    assert "[string]$Name = 'PGDT demo (LAN only)'" in LAN_PS1                       # a rule of an earlier name is removed with -Name
    assert "$Port   = 8443" in LAN_PS1
    add = [ln for ln in LAN_PS1.splitlines() if ln.startswith("New-NetFirewallRule")]
    assert len(add) == 1 and "-Direction Inbound" in add[0] and "-Action Allow" in add[0] and "-Protocol TCP" in add[0]
    assert "-LocalPort $Port" in add[0] and "-LocalAddress $Local" in add[0] and "-RemoteAddress $Remote" in add[0]
    assert "Any" not in add[0].replace("-Profile Any", "")                        # the remote scope is never Any
    assert "[switch]$Remove" in LAN_PS1 and "Remove-NetFirewallRule" in LAN_PS1
    assert "0.0.0.0" not in LAN_PS1.replace("0.0.0.0/", "")


def test_the_lan_firewall_scope_comes_from_the_host_settings_and_fails_closed():
    """The address and the range are host settings (conf/deploy/host.env.template), asked of dt/paths.py by Get-HostSetting as elsewhere; the script
    holds no address, and when either does not resolve to an address inside a network of prefix 8 to 32 it adds nothing."""
    assert not re.search(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", LAN_PS1)            # no address literal of any kind
    assert "$Local  = Get-HostSetting 'PGDT_MEMBERS_SITE_ADDRESS'" in LAN_PS1 and "$Remote = Get-HostSetting 'PGDT_MEMBERS_SITE_RANGE'" in LAN_PS1
    assert "& $py -I (Join-Path $Repo 'dt\\paths.py') $Name" in LAN_PS1 and "if ($LASTEXITCODE -ne 0) { return $null }" in LAN_PS1
    assert "$Repo   = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)" in LAN_PS1     # conf/gateway -> the checkout
    from dt import paths
    assert {"PGDT_MEMBERS_SITE_ADDRESS", "PGDT_MEMBERS_SITE_RANGE"} <= set(paths.names())
    remove = LAN_PS1.index("if ($Remove) {")
    read, refuse, add = (LAN_PS1.index("Get-HostSetting 'PGDT_MEMBERS_SITE_ADDRESS'"), LAN_PS1.index("\n  exit 4\n"), LAN_PS1.index("\nNew-NetFirewallRule"))
    assert remove < read < refuse < add                                            # -Remove needs neither setting; nothing is added before the check
    gate = LAN_PS1[read:refuse]
    assert "if ($null -eq $localNumber -or -not $rangeOk) {" in gate and "NOTHING ADDED" in gate
    assert "$prefix -ge 8 -and $prefix -le 32" in gate and "$netNumber % $size -eq 0" in gate


def test_a_removal_that_finds_no_rule_exits_non_zero_and_names_the_way_out():
    """-Remove under the new default name finds no rule on a host whose rule carries its earlier name: that must not read as a rollback done."""
    remove = LAN_PS1[LAN_PS1.index("if ($Remove) {"):LAN_PS1.index("if ($existing.Count -gt 0)")]
    none = remove[remove.index("if ($existing.Count -eq 0) {"):remove.index("$existing | Remove-NetFirewallRule")]
    assert re.search(r"\bexit 3\b", none) and "exit 0" not in none
    assert "NOTHING WAS REMOVED" in none and "-Remove -Name" in none and "display name" in none


# ---- the shared initial test account of the IIS-network origin (shared_account.sh) ----------------------------------------------------------

SHARED = (GW / "shared_account.sh").read_text(encoding="utf-8")


def problems_shared_account(t):
    out = []
    if not re.search(r'read -rsp ".*Password', t):
        out.append("the password is not read at a hidden prompt")
    code = "\n".join(ln for ln in t.splitlines() if not ln.lstrip().startswith("#"))
    if re.search(r'(-s|--set)\s+["\']?(password|value)=', code) or re.search(r'echo\s+["\']?\$\{?pw', code) or "$pw" in re.sub(r'\$\{#pw\}|"\$pw" (=|!=) ', "", code.replace('"$pw2"', "").replace('printf \'%s\' "$pw"', "")):
        out.append("the password reaches an argument, an echo or a file")
    if '-f - -n' not in code or '"temporary":false' not in code:
        out.append("the password is not sent on stdin as a permanent one")
    if "audience-authenticated" not in code or "audience-internal" in code or "audience-partner" in code:
        out.append("the account is not in the authenticated group alone")
    if "permanentLockout=false" not in code or "bruteForceProtected=true" not in code:
        out.append("brute-force protection is not on with a temporary lockout")
    if "maxFailureWaitSeconds=300" not in code:
        out.append("the lockout is not bounded to a few minutes")
    if "realm-pgdt.json" in code:
        out.append("the script edits the realm file")
    if 'user="${ACCOUNT_USER:-powergrid}"' not in code:
        out.append("the user name is not powergrid by default")
    if "-ge 8" not in code:
        out.append("the 8-character policy is not checked before anything is created")
    if "passwordPolicy=length(8) and notUsername" not in code or "realms/pgdt" not in code:
        out.append("the instance's policy is not length(8) and notUsername set at runtime")
    return out


def test_the_shared_account_script_keeps_the_password_off_arguments_files_and_logs_and_bounds_the_lockout():
    assert problems_shared_account(SHARED) == []
    assert SHARED.isascii() and "\r" not in SHARED


def test_the_shared_account_checks_bite():
    mutants = {
        "prompt": SHARED.replace("read -rsp", "read -rp"),
        "argument": SHARED.replace("-s firstName=Shared", "-s password=$pw -s firstName=Shared"),
        "temporary": SHARED.replace('"temporary":false', '"temporary":true'),
        "group": SHARED.replace("audience-authenticated", "audience-internal"),
        "permanent_lockout": SHARED.replace("permanentLockout=false", "permanentLockout=true"),
        "unbounded": SHARED.replace("maxFailureWaitSeconds=300", "maxFailureWaitSeconds=0"),
        "brute_off": SHARED.replace("bruteForceProtected=true", "bruteForceProtected=false"),
        "length": SHARED.replace("-ge 8", "-ge 1"),
        "policy": SHARED.replace("length(8) and notUsername", "length(1)"),
        "name": SHARED.replace("ACCOUNT_USER:-powergrid", "ACCOUNT_USER:-admin"),
    }
    for name, m in mutants.items():
        assert m != SHARED and problems_shared_account(m), f"shared_account mutant {name} was not caught"
