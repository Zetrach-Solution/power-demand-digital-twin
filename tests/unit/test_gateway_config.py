"""conf/gateway/: identity (Keycloak) and the reverse proxy (Caddy) as code, decision 0033. These are static checks of what the files say;
the live proof is conf/gateway/check_gateway.py against a running stack (the dry run, then the Operator's deploy). Each `problems_*` function
is shown to fail on the broken variants it exists to catch, or it proves nothing."""
import base64
import copy
import hashlib
import itertools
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
    # The rate limits' values are their compose defaults too, held to them one by one in test_the_rate_limit_settings_are_declared_once_with_the_compose_defaults.
    assert not re.search(r"^[A-Z_]+=[^\s#]", template, re.M) or all(m in ("127.0.0.1", "8443", "internal", "./certs.empty", "api:8000", "./snapshot", "/audit/series_export.jsonl") for m in re.findall(r"^(?!GATEWAY_RATE_)[A-Z_]+=([^\s#]+)", template, re.M)), "the template holds names and rules; the only values are the defaults the compose file has too"


def test_the_realm_placeholder_is_the_one_compose_passes_to_keycloak():
    compose = (GW / "compose.yaml").read_text(encoding="utf-8")
    realm = (GW / "realm-pgdt.json").read_text(encoding="utf-8")
    assert set(re.findall(r"\$\{([A-Z_]+)\}", realm)) == {"GATEWAY_ORIGIN"}
    assert re.search(r"^\s+GATEWAY_ORIGIN: \$\{GATEWAY_ORIGIN\}", compose, re.M)


def test_organisations_are_on_and_the_clients_that_get_the_apis_tokens_carry_the_organization_scope():
    """#1123 slice 1b-read: the API reads the caller's organisation from the access token's `organization` claim. The API's client is bearer-only, so the
    tokens it reads are those the web clients get: each carries Keycloak's `organization` client scope, beside the realm's default scopes it keeps
    (`basic` carries `sub`, which the access log needs)."""
    realm = load_realm()
    assert realm["organizationsEnabled"] is True
    staging = json.loads((GW / "realm-pgdt.staging.json").read_text(encoding="utf-8"))
    clients = [c for c in realm["clients"] + staging["clients"] if c["clientId"] in ("pgdt-web", "pgdt-web-dev")]
    assert len(clients) == 2
    for c in clients:
        assert set(c["defaultClientScopes"]) == {"web-origins", "acr", "profile", "roles", "basic", "email", "organization"}, c["clientId"]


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


API_REFUSAL = '\t\t\trespond @anonymous "authentication required" 401\n'
API_PROXY = "\t\t\treverse_proxy {$GATEWAY_API_UPSTREAM}\n"


def test_caddy_checks_bite():
    base = load_caddy()
    bad = {
        "auto_https": base.replace("auto_https disable_redirects", "auto_https off"),
        "admin": base.replace("\tadmin off\n", ""),
        "compression": base.replace("encode zstd gzip", "encode gzip"),
        "api_matcher": base.replace("@api path /api /api/*", "@api path /api/*"),
        "api_refusal": base.replace('respond @anonymous "authentication required" 401', 'respond @anonymous "authentication required" 200'),
        "api_order": base.replace(API_REFUSAL, "").replace(API_PROXY, API_PROXY + API_REFUSAL),
        "strip": base.replace("\t\t\turi strip_prefix /api            # the API serves /v1/...; the origin's /api is only the door to it\n", ""),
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
    }
    wants = {"auto_https": "auto_https off", "admin": "admin endpoint", "compression": "compressed", "api_matcher": "matcher", "api_refusal": "401",
             "api_order": "proxies before", "strip": "strip its prefix", "admin_console": "pgdt realm and its assets", "master": "pgdt realm and its assets",
             "second_proxy": "outside the @login", "plain_http": "plain-http",
             "public_third_path": "not exactly /api/v1/copy", "public_wildcard": "not exactly /api/v1/copy", "public_any_method": "limited to GET",
             "public_two_methods": "limited to GET", "public_removed": "no public_api", "public_after_refusal": "comes after"}
    for k, text in bad.items():
        assert text != base, f"the mutation {k} changed nothing"
        assert any(wants[k] in p for p in problems_caddy(text)), (k, problems_caddy(text))


# ---- rate limits (#1131): the zones, their keys and their place in the route --------------------------------------------------------

RATE_ZONES = {"PUBLIC": "api_public", "READ": "api_read", "WRITE": "api_write"}


def caddy_block(text, head):
    """The body of the first block whose opening line is `<head> {`, braces counted (a placeholder such as {client_ip} opens and closes on its line); None when there is none."""
    m = re.search(r"(?m)^[ \t]*" + re.escape(head) + r" \{[ \t]*$", text or "")
    if not m:
        return None
    depth = 1
    for j in range(m.end(), len(text)):
        depth += {"{": 1, "}": -1}.get(text[j], 0)
        if depth == 0:
            return text[m.end():j]
    return None


def line(body, pattern):
    return re.search(r"(?m)^\s*" + pattern + r"\s*$", body or "")


def problems_rate_limit(t):
    out = []
    pub, api = caddy_block(t, "handle @public_api"), caddy_block(t, "handle @api")
    if pub is None or api is None:
        return ["the public handle or the /api handle is missing: nothing to limit"]
    # rate_limit and jwtauth have no place in Caddy's directive order: outside a route the Caddyfile does not adapt, and the gateway does not start.
    pub_route = caddy_block(pub, "route")
    if pub_route is None:
        return out + ["the public steps are not in one route: rate_limit has no directive order, so the Caddyfile would not adapt"]
    at = [pub_route.find(s) for s in ("rate_limit {", "uri strip_prefix /api", "reverse_proxy {$GATEWAY_API_UPSTREAM}")]
    if -1 in at or at != sorted(at):
        out.append("the public route does not limit, strip the prefix and proxy, in that order")
    public = caddy_block(caddy_block(pub_route, "rate_limit"), "zone api_public")
    if not line(public, r"key \{client_ip\}"):
        out.append("the public documents are not limited per client address (zone api_public keyed by {client_ip})")
    route = caddy_block(api, "route")
    if route is None:
        return out + ["the /api steps are not in one route: Caddy would sort them and limit before the token is verified"]
    if t.count("rate_limit {") != pub_route.count("rate_limit {") + route.count("rate_limit {"):
        out.append("a rate_limit sits outside the public and /api routes: it has no directive order, so the Caddyfile would not adapt")
    at = [route.find(s) for s in ("respond @anonymous", "jwtauth {", "rate_limit {", "uri strip_prefix /api", "reverse_proxy {$GATEWAY_API_UPSTREAM}")]
    if -1 in at or at != sorted(at):
        out.append("the /api route does not refuse the anonymous request, verify the token, limit, strip the prefix and proxy, in that order")
    jwt = caddy_block(route, "jwtauth")
    if not line(jwt, r"jwk_url http://keycloak:8080/auth/realms/pgdt/protocol/openid-connect/certs") or re.search(r"skip_verification|sign_key", jwt or ""):
        out.append("the token's signature is not verified against the pgdt realm's keys: a forged token could choose its own subject")
    if not line(jwt, "audience_whitelist pgdt-api"):
        out.append("the gateway does not require the pgdt-api audience the API requires")
    if not line(jwt, "user_claims sub azp"):
        out.append("the subject is not the token's sub, then azp")
    limits = caddy_block(route, "rate_limit")
    read, write = caddy_block(limits, "zone api_read"), caddy_block(limits, "zone api_write")
    for name, zone in (("api_read", read), ("api_write", write)):
        if not line(zone, r"key \{http\.auth\.user\.id\}"):
            out.append(f"zone {name} is not keyed by the verified token subject")
    read_match = caddy_block(read, "match")
    if not line(read_match, r"path /api /api/\*") or "method" in (read_match or ""):
        out.append("zone api_read does not cover every authenticated /api request")
    write_match = caddy_block(write, "match")
    methods = set((line(write_match, r"method ([A-Z ]+)") or [None, ""])[1].split())
    if not {"POST", "PUT"} <= methods or methods & {"GET", "HEAD", "OPTIONS"}:
        out.append(f"zone api_write does not count the write methods alone: {sorted(methods)}")
    if not line(write_match, r"path /api/v1/scenarios /api/v1/scenarios/\*"):
        out.append("zone api_write does not cover /api/v1/scenarios and everything under it")
    for var, zone in {"PUBLIC": public, "READ": read, "WRITE": write}.items():
        name = RATE_ZONES[var]
        if not (line(zone, rf"window \{{\$GATEWAY_RATE_{var}_WINDOW:[1-9]\d*[smh]\}}") and line(zone, rf"events \{{\$GATEWAY_RATE_{var}_EVENTS:[1-9]\d*\}}")):
            out.append(f"zone {name} does not take its window and events from GATEWAY_RATE_{var}_WINDOW and GATEWAY_RATE_{var}_EVENTS, each with its default")
    return out


def test_the_committed_caddyfile_limits_every_route_to_the_api():
    assert problems_rate_limit(load_caddy()) == []


def test_the_rate_limit_checks_bite():
    base = load_caddy()
    bad = {
        "public_unlimited": re.sub(r"\t\t\trate_limit \{\n.*?\n\t\t\t\}\n", "", base, count=1, flags=re.S),
        "public_static_key": base.replace("key {client_ip}", "key static"),
        "public_no_route": base.replace("\t\troute {\n\t\t\trate_limit {", "\t\t{\n\t\t\trate_limit {", 1),
        "public_limit_after_proxy": base.replace("\t\t\turi strip_prefix /api\n\t\t\treverse_proxy {$GATEWAY_API_UPSTREAM}\n",
                                                 "\t\t\treverse_proxy {$GATEWAY_API_UPSTREAM}\n\t\t\turi strip_prefix /api\n", 1),
        "limit_outside_route": base.replace("\thandle /basemap/* {\n", "\thandle /basemap/* {\n\t\trate_limit {\n\t\t\tzone x {\n\t\t\t}\n\t\t}\n", 1),
        "no_route": base.replace("\t\troute {\n\t\t\t@anonymous", "\t\t{\n\t\t\t@anonymous", 1),
        "limit_before_verify": base.replace("\t\t\tjwtauth {", "\t\t\tjwtauth_moved {").replace("\t\t\turi strip_prefix /api  ", "\t\t\tjwtauth {\n\t\t\t}\n\t\t\turi strip_prefix /api  "),
        "unverified": base.replace("\t\t\t\tjwk_url ", "\t\t\t\tskip_verification\n\t\t\t\tjwk_url "),
        "other_realm": base.replace("realms/pgdt/protocol/openid-connect/certs", "realms/master/protocol/openid-connect/certs"),
        "no_audience": base.replace("\t\t\t\taudience_whitelist pgdt-api\n", ""),
        "claims": base.replace("user_claims sub azp", "user_claims email"),
        "read_by_header": base.replace("\t\t\t\t\tkey {http.auth.user.id}\n\t\t\t\t\twindow {$GATEWAY_RATE_READ", "\t\t\t\t\tkey {http.request.header.Authorization}\n\t\t\t\t\twindow {$GATEWAY_RATE_READ"),
        "write_by_address": base.replace("\t\t\t\t\tkey {http.auth.user.id}\n\t\t\t\t\twindow {$GATEWAY_RATE_WRITE", "\t\t\t\t\tkey {client_ip}\n\t\t\t\t\twindow {$GATEWAY_RATE_WRITE"),
        "read_narrowed": base.replace("\t\t\t\t\t\tpath /api /api/*\n", "\t\t\t\t\t\tpath /api/v1/copy\n"),
        "write_counts_reads": base.replace("method POST PUT PATCH DELETE", "method GET POST PUT PATCH DELETE"),
        "write_misses_put": base.replace("method POST PUT PATCH DELETE", "method POST"),
        "write_elsewhere": base.replace("path /api/v1/scenarios /api/v1/scenarios/*", "path /api/v1/scenario"),
        "literal_limit": base.replace("events {$GATEWAY_RATE_WRITE_EVENTS:30}", "events 1000"),
        "swapped_settings": base.replace("window {$GATEWAY_RATE_READ_WINDOW:1m}", "window {$GATEWAY_RATE_WRITE_WINDOW:1m}", 1),
        "no_default": base.replace("events {$GATEWAY_RATE_PUBLIC_EVENTS:300}", "events {$GATEWAY_RATE_PUBLIC_EVENTS}"),
    }
    wants = {"public_unlimited": "per client address", "public_static_key": "per client address", "public_no_route": "public steps are not in one route",
             "public_limit_after_proxy": "public route does not limit", "limit_outside_route": "outside the public and /api routes", "no_route": "/api steps are not in one route", "limit_before_verify": "in that order",
             "unverified": "signature", "other_realm": "signature", "no_audience": "audience", "claims": "sub, then azp", "read_by_header": "api_read is not keyed",
             "write_by_address": "api_write is not keyed", "read_narrowed": "every authenticated", "write_counts_reads": "write methods alone",
             "write_misses_put": "write methods alone", "write_elsewhere": "/api/v1/scenarios", "literal_limit": "GATEWAY_RATE_WRITE_EVENTS",
             "swapped_settings": "GATEWAY_RATE_READ_WINDOW", "no_default": "GATEWAY_RATE_PUBLIC_EVENTS, each with its default"}
    for k, text in bad.items():
        assert text != base, f"the mutation {k} changed nothing"
        assert any(wants[k] in p for p in problems_rate_limit(text)), (k, problems_rate_limit(text))


def template_values():
    from importlib.util import module_from_spec, spec_from_file_location
    spec = spec_from_file_location("env_check", GW / "env_check.py")
    env_check = module_from_spec(spec)
    spec.loader.exec_module(env_check)
    return env_check.parse((GW / "env.template").read_text(encoding="utf-8"))


def test_the_rate_limit_settings_are_declared_once_with_the_compose_defaults():
    """Every {$GATEWAY_RATE_...} the Caddyfile reads is named in env.template with a value, and both compose files pass it to the proxy with that value as the default."""
    used = {n for n in caddy_settings(load_caddy()) if n.startswith("GATEWAY_RATE_")}
    assert used == {f"GATEWAY_RATE_{z}_{k}" for z in RATE_ZONES for k in ("WINDOW", "EVENTS")}, used
    template = template_values()
    for name in sorted(used):
        value = template.get(name, "")
        assert re.fullmatch(r"[1-9]\d*(s|m|h)" if name.endswith("_WINDOW") else r"[1-9]\d*", value), (name, value)
        for f in ("compose.yaml", "compose.lan.yaml"):
            env = yaml.safe_load((GW / f).read_text(encoding="utf-8"))["services"]["caddy"]["environment"]
            assert env.get(name) == "${" + name + ":-" + value + "}", (f, name, env.get(name))

    def per_minute(zone):
        n, unit = re.fullmatch(r"(\d+)(s|m|h)", template[f"GATEWAY_RATE_{zone}_WINDOW"]).groups()
        return int(template[f"GATEWAY_RATE_{zone}_EVENTS"]) / (int(n) * {"s": 1 / 60, "m": 1, "h": 60}[unit])
    assert per_minute("WRITE") < per_minute("READ"), "the write zone is the stricter one"


WEB_UNITS = ("pgdt-stg-web", "pgdt-prd-web")


def caddy_settings(t):
    """{name: default, or None where some {$NAME} of the Caddyfile has none}."""
    out: dict[str, str | None] = {}
    for name, default in re.findall(r"\{\$([A-Z_]+)(?::([^}]*))?\}", t):
        out[name] = None if name in out and out[name] is None else (default or None)
    return out


def runner_settings():
    """{runner: {setting: value}} for every runner of the web image: each compose file's caddy environment, and each ESI unit's --env flags (host_tasks.yaml)."""
    import shlex
    runners = {f: yaml.safe_load((GW / f).read_text(encoding="utf-8"))["services"]["caddy"]["environment"] for f in ("compose.yaml", "compose.lan.yaml")}
    tasks = (ROOT / "conf" / "deploy" / "host_tasks.yaml").read_text(encoding="utf-8")
    for unit in WEB_UNITS:
        start = re.search(rf"^\s+{unit}\.service: \|\n(?:[^\n]*\n)*?\s+ExecStart=([^\n]*)$", tasks, re.M)
        assert start, f"no ExecStart for {unit} in host_tasks.yaml"
        words = shlex.split(shlex.split(start.group(1))[-1])             # /bin/sh -c '<the docker run line>'
        runners[unit] = {k: v for k, _, v in (w.partition("=") for flag, w in itertools.pairwise(words) if flag == "--env")}
    return runners


def problems_settings(caddy, runners):
    out = []
    settings = caddy_settings(caddy)
    for runner, env in runners.items():
        out += [f"{runner} does not pass {n}, which the Caddyfile reads with no default" for n, d in sorted(settings.items()) if d is None and n not in env]
        if runner.endswith(".yaml"):
            out += [f"{runner} defaults {n} to {env[n]!r}, not the Caddyfile's {d!r}" for n, d in sorted(settings.items()) if d is not None and env.get(n) != "${" + n + ":-" + d + "}"]
    return out


def test_every_setting_the_caddyfile_reads_is_passed_to_the_proxy_by_both_compose_files():
    """Four runners: the two compose files and the two ESI units. A setting the Caddyfile reads with no default is passed by every one; a default is the compose files' too."""
    runners = runner_settings()
    assert set(runners) == {"compose.yaml", "compose.lan.yaml", *WEB_UNITS} and all(runners.values()), runners
    assert problems_settings(load_caddy(), runners) == []


def test_the_settings_checks_bite():
    base, runners = load_caddy(), runner_settings()
    drift = copy.deepcopy(runners)
    drift["compose.lan.yaml"]["GATEWAY_RATE_READ_EVENTS"] = "${GATEWAY_RATE_READ_EVENTS:-6000}"
    assert any("compose.lan.yaml defaults GATEWAY_RATE_READ_EVENTS" in p for p in problems_settings(base, drift))
    unpassed = base.replace("\tencode zstd gzip\n", "\tencode zstd gzip\n\timport {$GATEWAY_EXTRA}\n")
    for unit in WEB_UNITS:
        assert any(f"{unit} does not pass GATEWAY_EXTRA" in p for p in problems_settings(unpassed, runners)), unit


def _caddy_with_the_image_modules():
    import shutil
    import subprocess
    exe = shutil.which("caddy")
    if not exe:
        return None
    listed = subprocess.run([exe, "list-modules"], capture_output=True, text=True, timeout=60)
    return exe if listed.returncode == 0 and {"http.handlers.rate_limit", "http.authentication.providers.jwt"} <= set(listed.stdout.split()) else None


def _caddy(env, args, publish=False):
    """Run the image's Caddy on the committed Caddyfile with exactly `env` as its GATEWAY_* settings: a caddy on PATH with both modules, else the image PGDT_WEB_IMAGE
    names, through docker and never pulled or built. (returncode, stdout, stderr, the running process or container when published). A published run is left started."""
    import os
    import shutil
    import subprocess
    import uuid
    exe, image = _caddy_with_the_image_modules(), os.environ.get("PGDT_WEB_IMAGE")
    if exe:
        base = {k: v for k, v in os.environ.items() if not k.startswith("GATEWAY_")}
        cmd = [exe, *args, "--config", str(GW / "Caddyfile"), "--adapter", "caddyfile"]
        if publish:
            return 0, "", "", subprocess.Popen(cmd, env=dict(base, **env), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        r = subprocess.run(cmd, capture_output=True, text=True, env=dict(base, **env), timeout=120)
        return r.returncode, r.stdout, r.stderr, None
    assert image and shutil.which("docker"), "no caddy with the image modules and no PGDT_WEB_IMAGE"
    name = f"pgdt_caddy_test_{uuid.uuid4().hex[:12]}"
    flags = [x for k, v in env.items() for x in ("--env", f"{k}={v}")] + (["--publish", "127.0.0.1::8443"] if publish else [])
    subprocess.run(["docker", "create", "--pull", "never", "--name", name, "--entrypoint", "caddy", *flags, image, *args,
                    "--config", "/tmp/Caddyfile", "--adapter", "caddyfile"], capture_output=True, text=True, check=True, timeout=120)
    subprocess.run(["docker", "cp", str(GW / "Caddyfile"), f"{name}:/tmp/Caddyfile"], capture_output=True, check=True, timeout=120)
    r = subprocess.run(["docker", "start", *([] if publish else ["--attach"]), name], capture_output=True, text=True, timeout=120)
    if not publish:
        subprocess.run(["docker", "rm", "--force", name], capture_output=True, timeout=60)
    return r.returncode, r.stdout, r.stderr, name if publish else None


def unit_env(unit):
    """The GATEWAY_* settings an ESI unit passes, each $$<host setting> stood in for by a name of the example domain."""
    return {k: re.sub(r"\$\$[A-Z_]+", "members.example", v) for k, v in runner_settings()[unit].items() if k.startswith("GATEWAY_")}


def test_the_caddyfile_adapts_on_a_caddy_with_the_image_modules():
    """`caddy adapt` parses the committed Caddyfile with the template's settings and with exactly each ESI unit's, and the zones it makes are the three named here with the
    Caddyfile's defaults. Then a flood is cut at the edge: Caddy runs with the production unit's settings plus GATEWAY_RATE_PUBLIC_EVENTS=5 (TLS internal, as the staging
    unit's, since the production certificate is a file of the host; the host 127.0.0.1, the address requested) and a dead upstream; five GETs of a public document pass the limiter to a 502, the sixth is refused 429 with
    Retry-After. It needs a caddy on PATH built like the image (xcaddy with caddy-ratelimit and caddy-jwt, Dockerfile.web), or PGDT_WEB_IMAGE and docker; else it skips."""
    import os
    import shutil
    import socket
    import ssl
    import subprocess
    import time
    import urllib.error
    import urllib.request
    if not (_caddy_with_the_image_modules() or (os.environ.get("PGDT_WEB_IMAGE") and shutil.which("docker"))):
        pytest.skip("no caddy with caddy-ratelimit and caddy-jwt on PATH, and no PGDT_WEB_IMAGE")
    defaults = caddy_settings(load_caddy())
    template = {k: v for k, v in template_values().items() if k.startswith("GATEWAY_RATE_")}
    envs = {"template": dict(GATEWAY_HOST="localhost", GATEWAY_TLS="internal", GATEWAY_API_UPSTREAM="api:8000", **template), **{u: unit_env(u) for u in WEB_UNITS}}
    for runner, env in envs.items():
        code, out, err, _ = _caddy(env, ["adapt"])
        assert code == 0, (runner, err[-2000:])
        zones = _zones(json.loads(out))
        assert set(zones) == set(RATE_ZONES.values()), (runner, sorted(zones))
        for var, name in RATE_ZONES.items():
            assert zones[name]["max_events"] == int(defaults[f"GATEWAY_RATE_{var}_EVENTS"]), (runner, name, zones[name])
        assert "client_ip" in zones["api_public"]["key"] and zones["api_read"]["key"] == zones["api_write"]["key"] == "{http.auth.user.id}", zones
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        dead = s.getsockname()[1]
    # The site is the address the requests go to: they carry no SNI and Host 127.0.0.1, which a `localhost` site would not match; the internal issuer covers an IP.
    env = unit_env("pgdt-prd-web") | {"GATEWAY_HOST": "127.0.0.1", "GATEWAY_TLS": "internal", "GATEWAY_API_UPSTREAM": f"127.0.0.1:{dead}", "GATEWAY_RATE_PUBLIC_EVENTS": "5"}
    _, _, _, running = _caddy(env, ["run"], publish=True)
    try:
        port = "8443" if not isinstance(running, str) else subprocess.run(["docker", "port", running, "8443/tcp"], capture_output=True, text=True, check=True, timeout=30).stdout.split()[0].rsplit(":", 1)[1]
        tls = ssl._create_unverified_context()  # noqa: S323 (Caddy's internal CA: the limit, not the certificate, is under test)
        answers = []
        while len(answers) < 6:
            for _ in range(60):
                try:
                    r = urllib.request.urlopen(f"https://127.0.0.1:{port}/api/v1/copy", context=tls, timeout=10)
                    answers.append((r.status, r.headers.get("Retry-After")))
                    break
                except urllib.error.HTTPError as e:
                    answers.append((e.code, e.headers.get("Retry-After")))
                    break
                except OSError:
                    time.sleep(0.5)
            else:
                raise AssertionError("caddy did not answer")
        assert [a[0] for a in answers] == [502] * 5 + [429] and answers[5][1], answers
    finally:
        if isinstance(running, str):
            subprocess.run(["docker", "rm", "--force", running], capture_output=True, timeout=60)
        else:
            running.kill()


def _zones(adapted):
    zones = {}

    def walk(node):
        if isinstance(node, dict):
            if node.get("handler") == "rate_limit":
                zones.update(node.get("rate_limits") or {})
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)
    walk(adapted)
    return zones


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
    assert "try_files" not in web and re.search(r"@route \{\n\s*not path /assets/\*\n\s*not file\n\s*\}\n\s*rewrite @route /index\.html", web)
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
        status, h, body = get("/assets/index-gone.js")
        assert status == 404 and body != b"<html>shell</html>"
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
