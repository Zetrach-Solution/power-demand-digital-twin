# Bringing the project up on another host

**One clone of this repository and one database dump are enough to run the same thing on another host.**
Nothing else comes from outside it (the last external dependencies were removed on 2026-07-30).

Needs: Docker, Git, and `uv`, which creates the Python environment.

## 1. What to carry

| What | Size | How |
|---|---|---|
| The repository | about 140 MB | `git clone` |
| Raw data, `data/` | 6.1 GB | not under version control; copy it separately (estimation runs without it; it is needed only to redo the ingest) |
| The database contents | about 20 GB as a dump | made in §2 below |
| `.env` | a few lines | **do not copy it.** Choose a new password on the new host |

## 2. Take a dump on the current host

`$PGDT_DB` below is the warehouse container's name on that host: RUNBOOK.md, "Host settings", says how to set it.

```bash
docker exec -i "$PGDT_DB" pg_dump -U postgres -d lab_database -Fc -Z 6 \
  > lab_database_$(date +%Y%m%d).dump
docker exec -i "$PGDT_DB" pg_dumpall -U postgres --globals-only --no-role-passwords \
  > lab_database_$(date +%Y%m%d).globals.sql
```

`-Fc` is the compressed custom format; `pg_restore` can restore it in parallel (`-j`). A dump holds no role: the
`.globals.sql` file holds the cluster's roles, their memberships and settings, with no password hash. Without it a restore
fails every grant, owner change and row-level security policy that names a role, and comes up without the policies
([#357](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/357)). The nightly archive (`db/archive_warehouse.py`) holds both files.

## 3. Start the new host

```bash
git clone <repo> && cd 202607_PowerGridDT
cp .env.example .env          # choose a new POSTGRES_PASSWORD; this host has no warehouse yet: PGDT_DB_CONTAINER_NAME=pgdt-db, PGDT_DB_VOLUME_NAME=pgdt-db-data
                              # (a host whose warehouse exists copies both names from docker ps -a and docker volume ls instead)

docker build --no-cache --build-arg PG_MAJOR=16 --build-arg BASE_IMAGE=postgis/postgis:16-3.4@sha256:44126d872ac91993766c341e369c539e8196614321765d36a6f1bab0419a5fa5 -t pgdt-postgis-h3:16-3.4-h3.4.2.2 -f db/Dockerfile db/   # build the image once, first (see PORTABILITY.md)
docker volume create pgdt-db-data   # once, on a new host: the volume is external, so compose neither creates nor ever deletes it
docker compose up -d          # db/init/ runs and creates the structure (only when the data directory is empty)
docker compose logs -f db     # wait for "database system is ready"
```

`db/init/` runs **only when the data directory is empty.** On a host that already holds data it does not run.

## 4. Restore the contents

```bash
docker cp lab_database_YYYYMMDD.globals.sql "$PGDT_DB":/tmp/db.globals.sql
docker exec -i "$PGDT_DB" psql -U postgres -d postgres -X -f /tmp/db.globals.sql   # the roles first
docker cp lab_database_YYYYMMDD.dump "$PGDT_DB":/tmp/db.dump
docker exec -i "$PGDT_DB" pg_restore -U postgres -d lab_database \
  --clean --if-exists -j 4 /tmp/db.dump
docker exec -i "$PGDT_DB" rm /tmp/db.dump /tmp/db.globals.sql
```

The roles go first, so the owners, the grants and the row-level security policies come back with the dump; `psql` reports
`already exists` for `postgres` and for the roles `db/init/` made, and nothing else. `-j 4` is the number of parallel jobs;
raise it to match the CPUs. Then check the policies as RUNBOOK.md's "The restore order, on any host" says, and give each login
role its password from its own secret (`ALTER ROLE ... PASSWORD`): the roles file carries none.

## 5. Apply the performance settings

**Do not carry the values over.** `shared_buffers=20GB` means "16% of a host with 125 GB of memory"; on a smaller host the database
will not start. The settings are computed from the host's own measurements.

```bash
python db/tuning.py                    # first look at what it computes (changes nothing)
DT_DB_CONTAINER=pgdt-db python db/tuning.py --apply
docker restart "$PGDT_DB"              # shared_buffers needs a restart
```

## 6. Build the Python environment

```bash
uv venv .venv
uv pip install -p .venv/Scripts/python.exe -r requirements_lock.txt
uv pip install -p .venv/Scripts/python.exe -e . --no-deps --no-build-isolation
```

## 7. Check that it came up

**Do not skip this.** A restore that has not been checked has not been done.

```bash
DT_DB_CONTAINER=pgdt-db python governance/verify.py --handover
```

`verify.py` runs the environment checks, every contract (the station-count ladder, single-source agreement,
self-containment and the rest), the published figures against `docs/key_numbers.json`, and a live engine run; `--handover` adds the materials, the memory,
`.env`, the raw data, the database's size and the branches. **When it ends green, the new host is in the same state as the current one.**

## 8. What not to do

- **Never use `docker compose down -v`.** `-v` deletes the volume. It holds 73 GB, and restoring it takes a long time.
- **Never copy `.env`.** Do not reuse the development password in production.

## Testing the restore

A backup is only a backup once a restore has been tried. **Once a quarter,** run this procedure in an isolated container on another port, and confirm that §7
passes.
