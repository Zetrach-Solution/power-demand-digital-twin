# Working on this project

Hourly net flow, total demand and PV for 5,968 distribution substations in ten utility areas,
8,760 points each for FY2024, **from public data only**. Code, images, documents and metadata may be
public. Data assets (warehouse and publication-database rows, exports, measured flows, anything under
`proprietary`) do not leave the project before ESI phase 4 ends, but for the encrypted backup archives
of decision 0054 (the project lead, 2026-12-11, recorded on #497:
https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/497#issuecomment-7610186494).

## Before you start

```bash
DT_DB_CONTAINER=pgdt-db python governance/verify.py --handover   # taking over: adds materials, memory, data, branches
DT_DB_CONTAINER=pgdt-db python governance/verify.py              # day to day, about a minute
```

`verify.py` covers the environment, 5 contracts, the unit tests, the published figures and a live engine run.
Contract C27, a unit test, checks that count against the runner: if they disagree, fix the document, not the
contract.
**Everything must be green before you start work**; fix a failure before taking on anything new.

**A git worktree has no `.venv`** (`.gitignore`); `verify.py` stops rather than use another Python.
The lock is the only dependency truth; the package itself is installed editable with `--no-deps`.
Linux (WSL) is the development platform from 2026-12-01; on Windows, `-p` takes `.venv/Scripts/python.exe`:

```bash
uv venv .venv
uv pip install -p .venv/bin/python -r requirements_lock.txt
uv pip install -p .venv/bin/python -e . --no-deps --no-build-isolation
uv sync --frozen --project dbt     # dbt's own locked environment, dbt/.venv: dbt's tests of the contracts (dbt/tests/contracts/) run with it
(cd dbt && .venv/bin/dbt deps)     # dbt's locked packages (dbt/package-lock.yml) into dbt/dbt_packages: every parse or run needs them
.venv/bin/python governance/data_manifest.py --restore-private   # the private data root, untracked: RUNBOOK.md, "Tracking or untracking a data file"
```

**`gh` is never logged in**: GitHub reads and writes go through `governance/as_app.py` as the agents
App, never a personal login.

Reading order: `README.md`, `docs/ARCHITECTURE.md`, `docs/DATA_CONTRACT.md`, `RUNBOOK.md`. Read
`docs/REJECTED.md` before proposing anything, and do not raise an idea it records without new
evidence. Why the rules below exist: `docs/incidents.md`. Moving host: `PORTABILITY.md`.

**Roles.** Read `docs/charter/PROJECT_CHARTER.md` and your role charter first; no prompt widens
either. Every ask of the project lead goes through the Lead session (decision 0028). **Standing
orders bind every role session**: an order in `docs/charter/standing_orders.md` is the project
lead's own word here and supersedes anything earlier that conflicts. Before acting on one,
confirm that every commit to that file came from a merged pull request whose required checks
were green at its merged head (charter §9); if any did not, hold and ask the lead.

**Experiments.** An experiment runs inside the platform, as `docs/EXPERIMENTATION.md` says: a brief
as an issue, a workspace from `python -m dt experiment new`, every variant an MLflow run scored by
the evaluation harness, and a result that reaches main only as a challenger through the registry.

## Disciplines that protect the result

2. **Published figures come only from `docs/key_numbers.json`.** Never type a number into a
   slide, a document, the paper or the map. Generate with `dt/publish/gen_key_numbers.py`.
3. **Run the contracts after touching the data layer**: `governance/check_contracts.py`,
   5 of them, from the estimation input's exclusion of the evaluation set to the mesh allocation. The
   validation firewall is a research rule, not a platform gate (decision 0069).
4. **Look at it.** After changing the map or a document, open it and look.
5. **Derived quantities are computed and recorded, never configured.** `LF_REAL` and
   `PLOAD_SCALE` come from the data on every run, never from a config file or a commit message.
6. **Versions live in tags and changelogs, never in names** (decision 0026): no `_v2`, `_new`
   or `_final`; an experiment has a run id. A claim of improvement names its baseline tag, its
   denominator and the validator's metric, on the release's evaluation set.
7. **Leave the present clean.** Documents, orders, configuration and memory state what is true
   now; history belongs to git. A reversed rule is deleted in the same change, with its flags,
   code paths and explanation. A finished unit of work moves its notes, one-off scripts,
   backups and logs to that folder's `archive/`. Nobody deletes by hand:
   `retention.py` (in the private repository `pgdt-ops`) does.
8. **Ceremony is for one-way doors**: deleting or overwriting data, publishing, money,
   credentials. A reversible internal choice is made by its owner and logged in one line.
9. **Buy before build, by the latest enterprise mainstream practice.** Every issue, brief and pull
   request names the product it adopts (`Product: ...`), or what was searched and why none fits.
   Homegrown platform code (`governance/`, `conf/deploy/`, `orchestration/host/`,
   `orchestration/runners/`, `db/pub/`) only shrinks: the required check refuses growth.

## The station-count ladder

| count | meaning |
|---|---|
| 6,378 | distribution register (`substation_master`, `node_type='haihen'`) |
| 6,270 | stations the engine has an estimate id for (internal; never published) |
| 6,105 | grid crosswalk basis: substations with a service-area polygon (internal) |
| 6,095 | grid roll-up stations with an area-weighted roll-up row (internal) |
| 6,039 | roll-up stations bridged to a register key (of 6,095; internal) |
| **5,968** | **register coverage. This is the published headline** |
| 5,964 | decision layer (`canonical.demand`: what validation and the T1/T2/T3 classes cover) |

The bridge is `validation.station_key_map` (`kind='master'`); the engine-id basis is off by 302
stations, and 6,270 → 5,968 is not a subtraction. Why 5,968 stays is in `docs/DATA_CONTRACT.md`
§2; its §7 has the traps: Kyushu's FY2023 partition, 22 `norm2` key collisions over 45 Kansai
stations, row order, and seasonal corrections that apply only to TEPCO's z2.

## The database

- `DT_DB_CONTAINER` sets the target; development is `pgdt-db`. Code reaches a database through
  `dt/db`. The names the containers carry on the host are host settings, never written here
  (RUNBOOK, "Host settings").
- **PGDT's raw data is open data only.** The paid NDA smart-meter data is not part of PGDT
  (the project lead, 2026-12-10, #728); nothing here reads, loads or guards it.
- **Never `docker compose down -v`.** The data volume holds 73 GB and is slow to restore.
- Never touch `D:\PaperA_workspace`; never write to `..\202607_PowerGridDT_freeze_v65`.
- The map: `RUNBOOK.md`. A new run or season in a shared table: `docs/DATA_CONTRACT.md` §1 first.

## Language

English in every deliverable, whatever the conversation's language; compose, do not translate.
A term enters `docs/GLOSSARY.md` before prose. Material for the professor is composed in
Japanese (decision 0025). The detail is in the glossary's *The language rule*.
