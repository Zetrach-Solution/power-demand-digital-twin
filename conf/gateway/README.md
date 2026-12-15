# conf/gateway: identity and the one origin

Decision 0033, and the release bundle ([Zetrach-Solution/power-grid-dt-history#1649](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1649)). The whole serving stack as code in one Docker Compose file: the API, the proxy with the web application inside it, Keycloak on its own PostgreSQL, and the publication database with its one-shot restore. Owned by the control plane, deployed by the Operator, and runnable on any Docker host from a release bundle and one env file.

```
browser ──https──▶ Caddy (the address the env file names) ──▶  /      the built web application (inside the image)
                                                 ├─▶ /api   the API container (Platform); no bearer token, no entry
                                                 └─▶ /auth  Keycloak: the `pgdt` realm's login pages and assets only
```

## Files

| file | what it is |
|---|---|
| `compose.yaml` | six services: `api`, `caddy` (the web image), `keycloak`, `keycloak-db`, `pub-db`, `pub-restore`. Our images (`pgdt-api`, `pgdt-web`, `pgdt-pubdb`) carry the release tag (`PGDT_IMAGE_TAG`, required), or, when the env file pins one, its digest (`PGDT_API_IMAGE`, `PGDT_WEB_IMAGE`, `PGDT_PUBDB_IMAGE` set to `<image>@sha256:<64 hex>`, printed by `conf/deploy/image_digests.py pin`; decision 0051, slice 2); the two official ones (`keycloak` 26.6, `postgres` 16) are pinned by digest. No path on a host appears in it: every path is relative to this folder. Two ports are published and nothing else: the proxy on `GATEWAY_BIND:GATEWAY_PORT` and the administration console on `KEYCLOAK_ADMIN_BIND:KEYCLOAK_ADMIN_PORT`, both defaulting to 127.0.0.1; any other address is a decision the env file makes |
| `compose.lan.yaml` | the LAN stack's compose file (the members' site, 8443), used by `release_up.sh` for `env/lan.env` and `env/staging.env`: `caddy` (the release web image), `api` (the release API image, reading the host's publication database through the DSNs of the secrets file, trusting the LAN CA file `PGDT_JWKS_CA_FILE`) and `keycloak` exactly as it runs today (its own file store on the external volume `pgdt_keycloak_data`). The same project and service names as the running stack, so `up -d --no-deps caddy api` replaces only the proxy and adds the API, and the Operator's rollback brings the old proxy back on the same port. Its API fetches the token keys from the Keycloak of the stack (`PGDT_JWKS_URL` defaults to `http://keycloak:8080/...`; `env_check.py` refuses a URL on the origin's own address, which a container cannot reach), its member exports are off (`PGDT_AUDIT_PATH` empty; `env_check.py` refuses a value until the project lead decides), so are its dataset downloads (`PGDT_EXPORT_DIR` empty in the compose file, no `exports` volume) and its proxy's upstream is `api:8000`. The basemap folder (`GATEWAY_BASEMAP_DIR`) must hold a file named `basemap.pmtiles`, the name the bundle asks for; `env_check.py` refuses a folder that does not. No publication database of its own |
| `Caddyfile` | one site. `/api` refuses a request without a bearer token (401, challenge) before it proxies; only the `pgdt` realm and its assets are public under `/auth` (the admin console, the master realm and the metrics are 404); gzip and zstd on everything, `/api` JSON included |
| `realm-pgdt.json` | the realm: registration off, SSL required, `pgdt-web` (public, code + PKCE S256, no implicit or password flow, exact redirect URI), `pgdt-api` (bearer-only), three audience groups, an `audience` claim and the `pgdt-api` audience in the access token. No users, no secrets |
| `env.template` | every setting the compose file reads, names and rules only; one env file for each stack is made from it, outside the repository and the bundle. Staging and members share no database, credential or Keycloak store |
| `admin_setup.py` | makes the service account `pgdt-ops` and the named administrator; **the project lead runs it** (RUNBOOK, "The gateway's administration") |
| `realm-pgdt.staging.json`, `staging_client.py` | staging only: the dev-only client `pgdt-web-dev` (redirect on `http://127.0.0.1:18950`) as a partial import, and the script that applies it to the running staging Keycloak (RUNBOOK, "The UI inner loop's sign-in client"). No compose file mounts the JSON; the `lan` realm holds no localhost address |
| `realm-pgdt.mlflow.json` | production only: the client `mlflow` of the data platform account's MLflow proxy (`pgdt-mlflow-proxy` of `pgdt-svc`; confidential, code + PKCE S256, redirect on `http://localhost:15500`, reached with `ssh -L`) and its client role `user`, as a partial import the Lead posts once to `pgdt-prd-keycloak` with kcadm (RUNBOOK, "MLflow on ESI"). No compose file mounts it; no secret is in it, Keycloak makes the client's |
| `realm_locale.py` | sets the sign-in languages (Japanese by default, English offered) on a realm that already exists, because `--import-realm` skips an existing realm; `--check` reports only. Signs in as the bootstrap admin from the container's environment, so it is the project lead's to run or to delegate for a named run |
| `invite.sh` | the only way an account comes to exist; signs in as the service account (`KEYCLOAK_OPS_SECRET_FILE`); an outside audience needs the decision as a fifth argument (below); prints a one-time password once |
| `release_up.sh <env>`, `env_check.py`, `preflight.py` | the one way a stack is started, stopped and looked at; `up` first checks the env files (the bind rule: the tailnet range, 127.0.0.1 and the one admitted IIS-network address, the members' site address of the host setting `PGDT_MEMBERS_SITE_ADDRESS`, the project lead's decision of 2026-11-02; the administration port, every required name, no credential shared with the other environment) and refuses on any failure. Also exports and imports the realm's accounts, checks them user by user, and rotates Keycloak's database password |
| `env/staging.env`, `env/members.env`, `env/drill.env`, `env/lan.env` | the committed identity of each environment: project, volumes, ports. Every value differs between all four (the LAN stack's 8443 is the members stack's, and the two are never started on one address). `drill` is for dry runs of a release and the fresh-host check, and is never served to anyone. `lan` is the members' site on the IIS-network address (project `pgdt_gateway_lan`, volume `pgdt_keycloak_data`, port 8443): the release proxy and API with Keycloak as it runs, from `compose.lan.yaml`. `staging` is the staging site (project `pgdt_staging`, volume `pgdt_staging_keycloak_data`, 127.0.0.1:18443, the bind committed in the identity): the same `compose.lan.yaml`, started on every merge by `conf/deploy/staging_deploy.py` at the recorded digests, which only the deploy's environment may give (decision 0051, slice 3). Passwords, DSNs, origin, TLS and the bind address (except staging's) are in the operator's secrets file (`$PGDT_ENV_DIR/<env>.secrets.env`), outside the repository |
| `keycloak_users.py` | the account-by-account comparison behind `users-verify` |
| `lan_firewall.ps1` | the one inbound rule for that address (TCP 8443, from the IIS network range of the host setting `PGDT_MEMBERS_SITE_RANGE` only; both settings unset, it adds nothing), added by the project lead from a clean elevated shell; `-Remove` is the rollback |
| `shared_account.sh` | the one shared initial test account of the IIS-network origin (user `powergrid`, audience `authenticated`, a permanent password typed at a hidden prompt) and a temporary-lockout brute-force setting on that instance; the project lead runs it |
| `check_gateway.py` | the done-check (see below) |
| `archive/` | `compose.host-api.yaml` and `tailnet.env`, the tailnet stack's compose file and identity, retired on 2026-11-25. Nothing reads them, `release_up.sh` and `env_check.py` do not know the identity, and the release bundle leaves the folder out |

## The token

`iss` = `<origin>/auth/realms/pgdt`; `aud` includes `pgdt-api`; `audience` is one string, the account's Keycloak group (`audience-internal`, `audience-authenticated`, `audience-partner`). There is no `public` account: a request with no valid token is refused at the proxy and again in the API. Roles are not used. Access token lifetime is 300 s. The ID token does not carry `audience`.

## What the gateway expects of the API (Platform's side)

- An ASGI app at **`dt.api.main:app`**, built with `create_app(store, resolve)` where `store` is made from `pg_query()` and `resolve` from `resolver_from_verified_claims` over a `Verifier` for the issuer. No work at import beyond reading the environment; a missing variable is a startup error that names the variable and not its value.
- The environment: `PGDT_PUB_DSN_RO`, `PGDT_PUB_DSN_INTERNAL` (already read by `store.pg_query`), `PGDT_ISSUER` (`<GATEWAY_ORIGIN>/auth/realms/pgdt`), and optionally `PGDT_JWKS_URL` (default `<issuer>/protocol/openid-connect/certs`, reachable through the origin) and `PGDT_JWKS_CA` (a CA file for a dry run behind Caddy's own CA). `PGDT_AUDIT_PATH` is the kept location of the disclosure audit that the member series export (`/v1/export/series`) and the station-list export (`/v1/export/stations`) write to: a path inside the `audit` volume (`/audit/series_export.jsonl`). Unset or not writable, the export answers 503 and delivers nothing. The dataset downloads (`/v1/datasets`, `/v1/export/dataset`) build each dataset's whole-year files once per sealed run under `PGDT_EXPORT_DIR`, the `exports` volume (`/exports`, safe to lose: the files are built again), and read the published dataset definitions the API image carries (`PGDT_DBT_MANIFEST`, set in the image from the bundle build's `dbt parse`); the delivery bound is `dataset_export.max_concurrent` in `governance/policies/disclosure.yaml`.
- It serves `/healthz` with no database work, `/v1/openapi.json`, and `/v1/version`. The origin's `/api/...` reaches it as `/...`: the proxy strips the `/api` prefix, so the app serves `/v1/...`, never `/api/v1/...`.
- It runs as the `api` service: `uvicorn dt.api.main:app` on port 8000 of the stack's network, as a non-root user, healthy when `/healthz` answers. It is published nowhere; the proxy reaches it as `api:8000`. It also needs `PGDT_PUB_DSN_LOG`, the access-log role.

## Run it (the Operator)

`release_up.sh` is the one way a stack is started: `docker compose up` run by hand skips `env_check.py`, and so the bind rule for the proxy and the administration console. The compose defaults are 127.0.0.1 either way.

A stack is two env files: the committed identity (`env/<env>.env`) and the operator's secrets file, made from `env.template`, owner-only and outside the repository. Staging and members share no volume, port or credential; `env_check.py` refuses a file that breaks this. `invite.sh` and the other scripts need `COMPOSE_ENV_FILES=env/<env>.env,<secrets file>` exported, as `release_up.sh` does for itself.

```bash
PGDT_ENV_DIR=<folder of secrets files> ./conf/gateway/release_up.sh <staging|members|drill|lan> up   # checks the env files first (the bind rule of preflight.py, else refused), creates the external volumes once, then compose up
./conf/gateway/invite.sh someone@example.org internal Given Family
./conf/gateway/invite.sh someone@company.example partner Given Family "<the decision: the kind/decision issue or the Lead-session record>"
```

An `authenticated` or `partner` account is access for someone outside the internal audience, which decisions 0033 and 0027 keep with the project lead. So for either audience `invite.sh` requires a **fifth argument naming that decision**,
refuses without it (exit 3, nothing created), and prints it with the result so the Operator's log carries it. It also refuses an address that already has an account (an account is in exactly one audience group; the API should
refuse a token whose account is in more than one). `internal` needs no decision. The script deletes the admin session it cached in the container when it ends.

TLS: `GATEWAY_TLS=internal` (Caddy's own CA, for a dry run on 127.0.0.1) or `GATEWAY_TLS="/certs/<name>.crt /certs/<name>.key"` with `GATEWAY_CERT_DIR` holding the pair. Browsers need https for the PKCE login, so there is no plain-http mode.

## Done-check

```bash
GATEWAY_CHECK_USER=<invited account> GATEWAY_CHECK_PASSWORD=<its password> \
  python conf/gateway/check_gateway.py https://<origin> [--insecure]
```

An account whose one-time password is still pending cannot be used: change it first (the check signs in the way the web application does). It proves: anonymous `/api` is refused; the admin console and master realm are not reachable; the invited account signs in with code + PKCE; a wrong PKCE verifier and the password grant are refused; the token has the API audience, the issuer and one `audience` value; the token passes the proxy to `/api` (a 502 there only means the API is not running).

`tests/unit/test_gateway_config.py` checks what the files say (digests, no published Keycloak port, required bind address, no literal secrets, the realm's invariants, the Caddy routing) and shows each check to fail on its broken variants.

## Open

- **Keycloak's data** is in its own Postgres container (`keycloak-db`, the pinned `postgres:16`), on the external volume `KEYCLOAK_VOLUME`: never `pgdt-db`, never the publication database. This holds in every environment; the embedded file store is for development only and no compose setting selects it.
- Invitation by email needs SMTP, which is not set up: `invite.sh` prints the one-time password for the Operator to hand over.
- The redirect path `/oidc/callback` is the default; the web application may ask for another (one line in the realm file).

## Moving a stack's accounts, and rotating its database password

Before a stack is recreated, its accounts are exported with the realm and imported into the new stack, then checked user by user. The export holds password hashes: it goes to a folder outside the repository and the bundle (the script refuses any other), and stays in the Operator's secrets.

```bash
./conf/gateway/release_up.sh members users-export <folder>      # <folder>/pgdt-realm.json, accounts and credentials included
./conf/gateway/release_up.sh members users-import <folder>      # into the new stack's empty database, then starts Keycloak
./conf/gateway/release_up.sh members users-verify <folder>/pgdt-realm.json    # every account present, same enabled flag, same number of credentials
```

The import replaces the realm's accounts, so a realm that already holds any is refused (exit 3, nothing changed) unless the last argument names a backup export, taken first with `users-export` and kept outside the repository, that holds every one of them: `release_up.sh <env> users-import <folder> <backup export>`.

To rotate Keycloak's database password, put the new value in the secrets file and run `release_up.sh <env> rotate-keycloak-db`: it sets the role's password over standard input and recreates what uses it.
