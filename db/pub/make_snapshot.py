#!/usr/bin/env python3
"""The data snapshot of the release bundle (Zetrach-Solution/power-grid-dt-history#1649): one sealed run of the publication database, as files a fresh Docker host can restore.

    python db/pub/make_snapshot.py --check                                   # preflight only: the container, the schemas, the table classes; writes nothing
    python db/pub/make_snapshot.py --run-id fill3.2026-11-16 --out DIR [--basemap FILE.pmtiles]

It only READS `pgdt_pub` (every session is read-only, through PGOPTIONS) and refuses any container not named pgdt_pub*, a run that is not sealed, and a table it has no rule for.
It writes DIR (which must be empty or not exist):

    snapshot/manifest.json   the run, the source (server version, image, extensions), the repository commit, every file with its size and sha256, the excluded tables and why
    snapshot/SHA256SUMS      sha256 of every other file in snapshot/ (the restore verifies it first: `sha256sum -c`)
    snapshot/roles.sql       CREATE ROLE for each role of db/pub/grants.yml, no passwords (they come from the env file at restore)
    snapshot/schema.sql      pg_dump --schema-only of the schemas pub, pub_internal, metadata, tenancy and scenario, with owners and privileges, exactly as the source holds them
    snapshot/data/<schema>.<table>.copy.gz   the rows of the run (COPY text, gzip, no timestamp); a table without a run_id column is copied whole only if it is on REFERENCE_TABLES
    snapshot/checks.sql, expected.tsv, extra.sql   the proof the restore runs: per table the row count and the md5 of the rows' md5s (the fingerprint of db/pub/hash_fill1.py,
                             over the whole row as text), the privileges of the five schemas, and the seal; the source's own answers are in expected.tsv; extra.sql counts rows of any
                             other run, which must be zero
    snapshot/pub-restore.sh  the restore the compose stack runs (db/pub/pub-restore.sh, copied in so that SHA256SUMS covers it)
    snapshot/basemap/<file>  the basemap tiles, with their sha256 in the manifest, when --basemap is given

Left out on purpose, and named in the manifest: the rows of metadata.access_log (the request log of the member API: operational, not content), the rows of tenancy.tenant
(who the tenants are), the rows of scenario.scenario_run (the members' submitted runs), and every other run. Nothing of `lab_data`, `validation` or any other schema is touched; the schemas are the ones db/pub/archive_pub.py
backs up. No secret is written: roles have no password in the files.
"""

import argparse
import datetime as dt
import gzip
import hashlib
import json
import pathlib
import re
import shutil
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT))
import apply_pub  # noqa: E402
import archive_pub  # noqa: E402

from dt import db  # noqa: E402
from dt.core import seal  # noqa: E402

SCHEMAS = archive_pub.SCHEMAS
EXCLUDED_DATA = {
    "metadata.access_log": "the request log of the member API: operational data, not content",
    "metadata.check_result": "the check-result table: operational data, not content (a restored copy starts it empty)",
    "tenancy.tenant": "who the tenants are: not content",
    "scenario.scenario_run": "the scenario runs members submitted through the API: operational data, not content", "scenario.scenario_result_kpi": "their served KPIs: the same", "scenario.scenario_result_hourly": "their served hours: the same",
}
REFERENCE_TABLES = ("metadata.flyway_schema_history", "metadata.schema_migrations_before_flyway", "metadata.table_catalog", "metadata.metric_catalogue")   # no run_id column; small; copied whole
RESTORE_SCRIPT = HERE / "pub-restore.sh"
VERSION = 1


def stop(message):
    sys.exit(f"[snapshot] {message}")


def sha256_of(path):
    with open(path, "rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


# Every session of this tool, and of the restore, is read-only on the source and has the same text rendering, so that t::text (which the fingerprints hash) does not depend on the
# server's time zone or output settings: a timestamptz renders in the session's zone, and the md5 of "+09" is not the md5 of "+00".
SESSION_OPTIONS = "-c timezone=UTC -c DateStyle=ISO,MDY -c IntervalStyle=postgres -c extra_float_digits=1 -c bytea_output=hex"
READ_ONLY_SESSION = "PGOPTIONS=-c default_transaction_read_only=on " + SESSION_OPTIONS


def read(name, sql):
    cmd = ["docker", "exec", "-i", "-e", READ_ONLY_SESSION, name, "psql", "-U", apply_pub.ADMIN, "-d", apply_pub.DATABASE, "-X", "-At", "-v", "ON_ERROR_STOP=1", "-c", sql]
    r = subprocess.run(cmd, capture_output=True, timeout=600)
    if r.returncode != 0:
        stop("psql failed: " + r.stderr.decode("utf-8", "replace")[-1000:])
    return r.stdout.decode("utf-8")


def classify(tables_with_run_id, all_tables):
    """[(table, mode)] for every base table of the schemas: "run" (the run's rows), "whole" (a reference table), "none" (schema only, EXCLUDED_DATA). Stops on a table with no rule."""
    out, unknown = [], []
    for table in sorted(all_tables):
        if table in EXCLUDED_DATA:
            out.append((table, "none"))
        elif table in tables_with_run_id:
            out.append((table, "run"))
        elif table in REFERENCE_TABLES:
            out.append((table, "whole"))
        else:
            unknown.append(table)
    if unknown:
        stop("no rule for " + ", ".join(unknown) + ": a table without a run_id column is copied whole only if it is on REFERENCE_TABLES, and left out only if it is on EXCLUDED_DATA; decide it in this file")
    return out


def fingerprint_sql(table, mode, run):
    where = db.sql.SQL(" WHERE t.run_id = {}").format(run) if mode == "run" else db.sql.SQL("")
    return db.bind(db.sql.SQL("SELECT {} || chr(9) || count(*) || chr(9) || coalesce(md5(string_agg(md5(t::text), '' ORDER BY md5(t::text))), '') FROM {} t{}").format(table, db.sql.Identifier(*table.split(".")), where))


def privileges_sql():
    return db.bind("SELECT 'privileges' || chr(9) || count(*) || chr(9) || coalesce(md5(string_agg(x, ',' ORDER BY x)), '') FROM ("
            "SELECT n.nspname || '.' || c.relname || '|' || pg_get_userbyid(a.grantee) || '|' || a.privilege_type x FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace, "
            "aclexplode(c.relacl) a WHERE n.nspname = ANY(%s) AND c.relkind IN ('r', 'p', 'v', 'm', 'S') "
            "UNION ALL "
            "SELECT 'schema ' || n.nspname || '|' || pg_get_userbyid(a.grantee) || '|' || a.privilege_type FROM pg_namespace n, "
            "aclexplode(n.nspacl) a WHERE n.nspname = ANY(%s)) s", [list(SCHEMAS), list(SCHEMAS)])


def seal_sql(run):
    return db.bind("SELECT 'seal' || chr(9) || count(*) || chr(9) || coalesce(max(value), '') FROM metadata.build_definition WHERE run_id = %s AND name = %s AND value = %s", [run, seal.SEAL_NAME, run])


def checks_sql(classes, run):
    """The one file the source and the restored copy both answer: a line per table (name, rows, md5), then the privileges and the seal."""
    parts = [fingerprint_sql(t, m, run) for t, m in classes if m != "none"] + [privileges_sql(), seal_sql(run)]
    return "\n".join(p + ";" for p in parts) + "\n"


def extra_sql(classes, run):
    """Rows of any other run in the restored copy: zero for every table that has a run_id."""
    parts = [db.bind(db.sql.SQL("SELECT {} || chr(9) || count(*) FROM {} WHERE run_id <> {}").format(t, db.sql.Identifier(*t.split(".")), run)) for t, m in classes if m == "run"]
    return "\n".join(p + ";" for p in parts) + "\n"


def discover(name):
    tables = [x for x in read(name, db.bind("SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = ANY(%s) AND c.relkind IN ('r', 'p') ORDER BY 1", [list(SCHEMAS)])).splitlines() if x]
    with_run = {x for x in read(name, db.bind("SELECT n.nspname || '.' || c.relname FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace JOIN pg_attribute a ON a.attrelid = c.oid WHERE n.nspname = ANY(%s) AND c.relkind IN ('r', 'p') AND a.attname = 'run_id' AND NOT a.attisdropped", [list(SCHEMAS)])).splitlines() if x}
    return classify(with_run, tables)


def preflight(name, run):
    if run is not None:
        if not seal.RUN_ID.fullmatch(run):
            stop(f"run id {run!r}: letters, digits, dot, underscore and hyphen only, 1 to 64 characters")
        if read(name, seal_sql(run)).split("\t")[1] != "1":
            stop(f"run {run} is not sealed in {name}: a snapshot is made from a sealed run only")
    return discover(name)


def dump_schema(name, target):
    args = ["docker", "exec", name, "pg_dump", "-U", apply_pub.ADMIN, "-d", apply_pub.DATABASE, "--schema-only"]
    for s in SCHEMAS:
        args += ["-n", s]
    r = subprocess.run(args, capture_output=True, timeout=600)
    if r.returncode != 0 or not r.stdout:
        stop("pg_dump --schema-only failed: " + r.stderr.decode("utf-8", "replace")[-500:])
    text = r.stdout.decode("utf-8")
    target.write_text(text, encoding="utf-8", newline="\n")


def dump_rows(name, table, mode, run, target):
    where = db.sql.SQL(" WHERE run_id = {}").format(run) if mode == "run" else db.sql.SQL("")
    cmd = ["docker", "exec", "-e", READ_ONLY_SESSION, name, "psql", "-U", apply_pub.ADMIN, "-d", apply_pub.DATABASE, "-X", "-q",
           "-v", "ON_ERROR_STOP=1", "-c", db.bind(db.sql.SQL("COPY (SELECT * FROM {}{}) TO STDOUT").format(db.sql.Identifier(*table.split(".")), where))]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc, open(target, "wb") as raw, gzip.GzipFile(filename="", mode="wb", fileobj=raw, compresslevel=6, mtime=0) as gz:
        for chunk in iter(lambda: proc.stdout.read(1 << 20), b""):
            gz.write(chunk)
        err = proc.stderr.read().decode("utf-8", "replace")
    if proc.returncode != 0:
        stop(f"COPY of {table} failed: {err[-500:]}")


def source_facts(name):
    return {
        "container": name,
        "server_version": read(name, "SHOW server_version").strip(),
        "image": subprocess.run(["docker", "inspect", name, "--format", "{{.Config.Image}} {{.Image}}"], capture_output=True, timeout=60).stdout.decode().strip(),
        "extensions": [x for x in read(name, "SELECT extname || ' ' || extversion FROM pg_extension ORDER BY 1").splitlines() if x],
        "applied_migrations": apply_pub.history(name, read_only=True),                     # Flyway's history, version|type|checksum
    }


def repo_commit():
    r = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, timeout=30)
    return r.stdout.decode().strip() if r.returncode == 0 else "unknown"


def write_sums(folder):
    files = sorted(p for p in folder.rglob("*") if p.is_file() and p.name != "SHA256SUMS")
    lines = [f"{sha256_of(p)}  {p.relative_to(folder).as_posix()}" for p in files]
    (folder / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return len(lines)


def build(name, run, out, basemap, basemap_as=None):
    classes = preflight(name, run)
    folder = out / "snapshot"
    if out.exists() and any(out.iterdir()):
        stop(f"{out} is not empty: a snapshot is written into a new folder, never over another")
    (folder / "data").mkdir(parents=True)
    print(f"[snapshot] run {run}: {sum(1 for _, m in classes if m == 'run')} tables of its rows, {sum(1 for _, m in classes if m == 'whole')} reference tables, {sum(1 for _, m in classes if m == 'none')} schema only")
    (folder / "roles.sql").write_text(archive_pub.roles_sql(), encoding="utf-8", newline="\n")
    dump_schema(name, folder / "schema.sql")
    files = []
    for table, mode in classes:
        if mode == "none":
            continue
        target = folder / "data" / f"{table}.copy.gz"
        dump_rows(name, table, mode, run, target)
        files.append({"table": table, "mode": mode, "file": target.relative_to(folder).as_posix(), "bytes": target.stat().st_size})
        print(f"[snapshot]   {table} ({mode}) {target.stat().st_size:,} bytes")
    checks = checks_sql(classes, run)
    (folder / "checks.sql").write_text(checks, encoding="utf-8", newline="\n")
    (folder / "extra.sql").write_text(extra_sql(classes, run), encoding="utf-8", newline="\n")
    expected = []
    for line in checks.strip().splitlines():
        expected += [x for x in read(name, line.rstrip(";")).splitlines() if x]
    (folder / "expected.tsv").write_text("\n".join(expected) + "\n", encoding="utf-8", newline="\n")
    (folder / "pub-restore.sh").write_bytes(RESTORE_SCRIPT.read_bytes().replace(b"\x0d\x0a", b"\x0a"))          # LF whatever the checkout: it runs under sh in a Linux container
    base = None
    if basemap is not None:
        (folder / "basemap").mkdir()
        dest = basemap_as or basemap.name
        if not re.fullmatch(r"[A-Za-z0-9_.-]+[.]pmtiles", dest):
            stop(f"the basemap's name in the bundle, {dest!r}, is a plain file name ending in .pmtiles")
        shutil.copyfile(basemap, folder / "basemap" / dest)
        base = {"file": f"basemap/{dest}", "bytes": basemap.stat().st_size, "sha256": sha256_of(basemap), "source_name": basemap.name}
    manifest = {
        "format": VERSION, "run_id": run, "made_at_utc": dt.datetime.now(dt.UTC).strftime("%Y-%m-%dT%H:%M:%SZ"), "repository_commit": repo_commit(), "source": source_facts(name),
        "schemas": list(SCHEMAS), "tables": files, "left_out": {**EXCLUDED_DATA, "every other run": "only the rows of the one sealed run are copied"}, "basemap": base,
        "checks": {"rows_and_md5": "expected.tsv", "queries": "checks.sql", "other_runs_must_be_zero": "extra.sql"},
    }
    (folder / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    count = write_sums(folder)
    print(f"[snapshot] wrote {count} files and SHA256SUMS under {folder}")
    return folder


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--check", action="store_true", help="preflight only: the container, the schemas and the table classes; writes nothing")
    ap.add_argument("--run-id", help="the sealed run to snapshot")
    ap.add_argument("--out", type=pathlib.Path, help="a new or empty folder; the snapshot goes in <out>/snapshot")
    ap.add_argument("--basemap", type=pathlib.Path, help="the .pmtiles file to include, with its sha256 in the manifest")
    ap.add_argument("--basemap-as", help="the file's name in the bundle (the web page asks for /basemap/<name>), default the source's own name")
    args = ap.parse_args(argv)  # --help exits 0 and an unknown argument exits 2, both before anything is read
    name = apply_pub.container()
    if args.check:
        classes = preflight(name, args.run_id)
        for table, mode in classes:
            print(f"{mode:5} {table}")
        return 0
    if not args.run_id or not args.out:
        ap.error("--run-id and --out are required unless --check")
    if args.basemap is not None and not args.basemap.is_file():
        stop(f"{args.basemap} is not a file")
    build(name, args.run_id, args.out, args.basemap, args.basemap_as)
    return 0


if __name__ == "__main__":
    sys.exit(main())
