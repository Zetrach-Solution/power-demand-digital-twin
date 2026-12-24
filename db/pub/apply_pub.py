"""The pgdt_pub library: the container, the administrative role, psql, the COPY text helpers and the seal check the loaders under db/pub/ share, and the one reader of Flyway's history.

Flyway applies, lists and validates the publication database's migrations (db/pub/migrate_pub_*.sql) as pgdt_migrator: db/flyway/migrate.py --target pub
migrate|info|validate (decision 0064); nothing here applies, lists or validates one. Its history, metadata.flyway_schema_history, is the one record of the
versions applied (#2011); history() reads it for the backup's manifest (archive_pub.py), the restore drill, the restore check and the snapshot (make_snapshot.py).

It never touches the development database: it refuses the warehouse container by either of its names (dt/db/retired_names.py). The container is
DT_PUB_CONTAINER (default pgdt_pub); the administrative role is DT_PUB_ADMIN_USER (default: the container's own superuser).
"""
import hashlib
import os
import pathlib
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
from dt.core import seal  # noqa: E402
from dt.db import retired_names  # noqa: E402

REFUSED = tuple(sorted(retired_names.names_of("pgdt-db")))
DATABASE = "pgdt_pub"
# The role that applies migrations and dumps is a named setting, not a literal in a command (the pre-commit hook no-superuser-literal reads this file).
# The pub container is created with the superuser postgres, which is the default.
ADMIN = os.environ.get("DT_PUB_ADMIN_USER", "postgres")


def files():
    return sorted(HERE.glob("migrate_pub_*.sql"))


def version_of(path):
    """migrate_pub_001_schemas_roles.sql -> pub_001"""
    return "pub_" + path.stem.split("_")[2]


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def container():
    name = os.environ.get("DT_PUB_CONTAINER", "pgdt_pub")
    if name in REFUSED or not name.startswith(("pgdt_pub", "pgdt_pub_")):
        sys.exit(f"refusing container {name!r}: this tool serves the publication database only (a container named pgdt_pub*)")
    return name


def refuse_if_sealed(run, name=None):
    """Stop if `run` is sealed (dt/core/seal.py). A sealed run is the one the API serves and never changes, its words included; every loader calls this before it writes or
    rolls back, so a load into a sealed run is refused. Unseal first with `seal_run.py --rollback`, which also takes the run out of service. A dry run may read a sealed run."""
    if not seal.RUN_ID.fullmatch(str(run)):
        sys.exit(f"refusing run id {run!r}: letters, digits, dot, underscore and hyphen only, 1 to 64 characters")
    count = psql(name or container(), "SELECT count(*) FROM metadata.build_definition WHERE run_id = %s AND name = %s AND value = %s", params=[run, seal.SEAL_NAME, run]).strip()
    if count != "0":
        sys.exit(f"run {run} is sealed: it is the run the API serves, and a sealed run does not change. Unseal it first (seal_run.py --rollback), which takes it out of service, "
                 "then load, then seal again after the acceptance.")


READ_ONLY_ENV = "PGDT_PUB_READ_ONLY"                                           # "1" in the environment: every psql call of this process is a read-only session
READ_ONLY_OPTIONS = "PGOPTIONS=-c default_transaction_read_only=on"             # given to the container with -e: `docker exec` does not pass the host's PGOPTIONS (2026-10-28)


def psql(name, sql=None, data=None, single_transaction=False, read_only=None, params=None):
    """Run SQL in the container. `sql` is a -c string; `data` is bytes sent on stdin (-f -); with single_transaction the whole stdin is one transaction.
    `params` (a sequence for %s, a mapping for %(name)s) are bound into `sql` by dt.db.bind, the binding dt/db uses for its own routes; a value is never written into the SQL by hand.
    `read_only` True starts the session read-only INSIDE the container (default_transaction_read_only = on, set through PGOPTIONS given to `docker exec -e`), so the server refuses
    an INSERT, UPDATE, DELETE or DDL in it; None (the default) follows PGDT_PUB_READ_ONLY=1 in the environment, which an Operator sets for a slot whose GO says read-only. It stops an
    accident, not an author: a script can still say BEGIN READ WRITE or SET it off. It is not the default for a loader's dry run, which rehearses its writes inside a transaction that it
    rolls back and so needs a session that may write."""
    read_only = os.environ.get(READ_ONLY_ENV) == "1" if read_only is None else read_only
    if params is not None:
        if sql is None:
            raise ValueError("params are bound into a -c statement, not into stdin")
        from dt import db
        sql = db.bind(sql, params)
    cmd = ["docker", "exec", "-i"] + (["-e", READ_ONLY_OPTIONS] if read_only else []) + [name, "psql", "-U", ADMIN, "-d", DATABASE, "-X", "-At", "-v", "ON_ERROR_STOP=1"]
    if sql is not None:
        cmd += ["-c", sql]
    else:
        cmd += (["-1"] if single_transaction else []) + ["-f", "-"]
    r = subprocess.run(cmd, input=data, capture_output=True, timeout=600)
    if r.returncode != 0:
        sys.exit(f"psql failed ({r.returncode}): {r.stderr.decode('utf-8', 'replace')[-2000:]}")
    return r.stdout.decode("utf-8")


def copy_field(value):
    """One value in COPY text format: \\N for null, t and f for booleans, and backslash, tab, newline and carriage return escaped."""
    if value is None:
        return chr(92) + "N"
    if isinstance(value, bool):
        return "t" if value else "f"
    text = str(value)
    for raw, escaped in ((chr(92), chr(92) * 2), (chr(9), chr(92) + "t"), (chr(10), chr(92) + "n"), (chr(13), chr(92) + "r")):
        text = text.replace(raw, escaped)
    return text


def copy_block(rows, columns):
    return "".join(chr(9).join(copy_field(row[c]) for c in columns) + chr(10) for row in rows)


def format_real(value, double=False):
    """PostgreSQL prints a real (4 bytes), or a double precision (radius_km), as the shortest text that reads back as the same float; so does numpy for a float32 or float64."""
    import numpy as np
    return np.format_float_positional((np.float64 if double else np.float32)(value), unique=True, trim="-")


HISTORY_SQL = ("SELECT coalesce(version, '') || '|' || type || '|' || coalesce(checksum::text, '') FROM metadata.flyway_schema_history "
               "WHERE success ORDER BY installed_rank")


def history(name, read_only=None):
    """["version|type|checksum"] of Flyway's successful rows, in installed_rank order, its BASELINE row (no checksum) first; [] on a database without the
    history. The record of the migrations applied (decision 0064)."""
    if psql(name, "SELECT to_regclass('metadata.flyway_schema_history') IS NOT NULL", read_only=read_only).strip() != "t":
        return []
    return [r for r in psql(name, HISTORY_SQL, read_only=read_only).splitlines() if r]


def schemas(name, read_only=None):
    """The names of the schemas the database holds (pg_namespace), for a tool that asks which of its schemas the source has."""
    return set(psql(name, "SELECT nspname FROM pg_namespace", read_only=read_only).split())
