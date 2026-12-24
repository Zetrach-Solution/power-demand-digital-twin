# Components: the back end

The C4 components of the API (`dt/api`) and of the batch compute that fills the two databases (`dt/ingest`, `dt/engine`, `dt/publish`, `db/pub`), one level below the containers of [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md) section 1. Every component names the files it is drawn from. A pull request that adds, removes or renames one of these components updates this page in the same pull request.

## The API

GET and HEAD only. The disclosure middleware runs on every request before and after the handler (`dt/api/app.py`); the audience comes from the verified token only (`dt/api/tokens.py`, `dt/api/audience.py`); each feature router in `dt/api/routes/` declares its grain, and the application refuses to start if one does not.

| Component | Files under `dt/api/` | What it does |
|---|---|---|
| **Entrypoint** | `main.py` | `build_app`: settings from the environment, built on first use; creates the middleware. Run as `uvicorn dt.api.main:app` |
| **Disclosure middleware** | `app.py`, `disclose.py` | GET and HEAD only; headroom kind allow-list; member body stripped at every depth; every request logged as `pub_log_w` into `metadata.access_log`, fail closed; dispatches to the routes |
| **Token verifier and audience** | `tokens.py`, `audience.py` | RS256; `iss`, `exp`, `aud = pgdt-api`; keys by `kid` from the JWKS of realm pgdt in Keycloak; claim audience: internal, authenticated, partner |
| **Reference routes** | `routes/meta.py`, `routes/catalogue.py` | `/healthz`, `/v1/copy`, `/v1/key-numbers`, `/v1/version`, `/v1/files`, `/v1/register-sources`, `/v1/stations`, `/v1/bundle`, `/v1/findings/opening` |
| **Series and map routes** | `routes/stations.py`, `frames.py`, `areas.py`, `service_areas.py`, `lens.py` | `/v1/stations/{key}/series`, `typical`, `duration`; `/v1/frames`, `/v1/areas/frame`, `/v1/aggregate`, `/v1/service-areas`, `/v1/lens/{lens}` |
| **Headroom and export routes** | `routes/headroom.py`, `exports.py` | `/v1/headroom/map`, `/export`, `/v1/stations/{key}/headroom`; `/v1/export/series`, `/v1/export/stations`; each delivery recorded by the disclosure audit |
| **Check routes** | `routes/checks.py` | `/v1/checks`: what each check said and when, from `metadata.check_result` |
| **Scenario routes** | `routes/scenarios.py` | `/v1/scenarios/runs/{run_id}`: the status of one of the caller's organisation's scenario runs; the write path (POST) is a later slice |
| **Store** | `store.py` | PubStore; `pg_query` checks `current_user`; reads `pgdt_pub` as `pub_api_ro` (member view) or `pub_api_internal` (internal view); `ScenarioRuns` reads `scenario.scenario_run` as `pub_scenario_w` under row-level security; `pg_access_log` |
| **Disclosure audit** | `dt/disclosure` | One line per export delivered, into the audit volume (`PGDT_AUDIT_PATH`) |

The gateway (Caddy) serves one origin (`/`, `/api`, `/auth`, `/basemap`); it strips `/api` and refuses a request with no bearer token, except `GET /api/v1/copy` and `/key-numbers`; it forwards `/v1/*` with the token to the middleware. Each feature router declares its grain, and `check_routes` runs at start.

**The read deadline** (ASVS 5.0 V15.1.3, V15.2.2, V16.5.2). Every connection of the read pool (`store.pg_query`) sets PostgreSQL's `statement_timeout` to `READ_STATEMENT_TIMEOUT_MS`, below the web page's `SLOW_START_MS` (`web/src/lib/useSlowStart.ts`), so a read held by a lock or a slow plan gives its worker thread back before the page offers Retry. A read the database cancels (SQLSTATE 57014) or a database that cannot be reached is raised as `StoreUnavailable`, and the middleware answers it `503 unavailable` with `Retry-After: RETRY_AFTER_SECONDS`, refusal `store-unavailable`; any other error stays the generic 500. The file routes (`FILE_ROUTE`: every path under `/v1/export/`, `/v1/headroom/export` and a scenario run's two exports) and the background builds of the aggregates and the dataset files read without the bound: each of their statements runs in its own transaction with `set_config('statement_timeout', '0', true)`, carried by the context variable `UNBOUNDED_READ`, so a pooled connection never keeps another call's setting. The access log and the scenario writer keep their own timeouts.

### Adding a read-only route and its view

A brief that adds a route says "use the scaffold" and means these steps, never a script: a new route is a few lines in a feature router, and two tests name what is still missing.

1. **The contract.** Add the path to `dt/api/openapi.yaml` with an `operationId`, a `summary`, a `description` and its 200 schema; then `npm run gen:api` in `web/`.
2. **The route.** In the feature router of `dt/api/routes/` it belongs to (a new module only for a new feature, added to `create_app` in its order):
   `@router.get("/v1/x", **api.route("area_hourly", ["pub.x"]))`. The grain is one of the disclosure rules' grains, and the reads name every table of `pub` or `metadata` the handler reads
   for the member view. What the internal view reads beyond it is `internal_reads=[...]` (schema `pub_internal` only; served as `x-reads-internal`, which the
   member view of `/v1/openapi.json` drops), and a generated file of the repository read in place of a table is `files=[...]` (`x-reads-files`).
   The handler reads through the store, answers a refused parameter with `MEMBER_REFUSED`, and leaves the member view to the middleware.
   Then `python dbt/catalogue_facts.py --write` rewrites the route's dbt exposure from those reads (`dbt/models/exposures.yml`); a table of the
   reads that dbt does not declare leaves the route out, named in a comment, until the table is declared.
3. **The route's tests.** A `tests/unit/test_api_<feature>.py` that calls it for both audiences (`test_api_disclosure.call`), a case in `answers()` of
   `test_api_contract_agreement.py`, and the route table snapshot rewritten by running `test_api_route_snapshot.py` as a script.
4. **The view.** A `GridData` method in `web/src/data/types.ts`, built in `api.ts` (the client), `fixture.ts` (synthetic data) and `mockApi.ts` (the contract mock), a hook in
   `hooks.ts`, and a page in `web/src/pages/` with its `<Name>.test.tsx` beside it, registered in `App.tsx` (and `modules.ts` for a rail entry).
   Then `python dbt/catalogue_facts.py --write` rewrites the page's dbt exposure (`dbt/models/page_exposures.yml`) from the routes its code calls;
   a page that calls a route with no exposure is left out, named in a comment. The page reaches the data through `gridData.<method>` or a hook, never another way.
5. **The copy rows.** The page's words are rows of `docs/product/copy/<stem>.md` in both languages; once they are on main, the pin in `web/scripts/strings-from-docs.mjs` moves to that commit and `npm run gen:copy` refreshes `strings.served.ts`.

`tests/unit/test_api_contract.py` holds every route to steps 1 and 2, and `web/src/pages/conventions.test.ts` every client read and page to step 4. The routes and pages
written before the convention are each test's `KNOWN_GAPS`, which may only shrink.

## Ingest, the engine and the publication pipeline

Warehouse to publication, in one direction. The publish planners select what may be published and write files; only the loaders in `db/pub/` write to `pgdt_pub`, a run at a time, and a run is served only once it is sealed. The validator reads truth to score and is never imported by the engine.

| Component | Files | What it does |
|---|---|---|
| **Ingest** | `dt/ingest/fetch_*`, `ingest_*` | Downloads public files, parses and loads them into `public_data` |
| **Foundation and training** | `dt/foundation`, `dt/training` | Mesh, PV, roster and the canonical inputs, into `canonical`; the fit step learns the engine's parameters |
| **Engine** | `dt/engine`: `registry.py`, `interface.py`, `estimate/national_estimate.py`, `v6_5/engine.py`; `conf/model/engines/*.yaml` | Reads inputs from `pgdt-db`; hourly estimates, one area at a time |
| **Persist** | `pipelines/persist_stage2_fy2024.py` | Writes `estimated_demand`, one run per area; opens each area's run as an MLflow run through `dt/registry/tracking.py` before it writes |
| **Run tracking** | `dt/registry/tracking.py` | every estimate run is an MLflow run (decision 0082) |
| **Area champions** | `dt/registry/runs.py` | the champion by promote, until the champions move to MLflow aliases |
| **Validator** | `dt/validate` | Reads estimates and truth to score; never imported by the engine |
| **Publish planners** | `dt/publish`: `hourly_export`, `station_roster`, `station_series`, `headroom`, `lens`, `findings`, `product_text`, `gen_key_numbers` | Read the champion run; select what may be published; write the export folder (`.f16` series) and `docs/key_numbers.json`; no database writes |
| **Publication loaders** | `db/pub/load_*.py`, on the shared library `apply_pub.py` | Read the export folder; insert a run into `pgdt_pub`, run-keyed, with `ALLOW_DB_WRITE` |
| **Seal and snapshot** | `db/pub/seal_run.py`, `make_snapshot.py` | Seal the run and read it back; make the snapshot |
| **Release bundle** | `conf/deploy/build_bundle.py` | Images plus the snapshot, written to `D:\pgdt_release\TAG` |

