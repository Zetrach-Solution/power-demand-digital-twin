# Database client on psycopg 3: measurement and slices (design note)

Platform, 2026-12-15. For issue #345 ("db layer: dt/db/client.py shells out to psql and parses text; non-test files build SQL by f-string"), concern
`sql_access` of `docs/architecture/model.yaml` (canonical: `dt/db/`). The issue asks for a plan before code. This note measures where the
repository stands, orders the remaining work by risk, and says how each slice proves that `docs/key_numbers.json` does not move. Slice 1 ships
with this note; the later slices wait until the Lead has read it. The note moves to `docs/proposals/archive/` when the last slice merges:
the S608 lines of `[tool.ruff.lint.per-file-ignores]` in `pyproject.toml` are gone and the docker route no longer runs psql.

## Where #345 stands

The issue's evidence was counted on 2026-11-24. Since then, on `main`:

- Every shape of `dt/db` (`text`, `rows`, `frame`, `execute`) takes `params=` (a sequence for `%s`, a mapping for `%(name)s`), bound by
  psycopg's client-side binding (`psycopg.sql.Literal`), and accepts a `psycopg.sql` composition. `dt.db.bind()` gives the bound statement as
  text for the tools that still run psql themselves (`db/pub/apply_pub.psql`).
- On the DSN route (`DT_DSN`, or a role of `DSN_FILE_ROLES`), `text`, `rows` and `frame` run through the driver (`psycopg.pq`, libpq) with no
  psql client. The answer is laid out as `psql -tA` prints it (`_render`), so a caller gets the same text on both routes.
- ruff's S608 holds the repository: a file that builds SQL by string formatting is on the per-file-ignores list in `pyproject.toml`, and a file
  leaves the list in the pull request that converts it. The pre-commit hook `psql-shell-out` holds psql shell-outs the same way.

What is left inside `dt/db/client.py`:

| Function | DSN route | Docker route | After slice 1 |
|---|---|---|---|
| `text`, `rows`, `frame`, `execute` | driver | psql in the container | unchanged |
| `copy_from_csv` | `psycopg.connect`, returned `""`, raised psycopg exceptions | psql in the container, returns `COPY n`, stops through `_fail` | driver at the libpq level, returns `COPY n`, stops through `_fail`: the same contract on both routes |
| `psql` | the local psql client | psql in the container | unchanged, and stays psql (below) |

**`psql()` stays the psql client by contract.** Its callers pass psql's own argument lists and scripts: `-v ON_ERROR_STOP=1` (53 places in
`dt/`, `governance/` and `pipelines/`), `-F` separators (22), `-f` files (5), `-1` (3), and meta-commands that only psql understands (`\copy ...
FROM pstdin` in `pipelines/persist_stage2_fy2024.py` and `dt/ingest/ingest_kansai_official_roster.py`, `\set` in
`dt/foundation/build_mesh_allocation_v2.py`). The driver cannot reproduce these. A caller leaves `psql()` by moving to a shape, one file at a
time (slice 7), never by `psql()` changing underneath it.

**The docker route stays psql until a credential decision.** The login roles of `db/migrate_018_agent_roles.sql` (`pgdt_platform`,
`pgdt_estimation`) have no password, so nothing outside the container can connect as them. Giving them a way in, for example a DSN file with a
pgpass entry per role as `pgdt_ci_ro` and `pgdt_engine` already have, is a credential decision for the project lead (slice 7).

## Measured today

Base: `origin/main` at `3d114cf32`. Scope: tracked `*.py` outside `tests/` and any `archive/` folder (290 files). The generators that emit DDL
text (`db/generate_migrate_*.py`, `db/pub/generate_pub_003.py`) are out of scope.

### How it was measured

- **Statements built by string interpolation**: `ruff check --isolated --select S608 --exclude tests,archive,output,.venv --output-format json .`
  `--isolated` drops the per-file-ignores, so every listed file reports; a line marked `# noqa: S608 (...)` (15 lines, identifiers picked from a
  fixed table of their module, reviewed) stays out. The files that report are exactly the 85 files on the S608 list. A statement is a distinct
  (file, line) that ruff flags.
- **Class of each interpolation**: a one-off pass over the AST of each flagged expression (f-string, `.format`, `%` or `+`), reading the SQL
  text just before the placeholder:

  | Class | Rule | Converted with |
  |---|---|---|
  | value, quoted by hand | inside a single-quoted SQL literal | `params=` |
  | value, quoted by a helper | passed through the run registry's `lit()` or an ingest `_q()` | `params=`; the helper is deleted |
  | value, bare | after a comparison, `LIMIT`, in a `VALUES` position, or an `int()`/`len()` | `params=` |
  | value list | right after `IN (`, joined by hand | `= ANY(%s)` with a list |
  | identifier | after `FROM`, `JOIN`, `INTO`, `UPDATE`, `TABLE`, `ON`, `COPY`, before a `.`, or a schema, table or column name | `sql.Identifier`; or `# noqa: S608 (table)` when picked from a fixed table of the module |
  | fragment | SQL text built elsewhere: a conditional, a `join`, a name such as `where`, `cols`, `sql` | `sql.SQL` composition, its own values bound where it is built |
  | inline data | COPY data built in memory (`copy_block`, `buf.getvalue()`) | stays COPY data (`copy_from_csv`, or psql's stdin) |

  A random sample of 40 interpolations had 2 in the wrong class (a subquery and a table alias counted as bare values). The class columns are a
  guide to the size of each slice; each slice's pull request lists its own statements exactly.
- **Call sites**: the AST of the same files, counting calls of each `dt.db` function through any import form (`from dt import db as _db`,
  `from dt.db import text`, ...). `dt/db/` itself is not counted.

### Call sites of `dt/db` functions

75 files call `dt/db` directly. `copy_from_csv` has no caller today.

| Module | Files | `psql` | `text` | `rows` | `frame` | `execute` | `bind` | of these, with `params=` | of these, with an f-string first argument |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| db (warehouse tools, `db/flyway`) | 3 | 0 | 6 | 0 | 0 | 0 | 0 | 0 | 0 |
| db/pub | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 |
| dt/calib | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dt/engine | 1 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 |
| dt/foundation | 14 | 26 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dt/grid | 2 | 2 | 0 | 1 | 5 | 0 | 0 | 0 | 3 |
| dt/ingest | 24 | 49 | 8 | 1 | 0 | 0 | 0 | 1 | 8 |
| dt/publish | 7 | 1 | 1 | 5 | 1 | 0 | 0 | 0 | 2 |
| dt/registry | 1 | 2 | 12 | 3 | 0 | 0 | 0 | 0 | 13 |
| dt/validate | 10 | 4 | 6 | 0 | 2 | 1 | 0 | 0 | 1 |
| governance | 8 | 6 | 7 | 1 | 0 | 0 | 0 | 1 | 0 |
| orchestration | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 |
| pipelines | 2 | 3 | 3 | 0 | 0 | 0 | 0 | 0 | 2 |
| **total** | **75** | **94** | **43** | **12** | **9** | **1** | **1** | **2** | **29** |

54 files call `psql()`; 42 of the calls sit inside a private wrapper of their module (`q` 17, `psql` 13, `pexec` 12), and the wrapper is where a
slice binds, so one change covers every statement that goes through it. Of the `psql()` calls, 47 pass a `-c` command, 37 a script on stdin and 8 both. The publication
database has no `dt/db` route: 17 tools of `db/pub` reach it through `apply_pub.psql` (113 calls), which already takes `params=` and binds
through `dt.db.bind`.

### SQL built by string interpolation, by module

| Module | Files | Statements | with a value | value quoted by hand | quoted by a helper | bare value | value list | identifier | fragment | inline data | unclassified |
|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| db (`db/tuning.py`) | 1 | 1 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| db/pub | 20 | 128 | 125 | 210 | 0 | 22 | 24 | 50 | 65 | 12 | 1 |
| dt/calib | 2 | 5 | 5 | 6 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dt/engine | 1 | 5 | 5 | 5 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| dt/foundation | 13 | 38 | 24 | 34 | 0 | 13 | 1 | 56 | 13 | 5 | 0 |
| dt/grid | 2 | 8 | 2 | 5 | 0 | 1 | 0 | 16 | 5 | 1 | 0 |
| dt/ingest | 21 | 57 | 45 | 93 | 11 | 36 | 3 | 41 | 19 | 1 | 1 |
| dt/publish | 3 | 6 | 5 | 3 | 0 | 3 | 1 | 1 | 0 | 0 | 0 |
| dt/registry | 3 | 18 | 13 | 2 | 13 | 6 | 0 | 6 | 4 | 0 | 0 |
| dt/validate | 9 | 37 | 34 | 44 | 0 | 8 | 3 | 3 | 4 | 0 | 5 |
| governance | 6 | 19 | 11 | 12 | 0 | 4 | 2 | 16 | 1 | 0 | 0 |
| orchestration | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 |
| pipelines | 2 | 9 | 7 | 18 | 0 | 4 | 0 | 1 | 2 | 0 | 1 |
| **total** | **84** | **332** | **277** | **433** | **24** | **97** | **34** | **191** | **113** | **19** | **8** |

Statements and files are exact (ruff); the class columns count interpolations, not statements, and carry the sampling error above. Hand quoting
by doubling apostrophes (`.replace("'", "''")`) appears 27 times in 21 files; the two quoting helpers are `dt/registry/runs.py`'s `lit()` and a
`_q()` copied into three ingest modules (`fit_area_tables.py`, `jepx_spot.py`, `national_holidays.py`). Every other quoted value is put between
apostrophes with no escaping at all, so a value that holds one breaks the statement.

## Slices, by risk

Risk is where a value from outside the process (a command-line argument, a downloaded file, a build artefact) enters a statement that writes,
first where that write decides what is published. Each slice binds values through the existing mechanism (`params=` on a `dt/db` shape,
`dt.db.bind` for a script kept on `psql()`, `apply_pub.psql(params=)` for the publication database) and composes identifiers with
`psycopg.sql`; it adds no second mechanism. A converted file leaves the S608 list in the same pull request.

| Slice | Scope | Files | Statements | with a value | Where the values come from | Owner (`governance/policies/roles.yaml`) |
|---|---|---:|---:|---:|---|---|
| 1 | `dt/db/client.py`: `copy_from_csv` on the driver; this note | 1 | 0 | 0 | none (no caller) | platform |
| 2 | Run registry and seal: `dt/registry/` (3 files), `db/pub/seal_run.py`, `db/pub/apply_pub.py` | 5 | 26 | 21 | run ids, utility, free-text reason and decision reference from the command line, into the writes that choose the champion and seal a run | platform |
| 3 | Ingest writers: `dt/ingest/` (21 files), `pipelines/sync_canonical.py` | 22 | 63 | 49 | downloaded public files and their metadata (file names, sha256, notes, JSON specs), utilities and fiscal years, into loads and `raw_ingestion` records | data engineer; platform for `sync_canonical.py` |
| 4 | Publication loaders: the other 18 files of `db/pub/` | 18 | 120 | 117 | run ids from the command line and station keys read from the build's files, into the publication database | platform |
| 5 | Readers and checks: `dt/validate/` (9), `dt/publish/` (3, `gen_key_numbers.py` included), `governance/` (6), `orchestration/freshness.py`, `db/tuning.py` | 20 | 64 | 51 | module constants and rows read back from the database; mostly reads | validator, platform, control plane |
| 6 | The estimation side: `dt/foundation/` (13), `dt/grid/` (2), `dt/calib/` (2), `pipelines/persist_stage2_fy2024.py`, `dt/engine/estimate/v6_5/engine.py` | 19 | 59 | 39 | utility codes and identifiers from module constants | estimation scientist; platform for `dt/grid/` |
| 7 | The docker route off psql, after the credential decision; then the `psql()` callers onto the shapes, file by file | 54 | n/a | n/a | n/a | platform, with each file's owner |

Slices 2 to 6 cover the 84 files and 332 statements of the table above. Notes on each:

- **Slice 2** deletes the run registry's `lit()`, and with it its uses in `pipelines/persist_stage2_fy2024.py`. `seal_run.py` already refuses a reason outside an allowlist pattern and `apply_pub` refuses a malformed run id;
  binding makes both checks a matter of policy rather than of quoting.
- **Slice 3** deletes the three `_q()` copies. The ingest scripts that run psql on stdin keep `psql()` and take their values through `dt.db.bind`;
  moving them onto `text` or `copy_from_csv` is slice 7, because it changes what they do on error. `dt/ingest` may be split in two pull requests
  (the flow loaders, then the mesh and register loaders) to keep each under review size.
- **Slice 4** turns the hand-joined `IN (...)` lists into `= ANY(%s)`; the statement text changes there, so those statements need the
  database proof below.
- **Slice 5** includes `gen_key_numbers.py`, the proof's own generator; its proof compares the base generator with the head generator on the
  same database.
- **Slice 6** is held for its owner. `dt/engine/estimate/v6_5/engine.py` is the class R engine and was held out of the lint-only change that
  widened the rule; its five statements bind a utility code, and its proof is `governance/engine_equivalence.py`.
- **Slice 7** needs the project lead's decision on how `pgdt_platform` and `pgdt_estimation` sessions authenticate from outside the container.
  With it, the docker route moves onto the driver as the DSN route did, the 47 `-c` calls of `psql()` move onto `text` or `rows` file by file,
  and the scripts that need psql's meta-commands stay on `psql()`. The `psql-shell-out` hook excludes 92 paths today, 78 of them under `dt/`
  (outside `dt/db/`), `db/pub/` and `governance/`; slice 7 ends when only the scripts that need psql remain on it.

## How each slice proves the published figures do not move

Three levels, the first in every slice, the others where the first cannot decide.

1. **Statement level, no database (every slice).** For each converted statement, a unit test asserts that `dt.db.bind(new_query, params)`
   equals the old interpolated text, for the values the code passes in production (the utilities, fiscal years and recorded run ids). psycopg
   renders a `str` with no apostrophe or backslash as `'value'` and an `int` as its digits, exactly as the old f-strings did, so the server
   receives the same bytes and returns the same rows. Where the text changes on purpose (an `IN` list to `= ANY`, an identifier now quoted, a
   `date` now cast as `'2024-04-01'::date`), the test names the change and level 2 or 3 applies to that statement.
2. **Published figures (every slice, run by the Lead on the host).** Regenerate `docs/key_numbers.json` at the base and at the head against the
   same database and the same environment, and compare:

   ```bash
   export DT_DB_CONTAINER=pgdt-db            # the same target, roles and publication-database settings for both runs
   git switch --detach <base sha>
   python dt/publish/gen_key_numbers.py && cp docs/key_numbers.json "$TMPDIR/key_numbers.base.json" && git restore docs/key_numbers.json
   git switch <slice branch>
   python dt/publish/gen_key_numbers.py && cp docs/key_numbers.json "$TMPDIR/key_numbers.head.json" && git restore docs/key_numbers.json
   diff <(grep -v '^    "generated": ' "$TMPDIR/key_numbers.base.json") <(grep -v '^    "generated": ' "$TMPDIR/key_numbers.head.json") && echo identical
   python dt/publish/gen_key_numbers.py --check
   ```

   The two files must be byte-identical except the `_provenance.generated` line, which the generator stamps with the wall clock; nothing else
   may differ. Both runs regenerate, rather than one being compared with the committed file, because the committed file may already trail the
   database. Run once on the docker route and once on a DSN route when the slice touches `dt/db`.
3. **Writers and the engine (slices 2, 3, 4 and 6, where level 1 found a statement whose text changes).** Level 2 alone proves nothing about a
   writer that did not run between the two regenerations. So, in a write window: `python governance/golden.py --check` green at the base; run
   the converted writer at the head with the arguments of its last run; `python governance/golden.py --check` green again; then level 2. The
   engine (slice 6) uses `python governance/engine_equivalence.py --base <base sha>` instead, which runs the engine at both commits and compares
   what it hands to persist. The publication loaders (slice 4) reload an unsealed run and compare `db/pub/hash_fill1.py snapshot` before and after with
   `hash_fill1.py compare`, the proof `seal_run.py` already uses when a run is reopened.

Agents have no database connection: levels 2 and 3 are the Lead's host steps, listed in each slice's pull request.

## Slice 1 in this pull request

`copy_from_csv` on the DSN route now runs through the same libpq path as `text`, `rows` and `frame`: `_driver_run` takes the file as the data of
`COPY ... FROM STDIN WITH CSV` (`_render` feeds it in 1 MiB chunks) and answers as psql does, the tag `COPY n`, stopping through `_fail` with
the server's message on error. Before, the DSN route returned an empty string and raised psycopg's exceptions while the docker route returned
the tag and stopped. `copy_from_csv` has no caller, so no figure can move; the level 2 run is still listed for the Lead, on both routes. Unit
tests in `tests/unit/test_db_client.py` drive a fake libpq connection: the whole file arrives in chunks, the answer matches the docker route,
a failed statement sends no data, a rejected row stops with the server's context, and `text` still refuses to feed a COPY.
