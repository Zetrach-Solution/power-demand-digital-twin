# Power Demand Digital Twin (PDDT)

An outside-in planning digital twin of Japan's distribution substations. It gives
hourly baselines of net flow, total demand and PV for every distribution substation
in all ten utility areas, and scenario screening against them: how much added load
or added generation each substation could take (indicative headroom). It is built
for buyers who have no access to a utility's network model, from public data only.
How to read a What-if run's KPIs: [docs/product/guides/what-if-results.md](docs/product/guides/what-if-results.md).

The published estimate covers FY2024, hour by hour, for the register's substations;
the count is `docs/key_numbers.json` `stations.headline`. Outside the calibration
area it reads no ground truth and no examiner statistic. Its model card
(`docs/MODEL_CARD.md`) names its training inputs, its intended and out-of-scope
uses, and its evaluation set, the measured data.

## What this is, and what it is not

It **is** a reconstruction of what happened in FY2024, checked against evidence it
never saw. Substations with station-level measured truth
(`docs/key_numbers.json` `valid_tiers.T1_measured`) score the published result.

Its headroom is a screening bound, not a connection decision: it covers the
substation's own thermal capacity only (`docs/GLOSSARY.md`, indicative headroom).

The published engine is **not** a forecast, and not yet a scenario engine. There is
no `simulate` here. Forecast and scenario engines are planned (issue
[#249](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/249)). They will register as their own engine classes (F and W) with their own
model card and evaluation set, because inferring the present from observations and
projecting a consequence from an assumption are different kinds of claim, and every
figure says which engine produced it.

## Start here

```bash
# taking this over from someone: the same, plus materials, memory, data and branches
DT_DB_CONTAINER=pgdt-db python governance/verify.py --handover

# day to day: environment, contracts, published numbers, engine
DT_DB_CONTAINER=pgdt-db python governance/verify.py        # ~1 min
```

Everything must pass before you start work. If something fails, fix that first.

A git worktree has no `.venv` (it is the first line of `.gitignore`). `verify.py`
stops and says so rather than silently falling back to another Python:

```bash
uv venv .venv
uv pip install -p .venv/Scripts/python.exe -r requirements_lock.txt
uv pip install -p .venv/Scripts/python.exe -e . --no-deps --no-build-isolation
```

The lock is the only dependency truth; the package itself is installed editable with
`--no-deps`, so `pyproject.toml` adds no dependency of its own.

## Reading order

1. `CLAUDE.md` — the disciplines. Read before proposing anything.
2. `docs/ARCHITECTURE.md` — three layers, what Docker and PostgreSQL each do
3. `docs/DATA_CONTRACT.md` — the rules the numbers obey
4. `docs/REJECTED.md` — what was tried and failed, with reasons. **Read it before
   suggesting an improvement**; several obvious ideas are in there with the
   evidence that sank them.
5. `RUNBOOK.md` — running the pipeline, and recovering when it goes wrong
6. `PORTABILITY.md` — moving to another host or database

## Layout

```
dt/            the computation kernel — the only package meant to be imported
  core/        pure functions (naming, purification, bands, disclosure rules)
  db/          the only place that reaches the database
  ingest/      fetching public data and loading it
  foundation/  roster, mesh allocation, topology, PV siting  <- the twin asset
  training/    the fit step: learning the engine's parameters from the calibration area
  engine/estimate/v6_5/   the published engine
  validate/    checking against evidence the engine never saw
  registry/    provenance: what went in, what was derived, what came out
  disclosure/  whether a slice may be handed to a given audience
  publish/     projecting onto the published contract

pipelines/     entry points: estimate, project, validate, build maps
governance/    contracts, acceptance checks, policies, debt ledgers
contracts/     the external promise: schemas, examples, compatibility rules
conf/          model (enters the fingerprint) / run / deploy
artifacts/     results of record, the golden reference, calibration constants
db/            schema migrations and performance rules
tests/         unit, contract, regression
```

## Commands

```bash
make verify        # full health check
make contracts     # invariants only
make golden        # prove the numbers have not moved
make tests         # unit and contract tests
make reproduce RUN=stage2_pvaware_fy2024_tepco
```

## Status

Each row names where its value is generated. The one count typed here, the contracts,
is held to the runner by contract C27, a unit test.

| | value, or where it is generated |
|---|---|
| contracts | 5 |
| tests | `make tests` reports the count of the run |
| substations (published headline) | `docs/key_numbers.json` `stations.headline` |
| substations with station-level measured validation | `docs/key_numbers.json` `valid_tiers.T1_measured` |
| areas inside the physical band | `docs/key_numbers.json` `capture_fy2024.in_band_102_108` |
| estimate release | the newest `estimate-X.Y.Z` tag; the stored estimate is described in `docs/changelog/estimate.md` (decision 0026) |

One debt is tracked in the open, and contract C21 (a dbt test and a unit test) stops it from growing:

- `governance/provenance_debt.txt` — published runs whose code is not in this
  repository. Ten of them, the v5R delivery product. Regenerating would move
  published numbers, so it is a decision, not a cleanup.

## Where the numbers live

`lab_data.estimated_demand` in PostgreSQL is the single source of truth;
`canonical.*` is its projection. Everything published outside — slides, documents,
reports, the map — takes its figures from `docs/key_numbers.json` and nowhere
else. Typing a number by hand is how a project ends up with three versions of it.

## Licence

The code is source-available under the PolyForm Shield License 1.0.0 (`LICENSE`;
decision 0057). Anyone may use, change and share it for any purpose except providing
a product that competes with it or with a product the licensor, Zhong Zhihua,
provides using it. A licence for other uses, a competing product among them, may be
agreed with the licensor: the contact is in `NOTICE`. If the public repository goes
ten years without a commit, the software is also licensed under Apache-2.0 (`NOTICE`).
It is not open source in the OSI sense. `NOTICE` also names the third-party code the
repository still holds, each under its own licence. The data stay private and are not
released under any licence.

Contributions from outside the project are accepted only under the contributor
licence agreement in `CONTRIBUTING.md`, accepted by a sign-off on every commit, so
that the licensor can license the whole code base on other terms. That agreement is
a draft for the project lead's review and not yet in force; until it is approved,
outside contributions are not accepted.

The three lock files are `requirements_lock.txt`, `dbt/uv.lock` and
`web/package-lock.json`. GitHub's dependency graph lists the three lock files as
manifests (checked 2026-12-09), so dependency review judges the packages a pull
request adds or changes in them. A licence outside its allow list fails a pull
request unless the workflow (`.github/workflows/supply_chain.yml`) names the package
as a reviewed exception, and so does a known vulnerability of high severity or above.

## History

Migrated from `202606_TEPCO_LT` on 2026-07-28, keeping only what the standard
version needs. That workspace still exists as an archive; its git history is where
the provenance of pre-migration decisions lives. Read it, do not run it.

The flat 106-module directory that migration produced was restructured into the
layout above on 2026-08-01, in numbered phases, each one required to reproduce
`artifacts/golden/fy2024.json` exactly.
