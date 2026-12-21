"""The warehouse database's allowed schemas (every schema but the withheld archive and exp_estimation), dumped by the
restore drill from its verified copy of the warehouse of record and restored on the ESI server, for one of two profiles. It extends
db/archive_warehouse.py's entry point, as the off-site copy does, with one verb per profile:

  devdb, the development database on ESI (RUNBOOK.md, "Development database on ESI"): CI's copy, refreshed weekly in turn on two volumes
  and swapped in on its check line;
  record, the warehouse of record on ESI (RUNBOOK.md, "Warehouse of record on ESI"): a dump restored once, under the service
  account, into an empty slot and never swapped (the record profile, at the end of this text).

    python3 ~/pgdt/repo/db/archive_warehouse.py devdb pull      # ESI account, hourly (pgdt-dev-db-refresh.timer): a new dump of the drill's, copied and restored
    python3 ~/pgdt/repo/db/archive_warehouse.py devdb restore   # ESI account: what `pull` runs (--dir, --docker, --jobs)
    python3 ~/pgdt/repo/db/archive_warehouse.py devdb runner-files   # ESI account: the database runners' two files again, from the secrets
    python3 ~/pgdt/repo/db/archive_warehouse.py record restore  # ESI, as the service account, by hand: restore into the empty slot
    ~/pgdt/repo/.venv/bin/python ~/pgdt/repo/db/archive_warehouse.py record upgrade [--check | --undo]   # ESI, as that account (the clone's .venv: dt.db): pgBackRest and WAL archiving
    ~/pgdt/repo/.venv/bin/python ~/pgdt/repo/db/archive_warehouse.py record admit-tcp-roles   # ESI, as that account: pgdt_migrator's and pgdt_engine's pg_hba.conf lines

The rule is the warehouse's allowed schemas, every schema but the withheld archive and exp_estimation, held as an allowlist: the schemas of
ALLOWED_SCHEMAS are what leaves, and a schema not named there stays. Both profiles take the same allowlist, the same guard and the same
checks of the table of contents: what leaves the warehouse of record is decided once, here, whichever host restores it.
It is measured, not chosen: over a full gates run the CI read-only role pgdt_ci_ro read 184 relations in 9 schemas, 108.6 GiB once views
and partitions are followed. Every step below is a non-zero exit with one line on failure, and every command
has a timeout and runs from an argument list (archive_warehouse.run).

In the restore drill (pgdt-svc; db/pub/restore_drill.py --devdb-dump, `handoff`), only once its copy pgdt_wh_drill came back whole, never on
the live record, as postgres over the copy's local socket:
  0. the guard db/dev_database_init/guard.sql, the allowlists bound by psycopg.sql and rendered with as_string(None), run by the drill's psql in
     the copy: a view, materialized view, rule or foreign key outside the withheld schemas on a relation in one of them, or a schema or
     extension in neither allowlist refuses the dump, naming the object;
  1. archive_warehouse's pg_dump -Fc of the allowed schemas alone (--schema each), the extensions of EXTENSIONS and no large objects,
     and its pg_dumpall --globals-only --no-role-passwords, into the container's /tmp;
  2. `pg_restore -l` of that dump, still in the container: a table of contents with no entry, or with a table outside the allowlist,
     refuses the copy (check_toc) before a byte is copied out;
  3. both files copied out into the handoff folder (handoff_dir: PGDT_DEVDB_HANDOFF_DIR, else /srv/pgdt-devdb-handoff) as <name>.partial, the roles file held to
     archive_warehouse.check_globals (no PASSWORD clause), each given mode 0640 (the folder's default ACL lets the development account read
     what the group bits allow) and renamed; the copies in the container are removed whatever happens;
  4. the manifest <db>_dev_<stamp>.json last, the same way: each file's name, bytes and sha256, the table count, the pgBackRest label
     restored, `as_of` (the copy's last replayed transaction, UTC) and the copy's newest metadata.schema_migrations entry; then the folder's
     older files of the three names, and the .partial files of a killed run, are removed, and nothing else.

On the ESI account (`pull` and `restore`, on the host's own python3 and the standard library):
  0. `pull`: the newest manifest of the handoff folder; when <secrets>/source names it already, nothing to do. Else both files copied
     as .partial into ~/pgdt/setup/devdb (0700), each sha256 held to the manifest (a dump the drill replaced meanwhile fails, and the next
     hour tries again), renamed, the manifest copied last, `restore` run on that pair, and only after its swap <secrets>/source written;
  1. the newest <db>_dev_<stamp>.dump of --dir (refused when other accounts may enter the folder), its roles file and, for devdb, its
     manifest, whose as_of the container gets by environment name (PGDT_COPY_AS_OF); Docker answers;
     the server image of --pg-major (SERVERS: 18 by default, pgdt-postgis-h3:18-3.7-h3.4.2.3 on trixie; 16, the record's today, until it has
     moved) is built from this clone's db/Dockerfile when absent, the data volume at that image's mount and PGDATA; the network
     pgdt-dev is made when absent;
  2. the table of contents is read again (pg_restore -l in a container with no network), and refused as at the dump;
  3. a new container pgdt-dev-db-next on the volume that is not live (pgdt-dev-db-a and pgdt-dev-db-b in turn, recorded in <secrets>/live:
     a volume cannot be renamed; what a failed run left of either is removed first, and a removal that fails or leaves either behind
     stops the run, since the image skips its init files on a volume it finds made), with the dump, the list of its table of contents
     less the entry that creates the schema public (restore_list), the roles file less its `CREATE ROLE postgres` (the image makes that
     role), restore.sh and check.sql copied into the image's /docker-entrypoint-initdb.d, so the image's own entrypoint runs them in order
     at its first start: the roles, restore.sh (createdb of the database from template0, as the warehouse's: owner postgres, UTF8, locale
     C; then pg_restore --jobs 16 into it with that list, no --create, owners kept; then vacuumdb --analyze-only --jobs 8, since a
     restore writes no planner statistics), and
     check.sql (pgdt_ci_ro's password and its own work_mem 512MB; then as many tables as the table of contents
     lists, the extensions, rows in the register, no read-only default on the database; when all pass, the copy's mark pgdt.copy =
     development and its age pgdt.copy_as_of on the database, devdb's alone).
     A failure there ends the entrypoint and the container exits; the server answers on TCP only once all of them passed. The server
     runs with the Windows warehouse's own tuning (TUNING: shared_buffers 16GB, effective_cache_size 40GB, work_mem 64MB,
     maintenance_work_mem 2GB, max_parallel_workers_per_gather 4) on its command line, in both profiles; on devdb's copy the role
     pgdt_ci_ro alone takes work_mem 512MB (ALTER ROLE in check.sql: at 64MB contract C2's count(DISTINCT) spilled 118 GB on ESI);
  4. only on check.sql's own line in pgdt-dev-db-next's log (`pgdt-dev-db check passed: <n> tables, ...`, n as the table of contents
     lists; a server that answers is not evidence), the swap: the unit pgdt-dev-db.service stopped when it is active, the old pgdt-dev-db
     stopped and removed, pgdt-dev-db-next renamed to pgdt-dev-db, `live` and `ci_dsn` written, the container joined to pgdt-dev under
     that alias, the old volume removed (a failure there is a warning), the unit started when it is enabled, and this run's dump files
     removed.
A failure before the swap saves the new container's log to ~/pgdt/logs (0600, passwords cut out), removes only the new container and its
volume, and leaves the live copy as it was and the dump files for a second try (the setup folder's retention removes them). Without the
check's line nothing is swapped and pgdt-dev-db-next is left for inspection; the next run removes it.

The container answers as pgdt-dev-db:5432 on pgdt-dev alone: no port is published, since on a shared server a port on 127.0.0.1 is open
to every account. It has no restart policy: the user unit pgdt-dev-db.service (conf/deploy/host_tasks.yaml, user_host_services) starts it.
The secrets folder is ~/.config/pgdt/dev-db (PGDT_DEV_DB_DIR names another): mode 0700, each file 0600, nothing in it printed. `superuser`
(the password of postgres) and `pgdt_ci_ro` are made once and kept across rebuilds; `ci_dsn` is the libpq string a job connects with,
with no password, which dt/db/client.py refuses in a DSN. A password reaches Docker in the environment of that one command, by name (any
account of the server can read a command line), and psql binds it from the container's environment.

The runner pool's database runners (label esi-db, orchestration/runners/scaler.py) read the copy as pgdt_ci_ro with two files the swap
writes into <secrets>/runner, and `devdb runner-files` writes again: `dsn` (ci_dsn's line) and `pgpass` (pgdt-dev-db:5432:*:pgdt_ci_ro:<its
password>). The scaler mounts that folder, and only it, read-only into those runners. The container's user is not this account (rootless
Docker maps it to a subordinate id), so the folder is 0755 and its files 0644, the one exception to 0600 here: the secrets folder around
them, 0700, is what keeps the server's other accounts out, and the scaler refuses the mount when it is not. The runner's entrypoint copies
`pgpass` to its home with mode 0600, as libpq requires.

The record profile (to-do E13: the warehouse of record moves to ESI under the account pgdt-svc). Its dump is named
<db>_record_<stamp> in ~/pgdt/setup/record; nothing writes one any more (the Windows warehouse it came from is frozen, #744), so its
empty-slot restore has no dump source until a follow-up decides it. Its database is DEFAULT_DB (the warehouse's, by the name
dt/db/retired_names.py gives it until the cut-over), and another is refused. What differs:
  - `restore` restores only into an empty slot: the container pgdt-db or the volume pgdt-db-data existing refuses the run before
    anything is made. There is no second volume, no rename and no swap: no run of this program ever replaces a system of record. A
    failure before the checks passed saves the log, removes the container and the volume this run made, and the slot is empty again.
    It is made on PostgreSQL 16 alone (`--pg-major 18` is refused) until the cut moves the record (RUNBOOK);
  - the container pgdt-db, on the volume pgdt-db-data and the docker network pgdt-svc, publishes 127.0.0.1:15432 alone and keeps the
    warehouse's lasting server settings on its command line (RECORD_SETTINGS: docker-compose.yml's command for the warehouse, held
    equal by a test);
  - its init files add record_hba.sh first (pg_hba.conf: the local socket as the image made it; over TCP the roles of TCP_ROLE_LINES,
    dbt_runner, pgdt_migrator, pgdt_engine and dbt_dev_runner, alone, by scram-sha-256, and every other role rejected) and record_check.sql
    last (dbt_runner's password, then the 14 row-security policies of substation_master and estimation_run, row security on both, dbt_runner
    able to log in, and pg_hba.conf as record_hba.sh wrote it). pgdt_migrator (Flyway's), pgdt_engine (the published estimate's login,
    with its four policies, migrate_080) and dbt_dev_runner (dbt's dev target's login, migrate_081) are made later, through Flyway.
    check.sql runs between them as for devdb, less the CI role's password, its work_mem and the copy's marks, which the record does not set;
  - its last source was the Windows warehouse frozen at T0 (db/e13_freeze.py). The dump of the allowlist carries no database-level setting
    or comment, so neither the freeze's default_transaction_read_only nor its comment arrives; its roles file carries dbt_runner NOLOGIN,
    which roles_sql turns to LOGIN. The record is the warehouse that is written to;
  - the copy is trusted only on both check lines in the container's log; without them the container is stopped and left for inspection,
    and the slot stays taken until the rollback (RUNBOOK) clears it;
  - its secrets folder is ~/.config/pgdt/db (PGDT_DB_DIR names another): `superuser` and `dbt_runner`, made once and kept. The user unit
    pgdt-db.service starts the container after a restart of the server; it is enabled by hand after the restore.

`record upgrade` (decision 0062, to-do E13t) puts the warehouse of record's running container on the pgBackRest image
(db/pgbackrest/Dockerfile) of the major its image is (SERVERS; refused while that major's pgBackRest is not pinned), on the same data volume,
which no step touches:
  - `--check` reports only: pgdt-db exists on pgdt-db-data, the new image exists, the repository volume pgdt-db-pgbackrest exists or will
    be made, the key (BACKUP_ENCRYPT_PASSWORD of the .env that PGDT_BACKUP_ENV_FILE names) is readable, and the free space on Docker's
    data root; no earlier upgrade's container is still there;
  - the run stops the unit, renames pgdt-db to pgdt-db-before-<stamp> (kept; this verb never removes it), makes the repository volume
    when it is absent, `docker create`s the new pgdt-db from the new image with everything the profile gives, the repository volume at
    /var/lib/pgbackrest, the cipher key by environment name and PITR_SETTINGS on the command line, starts the unit, waits for the server
    and reads back the four settings and system_identifier (equal to dbt's pin). The init files do not run again: the volume is made;
  - `--undo` stops the unit, renames the new container to pgdt-db-upgraded-<stamp> (kept), renames pgdt-db-before-<stamp> back and starts
    the unit. It refuses when both containers would run on the volume at once. No volume is removed in either direction;
  - the repository volume is made here, never removed by code; its contents are pruned by pgBackRest's `expire`.

`record admit-tcp-roles` (#552, decision 0064; #807, decision 0075; #808) admits pgdt_migrator, the role Flyway runs as, pgdt_engine, the
published estimate's login, and dbt_dev_runner, dbt's dev target's login, over TCP on the running pgdt-db, whose pg_hba.conf record_hba.sh wrote at its first start, before it had
their lines: admit_tcp_roles inserts each of record_hba.sh's lines (TCP_ROLE_LINES) the file lacks before the reject, in record_hba.sh's
order, reloads the server's configuration, and reads the file back through pg_hba_file_rules with record_check.sql's own rule
(hba_rule_sql). A second run changes nothing. db/pub/restore_drill.py --rehearse-handover calls the same function on its copy, after
handover_warehouse.sql and before Flyway, the order of the production run.
"""
import argparse
import dataclasses
import datetime
import hashlib
import json
import os
import pathlib
import re
import secrets
import shutil
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[1]
for p in (ROOT, ROOT / "db"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))
import archive_warehouse as w  # noqa: E402  (the backups' run, staging, dump commands and roles check)

from dt.db.client import DEFAULT_DB, ESTIMATES_SCHEMA, SUPERUSER  # noqa: E402,F401  (the warehouse database's, a schema's and the server's role names; SUPERUSER is re-read by db/pub/restore_drill.py)

# What leaves the warehouse of record, by name: the warehouse's allowed schemas, every schema but the withheld ones below. pg_dump takes these
# and nothing else (--schema each), so a schema not named here never leaves; adding one is a code change and its review. The guard
# (guard.sql) refuses a dump while the database has a schema that is in neither this list nor WITHHELD_SCHEMAS, so a new schema is
# decided, not missed; a test holds the two lists to every CREATE SCHEMA of db/. staging stays allowed: canonical.v_fit_city_xwalk
# depends on staging.fit_city_xwalk (checked on the live warehouse), so a copy without staging would not restore. Both profiles take this
# list: there is one allowlist.
ALLOWED_SCHEMAS = ("canonical", "dbt_dev", "dbt_prod", "digital_twin", "grid", ESTIMATES_SCHEMA, "metadata", "public", "public_data",
                   "raw_data", "release", "staging", "validation")
# The schemas that never leave, by decision: archive, the warehouse's quarantine for database assets,
# empty on 2026-12-03, since what is quarantined there is not for a development copy; exp_estimation, the experiment tables,
# on which the CI role has no grant; and elementary's run results and test history (migrate_202612211200), withheld until the project
# lead approves them leaving (docs/DATA_CONTRACT.md §5).
WITHHELD_SCHEMAS = ("archive", "exp_estimation", "dbt_dev_elementary", "dbt_prod_elementary")
# The extensions the copy needs (check.sql asks for each): a dump of named schemas holds none unless named (--extension each).
EXTENSIONS = ("postgis", "postgis_raster", "h3", "h3_postgis", "pgcrypto", "pg_trgm")


@dataclasses.dataclass(frozen=True)
class Server:
    """One PostgreSQL major a new environment can be made on: db/Dockerfile's image for it and where its cluster lives."""
    major: str
    image: str            # db/Dockerfile's tag of the major (db/build_image.py fills its base from db/base_images.json)
    mount: str            # where the data volume is mounted: the image's VOLUME
    pgdata: str           # the cluster on that volume, as the server sees it (the 18 layout is the production cut's, 18/data)
    pitr: str | None      # db/pgbackrest/Dockerfile's tag on the image; None while the major's pgBackRest is not pinned there


# The majors (#1124). devdb's restore makes a new environment on DEFAULT_MAJOR: 18 on Debian 13 (trixie), since the 16 image's Debian 11
# (bullseye) base receives no patches; 16 stays selectable (`restore --pg-major 16`). The record's restore takes 16 alone (Profile.majors) until
# the cut (RUNBOOK, "Upgrading the warehouse of record to PostgreSQL 18"): a record on 18 would have no PITR while SERVERS["18"].pitr is None,
# and its major changes only in the lead's window. `record upgrade` takes the major of the image the record runs, never this default.
SERVERS = {
    "16": Server("16", "pgdt-postgis-h3:16-3.4-h3.4.2.2", "/var/lib/postgresql/data", "/var/lib/postgresql/data",
                 "pgdt-postgis-h3:16-3.4-h3.4.2.2-pgbackrest2.59.3"),
    "18": Server("18", "pgdt-postgis-h3:18-3.7-h3.4.2.3", "/var/lib/postgresql", "/var/lib/postgresql/18/data", None),
}
DEFAULT_MAJOR = "18"
IMAGE = SERVERS["16"].image                      # the warehouse of record's image today, which docker-compose.yml names for the warehouse
NEXT = "pgdt-dev-db-next"                        # devdb's new copy, beside the live one until the swap
CI_ROLE = "pgdt_ci_ro"
DBT_ROLE = "dbt_runner"                          # dbt's prod target's login role: the record's first TCP role (TCP_ROLE_LINES), NOLOGIN on a warehouse frozen at T0 (db/e13_freeze.py)
DBT_DEV_ROLE = "dbt_dev_runner"                  # dbt's dev target's login role (db/migrate_081): made through Flyway after the restore, so not in the roles file
# The copy's own mark: check.sql sets it on the restored database (ALTER DATABASE ... SET), and only there. Contract C43 reads it to tell the copy
# from the warehouse (dbt/tests/contracts/c43_*.sql, through dbt_project.yml's ci_target); a test holds check.sql to these two values.
COPY_SETTING = "pgdt.copy"
COPY_VALUE = "development"
RUNNER = "runner"                                # <secrets>/runner: what the database runners get, read-only (orchestration/runners/scaler.py)
RUNNER_FILES = ("dsn", "pgpass")
JOBS = 16
STAMP = "%Y%m%d_%H%M%S"
LOGS = ("pgdt", "logs")
INIT = ROOT / "db" / "dev_database_init"
INITDB = "/docker-entrypoint-initdb.d"
DUMP_IN = "/var/lib/postgresql/restore.dump"     # the postgres account's home in the image, so restore.sh can remove it
RESTORE_LIST_IN = "/var/lib/postgresql/restore.list"   # the dump's table of contents less `SCHEMA - public` (restore_list), for restore.sh's
                                                       # pg_restore --use-list; restore.sh removes it with the dump
ROLES_INIT = "20_roles.sql"                      # the roles file of the dump, less `CREATE ROLE postgres`, between the profile's init files
# The server settings of both profiles, on the container's command line, so they hold for as long as the container lives (shared_buffers
# takes effect only at a start, so ALTER SYSTEM after the restore would not do). TUNING is the Windows warehouse's own, as the comment on
# docker-compose.yml's command lists them (a test holds them equal): the first CI run on the development copy, with the defaults, took
# minutes per query (2026-12-03). max_wal_size and max_connections size the restore's WAL and its parallel jobs; parallel query's shared
# memory is /dev/shm (SHM; 64 MB by default).
TUNING = ("shared_buffers=16GB", "effective_cache_size=40GB", "work_mem=64MB", "maintenance_work_mem=2GB", "max_parallel_workers_per_gather=4")
SERVER = (*[a for setting in TUNING for a in ("-c", setting)], "-c", "max_wal_size=16GB", "-c", "max_connections=200")
# The warehouse's lasting server settings, as docker-compose.yml's command gives them to the Windows warehouse (a test holds them equal):
# the record keeps them for as long as its container lives.
RECORD_SETTINGS = ("autovacuum_analyze_scale_factor=0.05", "autovacuum_naptime=30s", "timezone=Asia/Tokyo", "datestyle=ISO,YMD")
# The record's point-in-time recovery (decision 0062): pgBackRest inside the warehouse's container, its repository on a named volume.
# PITR_SETTINGS are the record's alone, on the command line of `record upgrade`'s container: neither docker-compose.yml's warehouse nor
# the development database has them (a test holds both). The cipher key reaches the container by this environment name, from the .env.
PITR_IMAGE = SERVERS["16"].pitr                  # db/pgbackrest/Dockerfile's tag on the 16 image, the record's today
PITR_STANZA = "pgdt-warehouse"
PITR_VOLUME = "pgdt-db-pgbackrest"
PITR_MOUNT = "/var/lib/pgbackrest"
PITR_KEY_ENV = "PGBACKREST_REPO1_CIPHER_PASS"
PITR_SETTINGS = ("wal_level=replica", "archive_mode=on", f"archive_command=pgbackrest --stanza={PITR_STANZA} archive-push %p",
                 "archive_timeout=300")
SYSTEM_IDENTIFIER = "7715257019992313899"          # the warehouse of record's, as dbt pins it (dbt/dbt_project.yml pinned_system_identifier; a test holds them equal)
ASIDE = "{container}-before-{stamp}"               # the container `record upgrade` renames aside, kept and never removed by it
UPGRADED = "{container}-upgraded-{stamp}"          # the container `--undo` renames aside, likewise
SHM = "4g"
TIMEOUT = {"docker": 120, "toc": 600, "build": 3600, "cp": 3600, "restore": 8 * 3600}
POLL_S = 15
# The folder the restore drill writes devdb's dump into (pgdt-svc's, readable by the development account through its ACL) and `devdb pull`
# reads: the host setting, when either account names one (conf/deploy/host.env.template), else HANDOFF_DIR, outside pgdt-svc's home so
# that the development account is never given search on it; `install_user_env.sh --role svc` gives it its ACLs (its HANDOFF_DIR; a test
# holds them equal).
HANDOFF_SETTING = "PGDT_DEVDB_HANDOFF_DIR"
HANDOFF_DIR = "/srv/pgdt-devdb-handoff"
AS_OF_ENV = "PGDT_COPY_AS_OF"                      # the copy's as_of, to check.sql by environment name: it sets pgdt.copy_as_of
SOURCE = "source"                                  # <secrets>/source: the name of the manifest the live copy was restored from
SHARED = 0o640                                     # the drill's files: the group bits are the ACL's mask, so the development account reads them
# The copy's newest ledger entry (migrate_077's view: version, filename, sha256, applied_at, applied_by, note), for the manifest.
NEWEST_MIGRATION_SQL = "SELECT 'newest|' || filename FROM metadata.schema_migrations ORDER BY applied_at DESC NULLS LAST, version DESC LIMIT 1;"

# The table of contents of `pg_restore -l`: `<id>; <catalog oid> <oid> <kind> <schema> <name> <owner>`; `;` lines are comments.
TOC_ENTRY = re.compile(r"^\d+;\s+\d+\s+\d+\s+(.*)$")
TOC_TABLE = re.compile(r"^TABLE (?!DATA |ATTACH )\S+ ")   # TABLE ATTACH attaches a partition: the partition has its own TABLE entry
TOC_ANY_TABLE = re.compile(r"^TABLE (?:DATA |ATTACH )?(\S+) ")   # a table, its data or a partition's attachment, and its schema
# The roles file's attributes line of a role, as pg_dumpall writes it after its CREATE ROLE: `ALTER ROLE <role> WITH ... NOLOGIN ...;`.
ROLE_ATTRIBUTES = re.compile(r"^ALTER ROLE (\w+) WITH ")
# The entry that creates the schema public: a dump of named schemas (--schema each) holds one for public, owned by pg_database_owner, and
# no DATABASE entry. The database restore.sh makes from template0 has public already, with its initial privileges.
TOC_PUBLIC = re.compile(r"^SCHEMA - public \S+$")
CHECK_PASSED = re.compile(r"^pgdt-dev-db check passed: (\d+) tables, as the table of contents lists; "
                          r"the extensions; [1-9]\d* rows in \S+$")   # the line check.sql prints when every check passed, and only then
RECORD_PASSED = re.compile(r"^pgdt-db record check passed: 14 row-security policies on substation_master and estimation_run; "
                           r"TCP admits dbt_runner, pgdt_migrator, pgdt_engine, dbt_dev_runner, terraform_rw and terraform_ro alone, by scram-sha-256$")   # record_check.sql's line, printed when its checks passed
CHECK_LINE = re.compile(r"pgdt-dev-db check|pgdt-db record check")   # any line of either check, passed or failed
# The TCP lines record_hba.sh writes before the reject, in its order (a test holds them equal): dbt_runner's, then those of db/flyway/migrate.py's
# MIGRATOR_ROLE, dt/db's ENGINE_ROLE (tests hold both names equal) and DBT_DEV_ROLE; then the Terraform state's two roles, to the database
# terraform_state alone (infra/terraform/state_database.sql; decision 0088: terraform.yml's apply and drift plan reach it from the runner pool).
# `record admit-tcp-roles` (#552, #807, #808, #1415) inserts each one a record's pg_hba.conf lacks before the line that rejects every other TCP
# connection, on a record whose pg_hba.conf predates it; promote.yml's deploy runs it before Flyway, so a merged line reaches pgdt-db with the
# next promotion.
TCP_ROLE_LINES = ("host all dbt_runner all scram-sha-256", "host all pgdt_migrator all scram-sha-256", "host all pgdt_engine all scram-sha-256",
                  f"host all {DBT_DEV_ROLE} all scram-sha-256", "host terraform_state terraform_rw all scram-sha-256",
                  "host terraform_state terraform_ro all scram-sha-256")
HBA_REJECT = "host all all all reject"
HBA_WRITE = 'umask 077 && cat > "$1.pgdt-new" && mv "$1.pgdt-new" "$1"'   # as postgres in the container: the new text from stdin, renamed into place


@dataclasses.dataclass(frozen=True)
class Profile:
    """One target of the dump. Only devdb swaps; the record restores into an empty slot and never replaces anything."""
    verb: str             # archive_warehouse.py's word for it
    tag: str              # the dump's name: <db>_<tag>_<stamp>.dump
    container: str        # the container that serves (devdb: also its alias on the network and the host in ci_dsn)
    network: str
    volumes: tuple        # devdb: two, in turn; record: one
    unit: str             # the user unit that starts the container (conf/deploy/host_tasks.yaml, user_host_services)
    dir_env: str          # the environment variable that names another secrets folder
    dir_default: tuple    # the secrets folder, under the account's home
    dumps: str            # the dump folder, under the ESI account's home
    label: str
    swap: bool            # a new copy beside the live one, swapped in on its check line
    publish: tuple        # docker create's --publish values
    settings: tuple       # lasting server settings, `-c` each
    init: tuple           # (file of INIT, its name in INITDB), run by the image's entrypoint in the order of the names
    passwords: tuple      # (file of the secrets folder, the container's environment variable), each made once and kept
    checks: tuple         # the lines the log must hold before the copy is trusted; the first carries the number of tables
    majors: tuple         # the PostgreSQL majors (SERVERS) `restore --pg-major` may take; the first is the default
    login: tuple = ()     # roles the roles file gives LOGIN whatever the source had (roles_sql): the record's dbt_runner

    @property
    def dump_name(self):
        return re.compile(rf"^\w+_{self.tag}_\d{{8}}_\d{{6}}\.dump$")


DEVDB = Profile(verb="devdb", tag="dev", container="pgdt-dev-db", network="pgdt-dev", volumes=("pgdt-dev-db-a", "pgdt-dev-db-b"),
                unit="pgdt-dev-db.service", dir_env="PGDT_DEV_DB_DIR", dir_default=(".config", "pgdt", "dev-db"), dumps="pgdt/setup/devdb",
                label="pgdt.dev-db=true", swap=True, publish=(), settings=(),
                init=(("restore.sh", "30_restore.sh"), ("check.sql", "40_check.sql")),
                passwords=(("superuser", "POSTGRES_PASSWORD"), (CI_ROLE, "PGDT_CI_RO_PASSWORD")), checks=(CHECK_PASSED,),
                majors=(DEFAULT_MAJOR, "16"))
RECORD = Profile(verb="record", tag="record", container="pgdt-db", network="pgdt-svc", volumes=("pgdt-db-data",),
                 unit="pgdt-db.service", dir_env="PGDT_DB_DIR", dir_default=(".config", "pgdt", "db"), dumps="pgdt/setup/record",
                 label="pgdt.db=true", swap=False, publish=("127.0.0.1:15432:5432",), settings=RECORD_SETTINGS,
                 init=(("record_hba.sh", "10_record_hba.sh"), ("restore.sh", "30_restore.sh"), ("check.sql", "40_check.sql"),
                       ("record_check.sql", "50_record_check.sql")),
                 passwords=(("superuser", "POSTGRES_PASSWORD"), (DBT_ROLE, "PGDT_DBT_RUNNER_PASSWORD")),
                 checks=(CHECK_PASSED, RECORD_PASSED), majors=("16",), login=(DBT_ROLE,))
PROFILES = {p.verb: p for p in (DEVDB, RECORD)}
# The drill's three names in the handoff folder, <db>_dev_<stamp>.dump, .globals.sql and .json, and their .partial forms: the only files it
# writes or removes there.
HANDOFF_FILE = re.compile(rf"^\w+_{DEVDB.tag}_\d{{8}}_\d{{6}}(\.dump|{re.escape(w.GLOBALS_SUFFIX)}|\.json)(\.partial)?$")


def check_toc(text):
    """The number of TABLE entries of a `pg_restore -l` listing. An empty listing, or one with a table in a schema outside
    ALLOWED_SCHEMAS, stops the run; the entries are counted, never printed."""
    entries = [m.group(1) for m in map(TOC_ENTRY.match, text.splitlines()) if m]
    if not entries:
        w.stop("the dump's table of contents has no entry: it is not a dump of the warehouse")
    outside = [m.group(1) for m in map(TOC_ANY_TABLE.match, entries) if m and m.group(1) not in ALLOWED_SCHEMAS]
    if outside:
        w.stop(f"the dump's table of contents has {len(outside)} table entries outside the allowlist of schemas: refused")
    return sum(1 for e in entries if TOC_TABLE.match(e))


def restore_list(text):
    """The list (pg_restore --use-list) restore.sh restores with: a `pg_restore -l` listing with its `SCHEMA - public` entry commented out
    (`;`). A dump of named schemas has no DATABASE entry, so restore.sh makes the database itself, from template0, and that database has
    public already: its CREATE SCHEMA public would stop the restore (`schema "public" already exists`, a record restore,
    2026-12-04). public's comment and grants stay in the list and apply to that schema; pg_dump writes its grants as changes from the
    initial privileges, which template0's public has (dropping public for the dump to make it again would lose those). A listing with
    more than one such entry stops the run."""
    lines = text.splitlines()
    public = [i for i, line in enumerate(lines) if (m := TOC_ENTRY.match(line)) and TOC_PUBLIC.match(m.group(1))]
    if len(public) > 1:
        w.stop(f"the dump's table of contents has {len(public)} entries that create the schema public: refused, nothing was made")
    return "\n".join(f";{line}" if i in public else line for i, line in enumerate(lines)) + "\n"


def check_guard(text):
    """The rows of guard.sql, `<kind>|<what>` each: any row stops the run, naming every reason (objects outside the withheld schemas only)."""
    rows = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if rows:
        w.stop(f"the guard refuses the dump ({len(rows)} reasons; nothing was dumped): " + "; ".join(r.replace("|", ": ", 1) for r in rows))


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ---- the restore drill (pgdt-svc): the dump of its copy, handed to the development account


def guard_query():
    """guard.sql with its three placeholders bound by psycopg.sql, each list as one comma-separated literal."""
    from psycopg import sql
    lists = {"allowed": ALLOWED_SCHEMAS, "withheld": WITHHELD_SCHEMAS, "extensions": EXTENSIONS}
    return sql.SQL((INIT / "guard.sql").read_text(encoding="utf-8")).format(**{k: sql.Literal(",".join(v)) for k, v in lists.items()})


def handoff_dir():
    """The handoff folder: the host setting PGDT_DEVDB_HANDOFF_DIR, else HANDOFF_DIR, the same path for the drill (run as pgdt-svc) and
    the development account's pull. No such folder: the run stops, before the drill restores anything."""
    from dt import paths
    folder = pathlib.Path(paths.setting(HANDOFF_SETTING, required=False) or HANDOFF_DIR)
    if not folder.is_dir():
        w.stop(f"no handoff folder {folder} ({HANDOFF_SETTING} in {paths.host_env_file()}, else {HANDOFF_DIR}): an administrator makes it "
               f"once for pgdt-svc, whose `install_user_env.sh --role svc` prints the command")
    return folder


def partial(path):
    return path.with_name(path.name + ".partial")


def place(path, mode=SHARED):
    """<path>.partial given `mode` and only then renamed to `path`: no reader sees a file half written, or one it may not read."""
    os.chmod(partial(path), mode)
    os.replace(partial(path), path)


def prune(folder, keep=None):
    """The handoff folder's .partial files of the drill's names removed and, with `keep` (a dump's name), every other file of those names;
    a file of any other name is left alone."""
    for p in folder.iterdir():
        m = HANDOFF_FILE.match(p.name)
        if m and (m.group(2) or (keep and not p.name.startswith(keep + "."))):
            p.unlink()


def dump(s, folder, name, log, sql):
    """Steps 0 to 3 of the drill into `folder`, from the database s["db"] of the container s["container"], as s["user"]. `sql(text)` returns the
    rows of a statement run there (the drill's wh_sql, in its copy). Returns (dump, roles, the number of tables), both checked and in place."""
    container, user, db = s["container"], s["user"], s["db"]
    in_dump, in_roles = f"/tmp/{name}.dump", f"/tmp/{name}{w.GLOBALS_SUFFIX}"
    dump_file, roles_file = folder / f"{name}.dump", folder / f"{name}{w.GLOBALS_SUFFIX}"
    check_guard(sql(guard_query().as_string(None)))
    try:
        w.run(w.dump_argv(container, user, db, in_dump, schemas=ALLOWED_SCHEMAS, extensions=EXTENSIONS), w.TIMEOUT["pg_dump"], "pg_dump")
        tables = check_toc(w.run(["docker", "exec", container, "pg_restore", "-l", in_dump], TIMEOUT["toc"], "pg_restore -l (the table of contents)"))
        w.run(w.globals_argv(container, user, db, in_roles), w.TIMEOUT["pg_dumpall"], "pg_dumpall --globals-only (the roles)")
        w.run(["docker", "cp", f"{container}:{in_roles}", str(partial(roles_file))], w.TIMEOUT["docker cp"], "docker cp of the roles")
        roles = w.check_globals(partial(roles_file))
        w.run(["docker", "cp", f"{container}:{in_dump}", str(partial(dump_file))], w.TIMEOUT["docker cp"], "docker cp of the dump")
    finally:
        try:
            w.run(["docker", "exec", container, "rm", "-f", in_dump, in_roles], w.TIMEOUT["rm"], "removing the dump and the roles inside the container")
        except w.Failure as e:
            log(f"warning: {e}", err=True)
    w.at_least(partial(dump_file), 1, "the dump")
    for f in (roles_file, dump_file):                                # the roles first: a dump in place always has its roles beside it
        place(f)
    log(f"dump of {len(ALLOWED_SCHEMAS)} allowed schemas: {tables} tables in its table of contents, none outside the allowlist; roles: {roles} {w.ROLE_STATEMENT}, no passwords")
    return dump_file, roles_file, tables


def handoff(folder, container, sql, backup, replay, log, stamp=None, clock=time.monotonic):
    """The drill's dump of its copy (db/pub/restore_drill.py --devdb-dump, run only once the copy came back whole): dump() into `folder`, then the
    manifest, then the older files of the drill's names removed. `backup` is the restored backup of `pgbackrest info`, `replay` the copy's last
    replayed transaction in epoch seconds ("" when none was replayed: the backup's stop time then). Returns the manifest."""
    start, name = clock(), f"{DEFAULT_DB}_{DEVDB.tag}_{stamp or time.strftime(STAMP)}"
    as_of = datetime.datetime.fromtimestamp(float(replay or backup["timestamp"]["stop"]), datetime.UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    prune(folder)
    try:
        dump_file, roles_file, tables = dump({"container": container, "db": DEFAULT_DB, "user": SUPERUSER}, folder, name, log, sql)
        newest = dict(ln.split("|", 1) for ln in sql(NEWEST_MIGRATION_SQL).splitlines() if "|" in ln).get("newest", "")
        manifest = {"files": [{"name": f.name, "bytes": f.stat().st_size, "sha256": sha256(f)} for f in (dump_file, roles_file)],
                    "tables": tables, "backup": backup["label"], "as_of": as_of, "newest_migration": newest}
        partial(folder / f"{name}.json").write_text(json.dumps(manifest, indent=1) + "\n", encoding="utf-8")
        place(folder / f"{name}.json")
    finally:
        prune(folder)
    prune(folder, keep=name)
    log(f"devdb dump: {clock() - start:.0f} s")
    log(f"devdb dump {name} written: as of {as_of} UTC, newest migration {newest}, {tables} tables")
    return manifest


# ---- the ESI account: pull


def newest_manifest(folder):
    """The newest <db>_dev_<stamp>.json of `folder`; None when it holds none."""
    found = sorted(p for p in folder.glob("*.json") if (m := HANDOFF_FILE.match(p.name)) and not m.group(2)) if folder.is_dir() else []
    return found[-1] if found else None


def dump_room(folder, size):
    """The room the drill's space check adds for a dump into `folder`: twice the bytes of the files its newest manifest lists, or `size`, the
    newest backup's database size, when it holds no manifest."""
    found = newest_manifest(folder)
    return size if found is None else 2 * sum(f["bytes"] for f in json.loads(found.read_text(encoding="utf-8"))["files"])


def pull(args, log):
    """`devdb pull`: the drill's newest dump, when the live copy is not already from it, copied out of the handoff folder, held to its manifest's
    sha256 and restored (run_restore); <secrets>/source records it only after the swap. A failure leaves the live copy as it is."""
    handoff_folder = handoff_dir()
    found = newest_manifest(handoff_folder)
    if found is None:
        w.stop(f"no <db>_{DEVDB.tag}_<stamp>.json in {handoff_folder}: the restore drill has handed over no dump yet")
    manifest = json.loads(found.read_text(encoding="utf-8"))
    keys = private_dir(secrets_dir())
    if (keys / SOURCE).is_file() and (keys / SOURCE).read_text(encoding="utf-8").strip() == found.name:
        return f"nothing new: the copy is {found.name}, as of {manifest['as_of']}"
    folder = private_dir(pathlib.Path(args.dir or pathlib.Path.home() / DEVDB.dumps))
    for entry in manifest["files"]:
        target = folder / entry["name"]
        if not HANDOFF_FILE.match(target.name) or entry["name"] != target.name:
            w.stop(f"{found.name} names {entry['name']!r}, which is not a file of the drill's dump")
        shutil.copyfile(handoff_folder / entry["name"], partial(target))
        if sha256(partial(target)) != entry["sha256"]:
            partial(target).unlink()
            w.stop(f"the copy of {entry['name']} is not the file {found.name} names (sha256 differs: the drill may have replaced it); "
                   f"the live copy is as it was, and the next hour tries again")
        place(target, 0o600)
    shutil.copyfile(found, partial(folder / found.name))
    place(folder / found.name, 0o600)
    done = run_restore(args, log)
    write_private(keys / SOURCE, found.name + "\n")
    return done


# ---- the ESI account: restore


def other_volume(live, volumes=DEVDB.volumes):
    """devdb's volume for the next copy: the one of `volumes` that is not `live` (the first when nothing is live)."""
    if live not in (None, *volumes):
        w.stop(f"the live volume is recorded as {live!r}, which is not one of {volumes}: fix or remove the record `live`")
    return volumes[1] if live == volumes[0] else volumes[0]


def roles_sql(text, login=()):
    """The roles file less `CREATE ROLE postgres;` (the image makes its bootstrap superuser, and the entrypoint's psql stops on any
    error), with LOGIN for each role of `login` in its attributes line, where the source may have NOLOGIN: the E13 freeze makes
    dbt_runner NOLOGIN on the Windows warehouse (db/e13_freeze.py), and the record's dbt_runner must log in. No role is added or
    removed; a role of `login` the file does not hold stops the run."""
    out, given = [], set()
    for ln in text.splitlines(keepends=True):
        if ln.strip() == "CREATE ROLE postgres;":
            continue
        m = ROLE_ATTRIBUTES.match(ln)
        if m and m.group(1) in login:
            ln = re.sub(r"\bNOLOGIN\b", "LOGIN", ln)
            given.add(m.group(1))
        out.append(ln)
    missing = [r for r in login if r not in given]
    if missing:
        w.stop(f"the roles file has no role {', '.join(missing)} to give LOGIN: refused, nothing was made")
    return "".join(out)


def secrets_dir(profile=DEVDB, environ=None, home=None):
    environ = os.environ if environ is None else environ
    return pathlib.Path(environ.get(profile.dir_env) or pathlib.Path(home or pathlib.Path.home()).joinpath(*profile.dir_default))


def private_dir(path):
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(path, 0o700)                         # mkdir's mode is cut by the umask, and a folder that exists keeps its own
    return path


def write_private(path, text, mode=0o600):
    """Writes `text` to `path` with `mode` (0600 unless the runner's files, 0644) from its first byte, through a temporary file renamed over it."""
    tmp = path.with_name(path.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.chmod(tmp, mode)
    os.replace(tmp, path)


def runner_files(keys, log):
    """<secrets>/runner/dsn and pgpass, the read-only role's two files for the database runners (the module's docstring), written from
    ci_dsn and the role's password; nothing is printed. Refused while the secrets folder lets other accounts in, since it is all that keeps
    them from these 0644 files, and before a first restore has made ci_dsn."""
    if os.name == "posix" and keys.stat().st_mode & 0o077:
        w.stop(f"{keys} has mode {keys.stat().st_mode & 0o777:o}, which lets other accounts in: chmod 700 it before the runner's files go in it")
    dsn_file = keys / "ci_dsn"
    if not dsn_file.is_file() or not (keys / CI_ROLE).is_file():
        w.stop(f"{keys} holds no ci_dsn or {CI_ROLE}: a restore makes both (`devdb restore`)")
    dsn = (dsn_file.read_text(encoding="utf-8").splitlines() or [""])[0].strip()
    secret = (keys / CI_ROLE).read_text(encoding="utf-8").strip()     # never made here: a new one would not be the server's
    if not dsn or not secret:
        w.stop(f"ci_dsn or {CI_ROLE} in {keys} is empty: a restore writes both")
    secret = secret.replace("\\", "\\\\").replace(":", "\\:")         # pgpass's own escapes
    folder = keys / RUNNER
    folder.mkdir(exist_ok=True)
    os.chmod(folder, 0o755)
    write_private(folder / RUNNER_FILES[0], dsn + "\n", 0o644)
    write_private(folder / RUNNER_FILES[1], f"{DEVDB.container}:5432:*:{CI_ROLE}:{secret}\n", 0o644)
    extra = sorted(p.name for p in folder.iterdir() if p.name not in RUNNER_FILES)
    if extra:
        log(f"warning: {folder} holds {len(extra)} other entries; the scaler refuses to mount it until only {' and '.join(RUNNER_FILES)} are left", err=True)
    log(f"the database runners' files are in {folder} ({' and '.join(RUNNER_FILES)}; the scaler mounts the folder read-only)")


def password(path):
    """The password in `path`, made and written (0600) when there is none."""
    if path.is_file() and path.read_text(encoding="utf-8").strip():
        os.chmod(path, 0o600)
        return path.read_text(encoding="utf-8").strip()
    value = secrets.token_urlsafe(32)
    write_private(path, value + "\n")
    return value


def dump_pair(folder, profile=DEVDB):
    """The newest <db>_<tag>_<stamp>.dump of `folder`, its roles file beside it, and the database's name its file name carries."""
    dumps = sorted(p for p in folder.glob("*.dump") if profile.dump_name.match(p.name)) if folder.is_dir() else []
    if not dumps:
        w.stop(f"no <db>_{profile.tag}_<stamp>.dump in {folder}" + (" (`devdb pull` puts it there)" if profile.swap else ""))
    roles = dumps[-1].with_name(dumps[-1].name[:-len(".dump")] + w.GLOBALS_SUFFIX)
    if not roles.is_file():
        w.stop(f"{dumps[-1].name} has no roles file {roles.name} beside it")
    return dumps[-1], roles, dumps[-1].name.rsplit(f"_{profile.tag}_", 1)[0]


class Docker:
    """The account's docker CLI through archive_warehouse.run."""

    def __init__(self, exe):
        self.exe = exe

    def __call__(self, *args, timeout=TIMEOUT["docker"], what=None, **kw):
        return w.run([self.exe, *args], timeout, what or f"docker {args[0]}", **kw)

    def ok(self, *args):
        """True when the command exits 0 (an inspect of what may not exist)."""
        try:
            self(*args)
            return True
        except w.Failure:
            return False

    def remove(self, container, volume, log, fatal=False):
        """Removes `container` and `volume` when they exist: only NEXT and the volume that is not live, or the record's container and
        volume that this very run made into an empty slot, are ever passed. With `fatal` (before a restore), a removal that fails, or
        either still there after it, stops the run: a volume that exists would be mounted as it is, and the image's entrypoint skips its
        init files, and so the checks, on a data folder it finds already made."""
        for probe, removal in ((("container", "inspect", container), ("rm", "-f", container)), (("volume", "inspect", volume), ("volume", "rm", volume))):
            if self.ok(*probe) and not self.ok(*removal):
                if fatal:
                    w.stop(f"docker {' '.join(removal)} failed: remove it by hand; the live copy is as it was")
                log(f"warning: docker {' '.join(removal)} failed: remove it by hand", err=True)
            if fatal and self.ok(*probe):
                w.stop(f"{probe[0]} {probe[-1]} is still there after its removal: remove it by hand; the live copy is as it was")


def systemctl(*args):
    """True when `systemctl --user <args>` exits 0; False when it fails or there is no systemctl."""
    exe = shutil.which("systemctl")
    if not exe:
        return False
    try:
        w.run([exe, "--user", *args], TIMEOUT["docker"], f"systemctl --user {args[0]}")
        return True
    except w.Failure:
        return False


def prepare(docker, log, profile=DEVDB, server=None):
    """Docker answers; the server's image (default: the profile's first major), built from db/Dockerfile for its major when it is absent
    (db/build_image.py: the base and digest of db/base_images.json, no cache); the profile's network, made when it is absent."""
    import build_image
    server = server or SERVERS[profile.majors[0]]
    docker("version", "--format", "{{.Server.Version}}", what="docker version (the Docker daemon does not answer)")
    if not docker.ok("image", "inspect", server.image):
        log(f"building {server.image} from db/Dockerfile (PostgreSQL {server.major})")
        docker(*build_image.command(server.major, server.image)[1:], timeout=TIMEOUT["build"], what=f"docker build {server.image}")
    if not docker.ok("network", "inspect", profile.network):
        docker("network", "create", "--label", profile.label, profile.network)
        log(f"network {profile.network} made")


def live_volume(docker, record):
    """devdb's live volume as `record` holds it; the live container, when there is one, must be mounted on that very volume."""
    live = record.read_text(encoding="utf-8").strip() if record.is_file() else None
    if docker.ok("container", "inspect", DEVDB.container):
        mounted = docker("container", "inspect", "--format", "{{range .Mounts}}{{.Name}} {{end}}", DEVDB.container).split()
        if live not in mounted:
            w.stop(f"{DEVDB.container} is mounted on {mounted}, and {record} records {live!r}: fix the record before a rebuild")
    return live


def empty_slot(docker, profile):
    """The record's slot is empty: neither its container nor its volume exists. Anything there refuses the run before anything is made,
    since the record restores only into an empty slot and never replaces or swaps."""
    taken = [f"the {kind} {name}" for kind, name in (("container", profile.container), ("volume", profile.volumes[0]))
             if docker.ok(kind, "inspect", name)]
    if taken:
        w.stop(f"{' and '.join(taken)} already exist: the warehouse of record restores only into an empty slot, and never swaps; "
               f"nothing was made (RUNBOOK, \"Warehouse of record on ESI\", the rollback, clears the slot)")


def wait_initialised(docker, target=NEXT, sleep=time.sleep, clock=time.monotonic):
    """Until `target` answers on TCP, which its server does only after every init file passed; an exited container is a failure. A container
    still `created` is starting: `systemctl --user start` returns before `docker start -a` has run it (the record upgrade of 2026-12-10 stopped
    on that state while its server came up a second later)."""
    end = clock() + TIMEOUT["restore"]
    while True:
        status = docker("container", "inspect", "--format", "{{.State.Status}} {{.State.ExitCode}}", target).split()
        if status[:1] not in (["running"], ["created"]):
            w.stop(f"the restore in {target} ended ({' '.join(status) or 'no state'}) before its server answered")
        if docker.ok("exec", target, "pg_isready", "-q", "-h", "127.0.0.1", "-p", "5432"):
            return
        if clock() > end:
            w.stop(f"the restore in {target} did not finish in {TIMEOUT['restore']} s")
        sleep(POLL_S)


def logs_dir():
    return pathlib.Path.home().joinpath(*LOGS)


def save_log(docker, hide, log, target=NEXT, profile=DEVDB):
    """The new container's log (its server and the init files), passwords cut out, into ~/pgdt/logs with mode 0600. Returns its last
    check line."""
    if not docker.ok("container", "inspect", target):
        return ""
    try:
        text = docker("logs", target, merge=True)
    except w.Failure as e:
        log(f"warning: {e}", err=True)
        return ""
    for secret in hide:
        text = text.replace(secret, "***")
    folder = logs_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{profile.tag}-db-{time.strftime(STAMP)}.log"
    write_private(path, text)
    log(f"the log of {target} is {path}")
    return next((ln.strip() for ln in reversed(text.splitlines()) if CHECK_LINE.search(ln)), "")


def restore(docker, dump_file, roles, db, keys, log, jobs=JOBS, sleep=time.sleep, clock=time.monotonic, profile=DEVDB, server=None, as_of=None):
    """Steps 2 and 3 of the ESI account. devdb: into NEXT on the volume that is not live. record: into the profile's container on its
    one volume, which must not exist yet. Either on `server`'s image (default: the profile's first major), the volume at its mount and its
    PGDATA. `as_of` (devdb's) reaches the container by environment name, AS_OF_ENV. Returns (the container, its volume, the live volume or None,
    the number of tables). A failure saves the container's log, removes the container and the volume this run made, and raises Failure."""
    server = server or SERVERS[profile.majors[0]]
    if profile.swap:
        live = live_volume(docker, keys / "live")
        target, volume = NEXT, other_volume(live, profile.volumes)
    else:
        empty_slot(docker, profile)
        live, target, volume = None, profile.container, profile.volumes[0]
    w.check_globals(roles)
    with open(dump_file, "rb") as f:
        toc = docker("run", "--rm", "-i", "--network", "none", server.image, "pg_restore", "-l", stdin=f, timeout=TIMEOUT["toc"],
                     what="pg_restore -l (the table of contents)")
    tables = check_toc(toc)
    rest_list = restore_list(toc)
    roles_text = roles_sql(roles.read_text(encoding="utf-8", errors="replace"), profile.login)
    if profile.swap:
        docker.remove(NEXT, volume, log, fatal=True)   # what a failed or killed run left; never the live ones
    env = {name: password(keys / secret) for secret, name in profile.passwords}
    named = {**env, **({AS_OF_ENV: as_of} if as_of else {})}       # the passwords and as_of, each by name; only the passwords are cut from logs
    init_roles = dump_file.with_name("roles.sql")
    init_roles.write_text(roles_text, encoding="utf-8", newline="\n")
    rest = dump_file.with_name("restore.list")
    rest.write_text(rest_list, encoding="utf-8", newline="\n")
    # The init files are staged beside the dump as well: a checkout made under umask 077 holds them as 0600, docker cp keeps the mode,
    # and the entrypoint, running as the server's account, then cannot read them (the first run on ESI, 2026-12-03).
    staged = [(dump_file.with_name(src), name) for src, name in profile.init]
    for src, _ in profile.init:
        shutil.copyfile(INIT / src, dump_file.with_name(src))
    copies = [(dump_file, DUMP_IN), (rest, RESTORE_LIST_IN), (init_roles, f"{INITDB}/{ROLES_INIT}"), *[(f, f"{INITDB}/{name}") for f, name in staged]]
    for f, _ in copies:
        os.chmod(f, 0o644)                        # docker cp keeps the mode and makes root the owner; the server's account must read them
    log(f"restoring {tables} tables into {target} on the volume {volume} " + (f"(live: {live or 'none'})" if profile.swap else "(an empty slot)")
        + f", pg_restore --jobs {jobs}, PostgreSQL {server.major} ({server.image})")
    try:
        docker("volume", "create", "--label", profile.label, volume)
        docker("create", "--name", target, "--label", profile.label, "--network", profile.network,
               *[a for port in profile.publish for a in ("--publish", port)], "--volume", f"{volume}:{server.mount}", "--env", f"PGDATA={server.pgdata}",
               f"--shm-size={SHM}", *[a for name in named for a in ("--env", name)], "--env", f"PGDT_DEV_DB_NAME={db}",
               "--env", f"PGDT_TOC_TABLES={tables}", "--env", f"PGDT_RESTORE_JOBS={jobs}", server.image, "postgres", *SERVER,
               *[a for setting in profile.settings for a in ("-c", setting)],
               env={**os.environ, **named}, what=f"docker create {target}")
        for src, dst in copies:
            docker("cp", str(src), f"{target}:{dst}", timeout=TIMEOUT["cp"])
        docker("start", target)
        wait_initialised(docker, target, sleep, clock)
        save_log(docker, env.values(), log, target, profile)
    except BaseException as e:
        line = save_log(docker, env.values(), log, target, profile)
        docker.remove(target, volume, log)
        if isinstance(e, w.Failure) and line:
            w.stop(f"{e}: {line}; " + ("the live copy is as it was" if profile.swap else "the slot is empty again"))
        raise
    finally:
        for f in (init_roles, rest, *[f for f, _ in staged]):
            f.unlink(missing_ok=True)
    return target, volume, live, tables


def check_lines(docker, target, tables, profile=DEVDB):
    """The lines of the profile's checks from `target`'s log, the first for as many tables as the table of contents lists; None when one
    is missing. A server that answers is not evidence: only these lines are."""
    text = docker("logs", target, merge=True, what=f"docker logs {target}")
    found = []
    for pattern in profile.checks:
        lines = [m for m in map(pattern.match, (ln.strip() for ln in text.splitlines())) if m]
        if not lines or (pattern.groups and int(lines[-1].group(1)) != tables):
            return None
        found.append(lines[-1].group(0))
    return found


def swap(docker, new, old, keys, db, tables, log):
    """devdb's step 4 of the ESI account: NEXT becomes the live container on `new`; the old container and volume go. Only on the check's
    own line in NEXT's log; `live` is written right after the rename, so the record never names a volume no container is on."""
    live, network, unit = DEVDB.container, DEVDB.network, DEVDB.unit
    lines = check_lines(docker, NEXT, tables)
    if lines is None:
        w.stop(f"the log of {NEXT} has no line `pgdt-dev-db check passed: {tables} tables, ...`: not swapped, the live copy is as it was; "
               f"{NEXT} is left for inspection (the next run removes it)")
    log(lines[0])
    if systemctl("is-active", "--quiet", unit):
        systemctl("stop", unit)
    if docker.ok("container", "inspect", live):
        docker("stop", "--time", "60", live)
        docker("rm", live)
    docker("rename", NEXT, live)
    write_private(keys / "live", new + "\n")
    write_private(keys / "ci_dsn", f"host={live} port=5432 dbname={db} user={CI_ROLE}\n")
    docker("network", "disconnect", network, live)
    docker("network", "connect", "--alias", live, network, live)
    removed = False
    if old and old != new:
        try:
            docker("volume", "rm", old)
            removed = True
        except w.Failure as e:
            log(f"warning: {e}: {live} is live on {new}; remove {old} by hand", err=True)
    started = systemctl("is-enabled", "--quiet", unit) and systemctl("start", unit)
    log(f"{live} is live on {new}" + (f"; {old} removed" if removed else "") + (f"; {unit} started" if started else ""))
    try:                                          # after the swap: a refusal here leaves the live copy as it is and says how to retry
        runner_files(keys, log)
    except w.Failure as e:
        log(f"warning: {e}; the database runners' files are not written: `devdb runner-files` once that is fixed", err=True)


def serve(docker, tables, log, profile=RECORD):
    """The record's step 4: the copy is trusted only on both check lines in its log. Without them the container is stopped, so it never
    serves unchecked, and left for inspection; the slot stays taken until the rollback clears it. Nothing is renamed or swapped."""
    lines = check_lines(docker, profile.container, tables, profile)
    if lines is None:
        docker.ok("stop", "--time", "60", profile.container)
        w.stop(f"the log of {profile.container} lacks a check line (`pgdt-dev-db check passed: {tables} tables, ...` and `pgdt-db record "
               f"check passed: ...`): {profile.container} is stopped and left for inspection, and a new restore refuses until the rollback "
               f"(RUNBOOK, \"Warehouse of record on ESI\") clears the slot")
    for line in lines:
        log(line)


# ---- the ESI account: record upgrade (decision 0062)


def mounts(docker, container):
    """The names of the volumes `container` has mounted."""
    return docker("container", "inspect", "--format", "{{range .Mounts}}{{.Name}} {{end}}", container).split()


def is_running(docker, container):
    return docker("container", "inspect", "--format", "{{.State.Running}}", container).strip() == "true"


def asides(docker, profile=RECORD):
    """The containers `record upgrade` renamed aside, oldest first."""
    pattern = re.compile(rf"^{re.escape(profile.container)}-before-\d{{8}}_\d{{6}}$")
    names = docker("container", "ls", "--all", "--filter", f"name=^{profile.container}-before-", "--format", "{{.Names}}").split()
    return sorted(n for n in names if pattern.match(n))


def running_on(docker, volume):
    """The running containers that have `volume` mounted: two on the one data volume at once would corrupt it."""
    return docker("ps", "--filter", f"volume={volume}", "--format", "{{.Names}}").split()


def docker_root_free(docker):
    """(Docker's data root, its free bytes or None when this account cannot measure it)."""
    root = docker("info", "--format", "{{.DockerRootDir}}").strip()
    try:
        return root, shutil.disk_usage(root).free
    except OSError:
        return root, None


def pitr_key(args):
    """The repository's cipher key from the .env (--env-file, else the host setting PGDT_BACKUP_ENV_FILE); never printed."""
    from dt import paths
    try:
        env_file = args.env_file or paths.setting(w.ENV_FILE_SETTING)
    except paths.Unset as e:
        w.stop(f"{e} (--env-file names another for one run)")
    key = w.read_env(env_file).get(w.KEY_NAME, "")
    if not key:
        w.stop(f"{w.KEY_NAME} is not set in {env_file}: the repository would be unencrypted, which the freshness judge fails")
    return key


def server_of(docker, container):
    """The entry of SERVERS whose image `container` runs; None when it runs another (the pgBackRest image of an earlier upgrade, say)."""
    image = docker("container", "inspect", "--format", "{{.Config.Image}}", container).strip()
    return next((s for s in SERVERS.values() if s.image == image), None)


def upgrade_check(docker, key_reader, log, profile=RECORD):
    """`record upgrade --check`: reports and writes nothing. Returns (the number of blocking problems, the record's Server or None). The
    pgBackRest image is the one of the major the record's container runs, never DEFAULT_MAJOR's."""
    problems, server = 0, None
    volume = profile.volumes[0]
    if docker.ok("container", "inspect", profile.container) and volume in mounts(docker, profile.container):
        log(f"ok: the container {profile.container} exists on {volume}")
        server = server_of(docker, profile.container)
        if server is None:
            problems += 1
            log(f"BLOCKED: {profile.container} runs no server image of db/dev_database.py's SERVERS: it is upgraded already, or made by hand")
        elif server.pitr is None:
            problems += 1
            log(f"BLOCKED: {profile.container} runs PostgreSQL {server.major}, whose pgBackRest image is not pinned yet (db/pgbackrest/Dockerfile)")
            server = None
    else:
        problems += 1
        log(f"BLOCKED: the container {profile.container} does not exist on the volume {volume}")
    if server and docker.ok("image", "inspect", server.pitr):
        log(f"ok: the image {server.pitr} exists")
    elif server:
        problems += 1
        log(f"BLOCKED: the image {server.pitr} does not exist: docker build --build-arg BASE={server.image} -t {server.pitr} "
            f"-f db/pgbackrest/Dockerfile db/pgbackrest/ (RUNBOOK)")
    log(f"ok: the repository volume {PITR_VOLUME} exists" if docker.ok("volume", "inspect", PITR_VOLUME)
        else f"ok: the repository volume {PITR_VOLUME} does not exist and will be made")
    try:
        key_reader()
        log(f"ok: the key {w.KEY_NAME} is readable in the .env")
    except w.Failure as e:
        problems += 1
        log(f"BLOCKED: {e}")
    left = asides(docker, profile)
    if left:
        problems += 1
        log(f"BLOCKED: {left[-1]} is still there from an earlier upgrade: `record upgrade --undo` returns to it, or remove it by hand once the upgrade is trusted")
    root, free = docker_root_free(docker)
    log(f"free space on Docker's data root {root}: " + (f"{free / 2**30:,.1f} GiB" if free is not None else "not measurable by this account"))
    return problems, server


def pitr_create(docker, name, keys, key, server, profile=RECORD):
    """`docker create` of the upgraded warehouse on `server`'s pgBackRest image, its data volume where the server's image mounts it:
    everything the profile gives, the repository volume and the cipher key, and PITR_SETTINGS."""
    env = {secret_env: (keys / secret).read_text(encoding="utf-8").strip() for secret, secret_env in profile.passwords}
    if not all(env.values()):
        w.stop(f"a password file of {keys} is missing or empty: the record's restore made them")
    env[PITR_KEY_ENV] = key
    docker("create", "--name", name, "--label", profile.label, "--network", profile.network,
           *[a for port in profile.publish for a in ("--publish", port)], "--volume", f"{profile.volumes[0]}:{server.mount}",
           "--env", f"PGDATA={server.pgdata}", "--volume", f"{PITR_VOLUME}:{PITR_MOUNT}", f"--shm-size={SHM}", *[a for n in env for a in ("--env", n)],
           server.pitr, "postgres", *SERVER, *[a for s in (*profile.settings, *PITR_SETTINGS) for a in ("-c", s)],
           env={**os.environ, **env}, what=f"docker create {name}")


def stop_for_swap(docker, container, unit, log):
    """The unit stopped, and `container` not running: an upgrade or its undo never has two servers on the one volume."""
    if not systemctl("stop", unit):
        w.stop(f"systemctl --user stop {unit} failed: nothing was changed")
    if docker.ok("container", "inspect", container) and is_running(docker, container):
        docker("stop", "--time", "60", container)
    if docker.ok("container", "inspect", container) and is_running(docker, container):
        w.stop(f"{container} is still running after {unit} stopped: nothing was changed")


def start_unit(docker, unit, volume, log):
    """The unit started, after a last look that nothing runs on the volume."""
    busy = running_on(docker, volume)
    if busy:
        w.stop(f"{', '.join(busy)} runs on {volume}: not started, two servers on one volume would corrupt it")
    if not systemctl("start", unit):
        w.stop(f"systemctl --user start {unit} failed")


# The four settings of PITR_SETTINGS and the server's identifier, one `name=value` row each (a test holds the names to PITR_SETTINGS).
READ_BACK_SQL = ("select name || '=' || setting from pg_settings where name in ('wal_level', 'archive_mode', 'archive_command', 'archive_timeout') "
                 "union all select 'system_identifier=' || system_identifier from pg_control_system()")


def db_text(container, sql, superuser=False):
    """The rows of `sql` read through dt.db (its docker route, the role dt.db gives a session) in `container`, which dt.db is pointed at for this one
    read: a read, never a write. A session with DT_DSN set is refused, since dt.db would then read another server. With `superuser`, through dt.db's
    logged superuser route (DT_DB_SUPERUSER=1, for this one call), logged in ~/pgdt/logs when neither DT_AUDIT_LOG_DIR nor PGDT_STATE_DIR names
    another folder: `record admit-tcp-roles` reads pg_hba_file_rules and calls pg_reload_conf(), which only the superuser may."""
    from dt import db
    if db.dsn():
        w.stop("DT_DSN is set: dt.db would read the server it names, not the record's container; unset it")
    names = ("DT_DB_CONTAINER", *(("DT_DB_SUPERUSER", "DT_AUDIT_LOG_DIR") if superuser else ()))
    saved = {k: os.environ.get(k) for k in names}
    os.environ["DT_DB_CONTAINER"] = container
    if superuser:
        os.environ["DT_DB_SUPERUSER"] = "1"
        if not saved["DT_AUDIT_LOG_DIR"] and not os.environ.get("PGDT_STATE_DIR"):
            os.environ["DT_AUDIT_LOG_DIR"] = str(logs_dir())
    try:
        return db.text(sql)
    except SystemExit as e:                                          # dt.db ends the process on a failed query; here it fails the run
        w.stop(f"dt.db in {container} failed: {e}")
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def read_back(docker, container, log):
    """The four settings and the system identifier, read from the server that serves; any difference stops with the undo's hint."""
    out = db_text(container, READ_BACK_SQL)
    got = {ln.split("=", 1)[0]: ln.split("=", 1)[1] for ln in out.splitlines() if "=" in ln}
    wrong = [f"{s.split('=', 1)[0]} is {got.get(s.split('=', 1)[0])!r}" for s in PITR_SETTINGS if got.get(s.split("=", 1)[0]) != s.split("=", 1)[1]]
    if got.get("system_identifier") != SYSTEM_IDENTIFIER:
        wrong.append("system_identifier is not the warehouse's pin")
    if wrong:
        w.stop("read back: " + "; ".join(wrong))
    log("read back: " + ", ".join(f"{s.split('=', 1)[0]}={s.split('=', 1)[1]}" for s in PITR_SETTINGS) + "; system_identifier equals dbt's pin")


def upgrade(docker, keys, key, log, stamp=None, profile=RECORD, sleep=time.sleep, clock=time.monotonic):
    """The record's container swapped for one on the pgBackRest image, on the same volume: the old one renamed aside and kept, never
    removed here. The data volume is not touched; neither is the repository volume once it exists, and it is made when it does not."""
    problems, server = upgrade_check(docker, lambda: None, log, profile)   # the key is read by the caller; the rest is checked here
    if problems or server is None:
        w.stop(f"{problems} blocking problems (above): nothing was changed")
    stamp = stamp or time.strftime(STAMP)
    old, name, unit, volume = ASIDE.format(container=profile.container, stamp=stamp), profile.container, profile.unit, profile.volumes[0]
    stop_for_swap(docker, name, unit, log)
    docker("rename", name, old)
    log(f"{name} renamed to {old}, kept; `record upgrade --undo` returns to it")
    try:
        if not docker.ok("volume", "inspect", PITR_VOLUME):
            docker("volume", "create", "--label", profile.label, PITR_VOLUME)
            log(f"the repository volume {PITR_VOLUME} made")
        pitr_create(docker, name, keys, key, server, profile)
        start_unit(docker, unit, volume, log)
        wait_initialised(docker, name, sleep, clock)
        read_back(docker, name, log)
    except BaseException as e:
        log(f"FAILED after the rename: {e}; {old} holds the old server: `record upgrade --undo` puts it back", err=True)
        raise
    return old


def undo(docker, log, stamp=None, profile=RECORD, sleep=time.sleep, clock=time.monotonic):
    """The upgrade undone: the new container renamed aside (kept), the newest `-before-` one renamed back, the unit started. Refused
    when both would run on the volume at once. No volume is touched."""
    left = asides(docker, profile)
    if not left:
        w.stop(f"no {profile.container}-before-<stamp> container: there is no upgrade to undo")
    old, volume, name, unit = left[-1], profile.volumes[0], profile.container, profile.unit
    if volume not in mounts(docker, old):
        w.stop(f"{old} is not on the volume {volume}: refused")
    if not docker.ok("container", "inspect", name):
        w.stop(f"the container {name} does not exist: refused, nothing was changed")
    stop_for_swap(docker, name, unit, log)
    if is_running(docker, old):
        w.stop(f"{old} is running: refused, two servers on one volume would corrupt it")
    aside = UPGRADED.format(container=name, stamp=stamp or time.strftime(STAMP))
    docker("rename", name, aside)
    docker("rename", old, name)
    log(f"{name} renamed to {aside}, kept; {old} renamed back to {name}")
    start_unit(docker, unit, volume, log)
    wait_initialised(docker, name, sleep, clock)
    return aside


def hba_rule_sql():
    """record_check.sql's rule for pg_hba.conf, the body of its CTE hba, read from the file so that the init check and this read-back are one
    rule: a query of one row and one column, what is wrong with pg_hba_file_rules, empty when it is as the record needs it."""
    text = (INIT / "record_check.sql").read_text(encoding="utf-8").replace("\r\n", "\n")
    m = re.search(r"\n\), hba AS \(\n(.*?)\n\)\nSELECT ", text, re.S)
    if not m:
        w.stop("record_check.sql has no CTE hba followed by its SELECT: the read-back of pg_hba.conf cannot be built")
    return m.group(1) + ";\n"


def _tcp_roles():
    """The roles of TCP_ROLE_LINES as prose, in their order: 'a, b, c and d'."""
    roles = [line.split()[2] for line in TCP_ROLE_LINES]
    return ", ".join(roles[:-1]) + " and " + roles[-1]


def with_tcp_role_lines(text):
    """(text, inserted): pg_hba.conf's `text` with each line of TCP_ROLE_LINES that is not there before the first HBA_REJECT line inserted
    before it, and the lines inserted, in TCP_ROLE_LINES' order; `text` itself and () when every line is there already. A line goes just
    before the first of the lines after it in TCP_ROLE_LINES that is there, else just before the reject, so the file keeps record_hba.sh's
    order. Lines compare with their blanks collapsed. A file with no reject line, or with one of the lines only after it, is not the one
    record_hba.sh wrote: refused, nothing written."""
    lines = text.splitlines()
    norm = [" ".join(line.split()) for line in lines]
    if HBA_REJECT not in norm:
        w.stop(f"pg_hba.conf has no line `{HBA_REJECT}`: it is not the file record_hba.sh wrote; nothing was changed")
    before = norm[:norm.index(HBA_REJECT)]
    late = [line for line in TCP_ROLE_LINES if line not in before and line in norm]
    if late:
        w.stop(f"pg_hba.conf has `{late[0]}` after the reject, where it admits nothing: a person decides; nothing was changed")
    inserted = tuple(line for line in TCP_ROLE_LINES if line not in before)
    if not inserted:
        return text, ()
    for line in reversed(inserted):              # the last first: each one's successors in TCP_ROLE_LINES are then in place
        after = [norm.index(n) for n in TCP_ROLE_LINES[TCP_ROLE_LINES.index(line) + 1:] if n in norm[:norm.index(HBA_REJECT)]]
        at = min(after) if after else norm.index(HBA_REJECT)
        lines.insert(at, line)
        norm.insert(at, line)
    return "\n".join(lines) + "\n", inserted


def admit_tcp_roles(docker, container, log, sql):
    """Admit the roles of TCP_ROLE_LINES over TCP on the warehouse of record in `container` (#552's pgdt_migrator, #807's pgdt_engine, #808's
    dbt_dev_runner): insert
    each line the pg_hba.conf the server names (SHOW hba_file) lacks before the reject, in record_hba.sh's order, as postgres in the
    container, reload the configuration, and read the file back through pg_hba_file_rules with record_check.sql's rule. The lines inserted,
    () when every one was there already (then nothing is written; the reload changes nothing). A read-back that fails puts the old text
    back, reloads again and stops. `docker` is a Docker; `sql(statement)` returns what the statement prints, run as the superuser in
    `container`: for pgdt-db (`record admit-tcp-roles`) dt.db's logged superuser route (db_text), for db/pub/restore_drill.py's copy
    pgdt_wh_drill (the handover rehearsal) the drill's own session. Undo, as postgres in the container, for each line the log names as
    inserted: sed -i '/^<the line>$/d' "$PGDATA/pg_hba.conf", then psql -XAtc 'SELECT pg_reload_conf()'"""
    def write(text):
        docker("exec", "-i", "-u", "postgres", container, "sh", "-c", HBA_WRITE, "sh", path, feed=text.encode("utf-8"), what=f"writing {path} in {container}")

    path = sql("SHOW hba_file;").strip()
    if not path.startswith("/"):
        w.stop(f"SHOW hba_file in {container} returned {path!r}, not a path")
    old = docker("exec", "-u", "postgres", container, "cat", path, what=f"reading {path} in {container}")
    new, inserted = with_tcp_role_lines(old)
    if inserted:
        write(new)
        log(f"{path} in {container}: " + ", ".join(f"`{line}`" for line in inserted) + f" inserted before `{HBA_REJECT}`")
    else:
        log(f"{path} in {container}: every line of TCP_ROLE_LINES is there before the reject already; the file is unchanged")
    sql("SELECT pg_reload_conf();")
    problems = sql(hba_rule_sql()).strip()
    if problems:
        if inserted:
            write(old)
            sql("SELECT pg_reload_conf();")
        w.stop(f"pg_hba.conf in {container}, read back through pg_hba_file_rules: {problems}" + ("; the old file is back and reloaded" if inserted else ""))
    log(f"read back through pg_hba_file_rules in {container}: no line in error; over TCP {_tcp_roles()} alone, "
        f"by scram-sha-256, then the reject")
    return inserted


def esi_docker(args):
    if hasattr(os, "getuid"):                    # rootless Docker's socket, when the ssh session did not set it
        runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        os.environ.setdefault("DOCKER_HOST", f"unix://{runtime}/docker.sock")
    return Docker(args.docker or shutil.which("docker") or str(pathlib.Path.home() / "bin" / "docker"))


def run_upgrade(args, log, profile=RECORD):
    docker = esi_docker(args)
    docker("version", "--format", "{{.Server.Version}}", what="docker version (the Docker daemon does not answer)")
    if args.undo:
        aside = undo(docker, log, profile=profile)
        return f"{profile.container} is the container before the upgrade again; the new one is kept as {aside}; no volume was touched"
    if args.check:
        problems, _server = upgrade_check(docker, lambda: pitr_key(args), log, profile)
        if problems:
            w.stop(f"{problems} blocking problems (above)")
        return "nothing was written"
    keys = secrets_dir(profile)
    old = upgrade(docker, keys, pitr_key(args), log, profile=profile)
    return (f"{profile.container} runs on its pgBackRest image with WAL archiving on; the old container is kept as {old}; next: "
            f"pgbackrest stanza-create, check, the first full backup (RUNBOOK)")


def run_admit_tcp_roles(args, log, profile=RECORD):
    docker = esi_docker(args)
    docker("version", "--format", "{{.Server.Version}}", what="docker version (the Docker daemon does not answer)")
    from dt.db import retired_names
    if retired_names.live(profile.container) != profile.container:   # docker and dt.db must reach the one container
        w.stop(f"dt.db reaches {profile.container} as {retired_names.live(profile.container)} on this host (PGDT_DB_CONTAINER_NAME): refused")
    inserted = admit_tcp_roles(docker, profile.container, log, lambda sql: db_text(profile.container, sql, superuser=True))
    return (f"{profile.container} admits {_tcp_roles()} over TCP by scram-sha-256" +
            ("" if inserted else "; nothing was changed") +
            "; next: the migrator's password and DSN file, then Flyway (RUNBOOK, \"Migrations through Flyway\")")


def run_restore(args, log, profile=DEVDB):
    if hasattr(os, "getuid"):                    # rootless Docker's socket, when the ssh session did not set it
        runtime = os.environ.get("XDG_RUNTIME_DIR") or f"/run/user/{os.getuid()}"
        os.environ.setdefault("DOCKER_HOST", f"unix://{runtime}/docker.sock")
    folder = pathlib.Path(args.dir or pathlib.Path.home() / profile.dumps)
    if os.name == "posix" and folder.is_dir() and folder.stat().st_mode & 0o077:
        w.stop(f"{folder} has mode {folder.stat().st_mode & 0o777:o}, which lets other accounts in: chmod 700 it (`pull` makes it so)")
    dump_file, roles, db = dump_pair(folder, profile)
    from dt.db import retired_names
    if not profile.swap and db not in retired_names.names_of(DEFAULT_DB):   # either name until the rename (#1373: PGDT_DB_NAME)
        w.stop(f"{dump_file.name} is a dump of {db}; the warehouse of record is the database {' or '.join(sorted(retired_names.names_of(DEFAULT_DB)))}")
    manifest, as_of = dump_file.with_name(dump_file.name[:-len(".dump")] + ".json"), None
    if profile.swap:                              # devdb's copy carries the time it is as of, which only the drill's manifest gives
        as_of = json.loads(manifest.read_text(encoding="utf-8")).get("as_of") if manifest.is_file() else None
        if not as_of:
            w.stop(f"{dump_file.name} has no manifest {manifest.name} with its as_of beside it: refused (`devdb pull` copies the drill's three files)")
    keys = private_dir(secrets_dir(profile))
    docker = Docker(args.docker or shutil.which("docker") or str(pathlib.Path.home() / "bin" / "docker"))
    server = SERVERS[args.pg_major or profile.majors[0]]
    prepare(docker, log, profile, server)
    target, volume, live, tables = restore(docker, dump_file, roles, db, keys, log, args.jobs, profile=profile, server=server, as_of=as_of)
    if profile.swap:
        swap(docker, volume, live, keys, db, tables, log)
    else:
        serve(docker, tables, log, profile)
    for p in (dump_file, roles, manifest):        # this run's files only; another dump in the folder is not this run's to remove
        p.unlink(missing_ok=True)
    if profile.swap:
        return f"{profile.container} serves {db} on the network {profile.network}; this run's dump files are removed"
    return (f"{profile.container} serves {db} on {', '.join(p.rsplit(':', 1)[0] for p in profile.publish)} and the "
            f"network {profile.network}, TCP for {_tcp_roles()} alone; enable {profile.unit} (RUNBOOK); "
            f"this run's dump files are removed")


def main(argv=None, verb="devdb"):
    profile = PROFILES[verb]
    # the drill's dump and the runners' files are devdb's alone, and the pgBackRest upgrade and the TCP roles' pg_hba.conf lines are the record's alone
    devdb_only, record_only = ("pull", "runner-files"), ("upgrade", "admit-tcp-roles")
    commands = ("restore", *(devdb_only if profile.swap else record_only))
    ap = argparse.ArgumentParser(prog=f"archive_warehouse.py {verb}", description=__doc__.split("\n")[0])
    ap.add_argument("command", choices=("restore", *devdb_only, *record_only))
    ap.add_argument("--check", action="store_true", help="record upgrade: reports only; writes nothing")
    ap.add_argument("--undo", action="store_true", help="record upgrade: rename the new container aside and the one before the upgrade back; no volume is touched")
    ap.add_argument("--env-file", help="record upgrade: the .env that holds the repository's key (default: the host setting PGDT_BACKUP_ENV_FILE)")
    ap.add_argument("--dir", help=f"restore, pull: the folder of the dump (default: ~/{profile.dumps})")
    ap.add_argument("--docker", help="restore, pull: the docker CLI (default: docker on PATH, else ~/bin/docker)")
    ap.add_argument("--jobs", type=int, default=JOBS, help="restore, pull: pg_restore's parallel jobs")
    ap.add_argument("--pg-major", choices=sorted(SERVERS),
                    help=f"restore, pull: the PostgreSQL major of the new environment (default {profile.majors[0]}; this profile takes "
                         f"{', '.join(profile.majors)})")
    args = ap.parse_args(argv)
    if args.pg_major and args.command not in ("restore", "pull"):
        ap.error("--pg-major is for restore: record upgrade takes the major of the image the record runs")
    if args.pg_major and args.pg_major not in profile.majors:
        ap.error(f"{verb} restore takes PostgreSQL {', '.join(profile.majors)} alone: the warehouse of record changes major only in the "
                 f"lead's window (RUNBOOK, \"Upgrading the warehouse of record to PostgreSQL 18\")")
    if (args.undo or args.check) and args.command != "upgrade":
        ap.error(f"--{'undo' if args.undo else 'check'} is for record upgrade")
    if args.undo and args.check:
        ap.error("--undo and --check are two runs")
    if args.command not in commands:
        ap.error("upgrade is the record's alone: the development database has no pgBackRest" if args.command == "upgrade" else
                 "admit-tcp-roles is the record's alone: Flyway migrates the warehouse of record" if args.command == "admit-tcp-roles" else
                 f"{args.command} is devdb's alone: the {verb} profile has no CI role, no database runners and no drill's dump")
    log = w.Log()
    for stream in (sys.stdout, sys.stderr):                          # a cp932 console must not turn a path into a crash
        if stream is not None and hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")
    try:
        if args.command == "upgrade":
            done = run_upgrade(args, log, profile)
        elif args.command == "admit-tcp-roles":
            done = run_admit_tcp_roles(args, log, profile)
        elif args.command == "restore":
            done = run_restore(args, log, profile)
        elif args.command == "pull":
            done = pull(args, log)
        else:
            keys = secrets_dir(profile)
            if not keys.is_dir():
                w.stop(f"no secrets folder {keys}: a restore makes it (`devdb restore`)")
            runner_files(keys, log)
            done = "the database runners' files are written; nothing else changed"
    except Exception as e:                                           # anything unforeseen is a failure too, never a silent 0
        log(f"FAILED: {e if isinstance(e, w.Failure) else f'unexpected {type(e).__name__}: {e}'}", err=True)
        return 1
    log(f"ok: {done}")
    return 0
