# 0033. Phase 1 starts now: a publication database, a read-only API and identity

- Date: 2026-10-22
- Decided by: project lead
- Status: accepted
- Amends:
  - the roadmap's Tier 3 row "Phase 1, remainder (API, identity, tenancy) — from 2027-01";
  - `docs/PRODUCTIONIZATION_PLAN.md` §2, the row "API: build none until a customer asks".

  Nothing else in either document changes.

## Context

On 2026-10-22 the project lead learned that the grid pages carry their smaller data
(service areas, register rows, area names) inlined into the page at build time. The pages
are generated from the database on every build, and the hourly frames are separate binary
files. But a modern front end cannot read the data as data. Their view, paraphrased: there
is no reason to wait for January 2027. The industry's mainstream stack (a database, an API
and identity) should already be deployed, and modernisation of the system should start now.

The roadmap deferred the API so that it would be built once, after the engine's output
shape settled. The productionization plan deferred it until a customer asked, so that
nobody would maintain an unused contract. Both reasons have lapsed:
- the method is frozen at `estimate-0.6.5`, so the output shape has settled;
- the API has a first consumer: the grid front end in `web/`, which the product engineer
  is building for `grid-0.6.0`.

This is the roadmap's own rule for Phase 1: "the first consumer of the API is our own
frontend".

## Decision

1. **Publication database.** A second PostgreSQL database holds only the tables that
   `metadata.table_catalog` registers as `public` (contract C28), built by the dbt project.
   `proprietary`, `validation` and raw data are physically absent from it. *Done-check:*
   restored onto a second port, its figures equal `docs/key_numbers.json`.
2. **A read-only API** in `dt/api/`, using FastAPI, Pydantic v2, SQLAlchemy 2 and psycopg 3
   (all already in `requirements_lock.txt`).
   - It serves an OpenAPI 3.1 document, and `web/` uses a TypeScript client generated from
     it.
   - Its first endpoints are the view contract of issue [#231](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/231), served as data: service
     areas, register, series, copy, key numbers and frames.
   - The roadmap's endpoints follow: area to stations, station series, hosting capacity,
     version and provenance, and the metric catalogue.
   - It reads only the publication database, through a read-only role.
3. **Identity: Keycloak**, self-hosted, with invitation-only accounts. Logins use OIDC
   Authorization Code with PKCE, and the API validates the token. The roadmap's view that
   Keycloak is overbuilt before a sponsor asks for SSO is set aside. The project lead
   prefers the mainstream tool now, which also keeps enterprise SSO one configuration away.
4. **The disclosure gate runs per request**, in the API's middleware, keyed on the
   audience. Every refusal is written to an access log that lives in the publication
   database, written through an insert-only role. The API never connects to the
   development database, which holds the NDA and validation data. Tenancy exists as a seam
   only: schemas and row-level security, with no tenant features.
5. **One origin.** A Caddy reverse proxy serves `/` (the web application), `/api` and
   `/auth`, under Docker Compose on this host. It binds to the tailnet only. The Keycloak
   admin console is not routed through `/auth`, and both images are pinned by digest.
6. **Who builds what.**
   - The platform engineer builds the publication database, the API and the disclosure
     middleware.
   - The control plane builds the dbt models behind the publication database, and the
     identity and proxy configuration in `conf/gateway/`.
   - The product engineer consumes the API in `web/`.
   - The operator deploys and runs the services under the release sequence.
7. **Downloads.** The project lead approved pulling the official Keycloak and Caddy
   container images. Both are open source and free. Any other new image or Python package
   is asked for separately.

## Unchanged

- Decision 0030's scope. 0030 opens the release pages that port 8765 serves, read-only, to
  the IIS internal network, and explicitly not the development preview (8767) or the data
  console (8766). That listener and its firewall rule are unchanged by this record.
  - When grid-0.6.0 moves behind the gateway, IIS access to it is a separate change, and it
    must meet 0030's conditions.
  - Logging in adds a control. It does not widen who may see what.
- The restricted zone of 0019: validation truth, the NDA smart-meter data and the licensed
  Zenrin data never reach the publication database, the API or a page. C12, C13 and C28
  apply.
- Sponsor access remains the project lead's separate decision, on terms and consent rather
  than technology.
- Spend stays at zero.

## Consequences

- Issue [#231](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/231) becomes the API's first endpoints rather than a set of exported files. The
  existing pages stay as they are until `grid-0.6.0` replaces them.
- The product engineer's charter line "the API and identity layer that Stage 3 adds" is
  read as "the front end's use of them". The API itself is the platform engineer's, as
  item 6 says.
- Topic issue: [#232](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/232).
