# 0051. Build once per merge and promote the same digest: dev, staging and prod

- Date: 2026-11-25
- Decided by: the Lead, under SO-10 A and B (staging deploys itself; the Lead promotes to the members' site) and the project lead's rulings of 2026-11-25 (Linux first, a later AWS move, zero spend). Each slice that opens a one-way door (a credential, a database write that deletes or overwrites, a copy of the databases) waits for the project lead's GO by hash, as SO-10 B keeps it
- Status: proposed (accepted when the pull request that carries it merges); amended by 0073 (slice 4's job runs on the target's own account, a read-only deploy key on a service account, S6 closed for pgdt-svc)

## Context

Read from the repository on 2026-11-25 (main at `1321d2d1`), beside the operator's release bundle of `grid-0.6.0`:

| Environment | What runs today | Where it is defined |
|---|---|---|
| **dev** | a git worktree per change, the host `.venv`, CI on pull requests (`gates.yml`, `guard_diff.yml`, `full_suite.yml`, `reviewer.yml`, `e2e.yml`, `supply_chain.yml`) | `.github/workflows/` |
| **staging** (127.0.0.1:18443) | the gateway instance `pgdt_gateway_dryrun`; after each merge that touches the web build, `staging.yml` builds the web app **again** from the merged commit and swaps it into the folder the staging Caddy mounts; `/api` goes to the host process `api_demo` on :8010 | `.github/workflows/staging.yml`, `conf/deploy/staging_web.py`; the gateway's compose files are copies outside the repository |
| **prod** (the members' site: its address on the IIS network, port 8443) | the stack `pgdt_gateway_lan`; since 2026-11-25 the release images `pgdt-api:grid-0.6.0` and `pgdt-web:grid-0.6.0`, built by hand on the host (`conf/deploy/build_bundle.py`), referred to by a tag that a rebuild can move | committed: `conf/gateway/compose.lan.yaml` and `env/lan.env`; what runs was started from an operator folder and a scratch copy of `conf/gateway/`, outside the repository |
| **data** | dev, staging and prod read the same `pgdt_pub`; dev and the estimate pipelines write the same warehouse, `pgdt-db` | `docker-compose.yml` |

Promotion is a record today: `.github/workflows/promote.yml` and `conf/deploy/promote.py` (in this repository) check the tag and the commit, record a GitHub Deployment in the environment `production`, and print the host steps; the deploy itself is done by hand, and `rollback` records a redeploy of the previous tag. There is no image registry. Migrations are versioned with a sha256 ledger (`db/apply_migrations.py`, `db/pub/apply_pub.py`) but applied by hand.

Three gaps follow. **Staging does not run what prod runs**: it rebuilds the web app from source and serves the API from the host `.venv`, so SO-10 B's "the image already walked on 18443" is not literally true. **A tag is not an identity**: `pgdt-api:grid-0.6.0` names whatever was last built under that name. **The prod definition is not in Git**: what serves the members is a copy nobody reviews.

## Decision

1. **Build once.** Each merge to `main` builds `pgdt-api` and `pgdt-web` once. The image is named by its content digest (`sha256:...`) from then on. Staging and prod run that digest; nothing is rebuilt for a later environment, and a release tag is a name for a digest, never a new build.
2. **One definition, in Git.** Every environment is started from a checkout of the repository: the same compose file, its committed identity file (`conf/gateway/env/<env>.env`), and the operator's secrets file outside the repository. Prod is deployed from a checkout of the release tag. Configuration comes only from the environment; the images hold no environment-specific value.
3. **Continuous delivery, not continuous deployment, to prod.** Staging deploys each digest with no GO. Prod gets a digest only through the gated job of `promote.yml` (the environment `production`), after the walk on 18443. Who approves does not change: the Lead's promotion after the walk (SO-10 B) and the reviewer the `production` environment names in the repository settings.
4. **Rollback is a redeploy of the previous digest**, read from the production records, never rebuilt and never typed.
5. **Schema changes go forward only.** Migrations stay versioned in the sha256 ledger; the pipeline applies them, expand only, before the new images start. A step that drops, renames or rewrites stays a separate migration with the project lead's GO by hash.
6. **Dev and prod data separation is a later step**, with its cost stated below, not part of this record's slices 1 to 7.

### Why prod gets a gate and staging does not

The members' site serves signed-in members outside the project, and what a release changes is what they see. Publishing is a one-way door (CLAUDE.md, discipline 8): a wrong disclosure cannot be called back once read. There is one host and one prod stack, so there is no canary and no traffic split: a release reaches every member at once. The database is shared, so a bad release cannot be held apart by its data. And RUNBOOK "Service levels" stops promotions while an error budget is spent, which needs a point where a promotion can be held. Staging has none of these properties, so it keeps deploying itself (SO-10 A).

### The slices, in order; each is shippable alone

| # | Slice | What changes, in terms someone can check | Industry standard | Door |
|---|---|---|---|---|
| 1 | **Prod from Git at a pinned tag** (d) | The members' site is started only from a checkout of the release tag: `release_up.sh lan up` with `compose.lan.yaml` and `env/lan.env`. The outside copies are compared with the committed files once; a difference goes into the repository by pull request, and the copies are retired. The RUNBOOK and `promote.py` deploy steps name the `lan` identity (they name `members` today, which is not the stack that serves 8443) | GitOps principles 1 and 2 (OpenGitOps: declarative, versioned and immutable). Principles 3 and 4, a pull agent that reconciles (Argo CD, Flux), are not adopted: they assume Kubernetes, which one host with Compose does not run (`docs/PRODUCTIONIZATION_PLAN.md` §2) | two-way |
| 2 | **Build once per merge** (a) | A workflow on push to `main` (never on a pull request, so no pull request reaches a runner with Docker) cuts the published dataset definitions the API image carries (`dbt parse` of the commit, as `build_bundle.py` does since [Zetrach-Solution/power-grid-dt-history#1826](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1826)), builds `pgdt-api` and `pgdt-web` on the runner that holds the staging deploy today (`deploy-staging`, moving to `deploy`), labels them with the commit (`org.opencontainers.image.revision`, `.source`), and records each digest in its summary and on the staging deployment record. `PGDT_IMAGE_TAG` becomes a digest pin; `build_bundle.py` saves the recorded digests instead of building. `pgdt-pubdb` is built only when `db/Dockerfile` changes. Until slice 7 the digest lives in the host's own image store; `orchestration/retention.py` keeps every recorded digest | Build once, deploy many (Humble and Farley, *Continuous Delivery*: build the binaries only once); twelve-factor V, build, release, run | two-way |
| 3 | **Staging runs the release images** (c) | Staging is the committed `staging` identity started on the same compose file as prod, at the digest of slice 2, on every merge. `pgdt_gateway_dryrun`, the folder swap of `staging_web.py` and `api_demo` (task `PGDT_Svc_ApiDemo`) retire. A value that differs between environments comes from the identity or the secrets file; a build argument that names an environment is refused | Twelve-factor III (config in the environment) and X (dev/prod parity) | two-way |
| 4 | **The gated deploy to prod** (f) | After approval, a job in the environment `production` on the `deploy` runner checks out the tag, starts `lan` at the digest staging served, runs the availability probe, and records `finish`. The Lead's hand steps go | Continuous delivery with a manual approval gate (GitHub environments with required reviewers) | **GO by hash**: the `deploy` runner's account gets read access to the prod secrets file |
| 5 | **Rollback by digest** (g) | Each production record carries its digests; `rollback` redeploys the previous successful digest through the slice 4 job, with no build. Time to restore is measured by `conf/deploy/dora.py` | Redeploy the last known good artifact. Blue/green (two prod stacks, the switch at the proxy) is named and not taken: one host, one bind on 8443, one Keycloak store. Revisit on AWS, where two target groups behind a load balancer make it cheap | two-way |
| 6 | **Migrations applied by the pipeline** (e) | The staging deploy job runs `apply_pub.py --verify` and then `--apply` before it starts the new images. Because staging and prod share `pgdt_pub`, a migration is applied once, at staging, and must be expand only (a new table, a nullable column, a view), so the image prod still runs keeps working. A lint refuses a pipeline migration that drops, renames, retypes or updates rows; such a step is a later migration, after prod runs an image that no longer reads the old shape. The warehouse database (`apply_migrations.py`) follows the same rule once its writers are pipeline jobs | Versioned migrations with a checksum ledger (Flyway's model, which the ledger already follows); expand and contract (parallel change) | **GO by hash**: the job's database role; a contract migration stays a GO by hash each time |
| 7 | **A registry: GHCR** (b) | The build job pushes to `ghcr.io` with the job's `GITHUB_TOKEN` (`packages: write`); the staging and prod jobs pull by digest with their own job token (`packages: read`). No registry credential is kept on the host. The packages are public (the decision log, 2026-12-11; the project lead's GO, recorded on #497: https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/497#issuecomment-7610186494). They hold the images only: the code, the published `docs/key_numbers.json`, the published dataset definitions cut from the dbt project, the product copy, public base images and public glyph fonts; never a snapshot, a secrets file or members' content. Retention keeps every digest a production record names, plus the newest builds | An OCI registry, artifacts addressed by digest | **GO by hash**: a new package store on the account |
| 8 | **Dev and prod data apart** (h), later | 8a: prod gets its own `pgdt_pub`, restored from the sealed snapshot of the release (`conf/gateway/compose.yaml` already has `pub-db` and `pub-restore`), so a dev publish cannot reach members and a data release is promoted like code. 8b: a prod warehouse apart from dev's | Twelve-factor X (dev/prod parity) with isolated environments | **GO by hash**: copies of the databases |

**Why the registry comes seventh.** On one host the local image store already gives staging and prod the same digest, so slices 2 to 6 need no registry. The registry earns its place at the second host (the AWS move) and as an off-host copy of the images, and its quota is the one open question (below). Building the order around the open question would hold up four slices that do not need it.

**The cost of slice 8.** 8a: a second `pgdt_pub` on the host (disk for one sealed run, which `docs/PRODUCTIONIZATION_PLAN.md` puts at a few GB for the published subset; to be measured), a restore per data release (the restore drill's time), another PostgreSQL in the 48 GB WSL2 VM, and a data release that becomes a promotion with its own walk. 8b: a second copy of the warehouse (about 73 GB), a refresh job, every tool's connection string, and the agents' write rights split in two; on one host that is disk and restore time, and on AWS a second managed database, which is spend the zero-spend ruling does not allow before the AWS decision. 8a is the step worth taking first; 8b is not scheduled.

### GHCR: what was verified and what remains

Verified on 2026-11-25 from GitHub's documentation (*About billing for GitHub Packages*; *Working with the Container registry*):

- "Container image storage and bandwidth for the Container registry is currently free", with at least one month's notice of a change.
- For GitHub Packages in general, private packages include 500 MB of storage and 1 GB of transfer a month on GitHub Free, 2 GB and 10 GB on Pro and Team; the storage is shared with Actions artifacts. Without a payment method on file, usage is blocked at the quota, so it cannot turn into spend.
- A download by a workflow with `GITHUB_TOKEN` is free and does not count against the quota, on self-hosted runners too. A newly published package is private. `GITHUB_TOKEN` publishes packages associated with the workflow's repository, and a pull by `@sha256:` digest is supported. One layer may be at most 10 GB.

Measured: the `docker save` archives of the `grid-0.6.0` bundle are 105 MB (`pgdt-api`), 47 MB (`pgdt-web`) and 213 MB (`pgdt-pubdb`), uncompressed.

Not verified, to check before slice 7: the owner account's plan and whether a payment method is on file (an account setting, not read by agents); the compressed size actually pushed per merge, which only a first push shows, and so how many digests retention can keep if the free policy ends (on GitHub Free, 500 MB would hold only a few release pairs); the current use of the shared quota by Actions artifacts; that the first package is created private and linked to the repository; and that the policy is still "currently free" on the day slice 7 starts. While it is free the quota does not bind; if it ends, the block at quota stops a deploy rather than charging, and retention is the lever.

## Mainstream equivalent

- **Build once, deploy many**: one artifact per commit, promoted unchanged (*Continuous Delivery*, Humble and Farley; twelve-factor V).
- **GitOps**: the deployed state is declared and versioned in Git (OpenGitOps principles 1 and 2); the pull reconciler is not adopted on a host without Kubernetes.
- **Twelve-factor app**: config in the environment (III), build, release, run kept apart (V), dev/prod parity (X).
- **Continuous delivery with a manual gate**: GitHub environments with required reviewers. Continuous deployment to prod is not used, for the reasons above.
- **Rollback**: redeploy the previous digest; blue/green named and deferred to AWS.
- **Migrations**: versioned, checksummed migrations (Flyway's model) with expand and contract.
- **Registry**: GHCR, an OCI registry, chosen because the repository and its workflows are already on GitHub and the job token authenticates to it, so no new credential or vendor is added.

## Consequences

- Staging and prod run the same bytes; "the build walked on 18443" means the digest that goes to 8443.
- A release tag names a digest; `build_bundle.py` packages recorded digests and stops building.
- The Lead's hand steps for a prod deploy end at slice 4; the approval does not.
- Every schema change on a shared database is expand only until slice 8a separates prod's data.
- Rules out: a rebuild for prod; a prod compose file outside Git; continuous deployment to prod; an image referred to by tag alone; a standing registry credential on the host.
- Slices 4, 6, 7 and 8 open one-way doors and wait for the project lead's GO by hash; slices 1, 2, 3 and 5 are two-way and start without one.
- The view `docs/architecture/diagrams/c4_environments_and_promotion` draws this record; it changes in the pull request of each slice.

## Decision log

- 2026-12-11, project lead (via the Lead session): the GHCR packages pgdt-api and pgdt-web are public; images carry code and metadata only, never data assets (the project lead's GO, recorded on #497: https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/497#issuecomment-7610186494).
- 2026-12-11, project lead: GO by hash for slice 7 at `91c7bb2bdae9363ab484ad76d6e4a266b3345fa5` (the publish job, public packages, and CLAUDE.md's publication rule), recorded on #497: https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/497#issuecomment-7610902288 . The commit after that hash records this line and changes nothing else.

## Evidence

- Repository read on 2026-11-25 at `1321d2d1`: `.github/workflows/staging.yml`, `promote.yml`; `conf/deploy/staging_web.py`, `promote.py`, `build_bundle.py`, `api.Dockerfile`; `conf/gateway/compose.lan.yaml`, `env/*.env`, `release_up.sh`, `Dockerfile.web`; `db/apply_migrations.py`, `db/pub/apply_pub.py`; RUNBOOK "Staging deploys itself", "Promoting to the members' site", "Building a release bundle", "Service levels"; `docs/architecture/deployment.md`.
- The bundle archive sizes: `D:/pgdt_release/grid-0.6.0/images`, listed on 2026-11-25.
- GitHub documentation read on 2026-11-25: docs.github.com, *About billing for GitHub Packages* and *Working with the Container registry*.
- SO-10 (`docs/charter/standing_orders.md`); decision 0026 (versions in tags); [#343](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/343) (the promotion record); [Zetrach-Solution/power-grid-dt-history#1649](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1649) (the release bundle); [Zetrach-Solution/power-grid-dt-history#1809](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1809) (no Docker on a runner a pull request reaches).
