# Moving this project

Three things travel separately, and the reason they do is worth understanding
before you start: the repository is small and versioned, the raw data is large and
not, and the database is the only part that cannot be rebuilt from the other two.

| | size | how it travels | rebuildable? |
|---|---|---|---|
| repository | ~120 MB | `git clone` | — |
| raw public data | 6.4 GB, 3,727 files | copy, then verify against `data/MANIFEST.yaml` | from the sources, slowly |
| database | 73 GB (~20 GB dumped) | `pg_dump -Fc` and `pg_dumpall --globals-only` / the roles, then `pg_restore` | **no** |
| Python environment | — | `uv venv` + `requirements_lock.txt` | yes |
| container image | 200 MB (+ h3-pg, phase 1) | build `pgdt-postgis-h3:16-3.4-h3.4.2.2` from `db/Dockerfile` | yes |

**A fourth dependency, added by phase 1 (decision 0019 §5.2).** Until now the
container was a plain pull with nothing to build. `db/Dockerfile` layers `h3-pg`
(the H3 index used by `grid.*`) on top of `postgis/postgis:16-3.4`, both pinned by
digest/version so the same inputs always produce the same image. Moving to another
host now means building this image there before `docker compose up`. Build with `--no-cache`:
a cached layer once hid that the PGDG apt source had gone (the build 404ed from scratch while a
cached build kept passing), so a build meant to prove the recipe must not reuse one. The warehouse's
image is the 16 one, named by its build arguments: a plain build is the 18 image of the publication database:

```bash
docker build --no-cache --build-arg PG_MAJOR=16 --build-arg BASE_IMAGE=postgis/postgis:16-3.4@sha256:44126d872ac91993766c341e369c539e8196614321765d36a6f1bab0419a5fa5 -t pgdt-postgis-h3:16-3.4-h3.4.2.2 -f db/Dockerfile db/
docker volume create pgdt-db-data   # once: the volume is external (compose never creates or deletes it)
docker compose up -d db
```

`docker-compose.yml` names this exact tag — deliberately not declared with a
`build:` key, so a missing image makes `docker compose up` refuse to start rather
than silently falling back to a base `postgis/postgis` without h3 (which would
otherwise look like a broken extension, not a missing image). This is the tradeoff
recorded here on purpose: the project was made to reduce its external, unpinned
dependencies to nothing, and a locally built image is a deliberate, pinned exception
to that, not a lapse in it.

## Host-specific values live in the environment

Nothing host-specific is written into code. Copy `.env.example`, and set what
applies:

| variable | meaning |
|---|---|
| `DT_DB_CONTAINER` | container name, when reaching the database through `docker exec` |
| `DT_DSN` | libpq connection string. **Set this and the database can live anywhere** |
| `DT_SCRATCH` | working area for multi-GB intermediates |
| `DT_NODE`, `DT_MAPSHAPER` | external tools used by map builds |

The folders and files outside the repository (backups, release bundles, the rehearsal
folder, the state folder as Airflow sees it, the key files) are **host settings**: copy
`conf/deploy/host.env.template` to the new host's host env file (`~/.config/pgdt/host.env`,
or the file `PGDT_HOST_ENV` names) and fill in that host's values. RUNBOOK.md ("Host
settings") shows this host's.

`DT_DSN` is the one that matters for a real move. With it set, `dt/db` connects
through the driver and the database no longer has to be a container on this
machine. Without it, everything falls back to `docker exec psql` exactly as before.
Both routes were checked against each other on the full national table and agree
row for row.

## A: whole project to another host

```bash
git clone <repo> && cd 202607_PowerGridDT
cp .env.example .env            # edit
uv venv .venv && uv pip install -p .venv/Scripts/python.exe -r requirements_lock.txt && uv pip install -p .venv/Scripts/python.exe -e . --no-deps --no-build-isolation

# raw data — copy from the old host, then check it arrived intact
python governance/data_manifest.py --check

# database — build the h3-enabled image before compose can start it (phase 1)
docker build --no-cache --build-arg PG_MAJOR=16 --build-arg BASE_IMAGE=postgis/postgis:16-3.4@sha256:44126d872ac91993766c341e369c539e8196614321765d36a6f1bab0419a5fa5 -t pgdt-postgis-h3:16-3.4-h3.4.2.2 -f db/Dockerfile db/
docker volume create pgdt-db-data   # once: the volume is external
docker compose up -d db
psql -d postgres -X -f <globals.sql>   # the roles first, or the policies and grants are lost (db/BOOTSTRAP.md, section 4)
pg_restore -d lab_database <dump>
python db/tuning.py             # see below

DT_DB_CONTAINER=pgdt-db python governance/verify.py --handover
```

`db/tuning.py` carries **rules, not values**. `shared_buffers = 20 GB` means
"16% of 125 GB of memory"; copied literally to a smaller host, PostgreSQL will not
start. The script derives the settings from the machine it finds itself on.

## B: database to another machine

```bash
export DT_DSN="postgresql://user:pass@dbhost:5432/lab_database"
make verify
```

No code changes. That is the point of `dt/db`, and it is worth stating plainly
that this was not true until 2026-08-01 — ninety-two files each built their own
`docker exec psql` command line, which required the database to sit on the same
machine as the code.

## C: swapping the raw data

Raw data is deliberately outside version control, so its identity is carried by
`data/MANIFEST.yaml`: 3,727 files by sha256, grouped by source. Replace the files,
run `python governance/data_manifest.py --write`, and the change shows up as a diff in
a small readable file instead of nowhere.

## Before you trust the move

```bash
python governance/verify.py --handover   # environment, contracts, published numbers, engine; materials, data, branches
python governance/golden.py --check      # the numbers are the same ones
```

The last one is the one people skip. It is the only one that answers "did anything
change on the way over?"
