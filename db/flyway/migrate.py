"""The one entry point to Flyway for the warehouse and for pgdt_pub: the CI job's and the operator's.

    PYTHONPATH=db/flyway python -c "import sys, migrate; sys.exit(migrate.main(sys.argv[1:]))" --target privileged|warehouse|pub [--release] info|validate|migrate|baseline

`--target privileged` is the warehouse's privileged lane (#2192): the grants of db/flyway/privileged/ that only an administrative login can make,
with db/flyway/privileged.toml and its own history (metadata.flyway_schema_history_privileged). The release runs it before the warehouse's own
lane. Its connection is the DSN in the environment variable PGDT_DB_ADMIN_DSN itself, never a file or the host env file: the deploy job maps it
from the `production` environment's secret of that name. Without it the lane stops, naming the variable; it is never skipped. Its password, if
the DSN carries one, reaches Flyway as FLYWAY_PASSWORD, never on the command line. The same refusal of any server but the warehouse of record.

`--release` is the release step's call (governance/host_tasks.py migrate): it adds release_flags(command), which admits pending migrations to
`validate` and changes no other command. An operator's own `validate`, without it, still reports pending migrations as errors.

`--report info` is pgdt_verify's task migration_state (#2061), Flyway's scheduled drift check: `info -outputType=json` over a read-only session
(READ_ONLY_OPTIONS in the JDBC URL), and each state of `migrations[].state` outside HEALTHY sent as one gauge, `pgdt.migration_drift.<target>.<state>`,
through dt/publish/freshness_rows.py's StatsD sender; the rule PgdtMigrationDrift opens one issue per target and state. It returns 0 on any verdict
and 1 when Flyway fails, its output is not its JSON, or the sender cannot be built. The pub target is skipped when its setting has no value.

This module has no `__main__` guard on purpose: the entry-point hook (`no-new-entry-point` in .pre-commit-config.yaml) admits no new runnable script, so the launcher
above calls `main`, as the CI job of decision 0064's slice 4 does.

What it does, in this order, and what stops it before Flyway starts:
  1. reads the connection from the DSN file the host setting names (PGDT_MIGRATOR_DSN_FILE for the warehouse, PGDT_PUB_MIGRATOR_DSN_FILE for pub),
     through dt/db's one reader of a DSN file (client.read_only_dsn), which refuses a DSN that carries a password: the password is in the pgpass file;
     the privileged lane reads the DSN in PGDT_DB_ADMIN_DSN instead (admin_dsn);
  2. refuses the wrong server: the warehouse and its privileged lane must be the warehouse of record (its system_identifier, read through dt/db on
     that DSN, is the pin below), the publication database must be named pgdt_pub;
  3. copies the target's files whose version is above the baseline into a fresh temporary folder, with the script configuration file beside a file
     that has one, so Flyway reads no other file under db/ (db/pub, db/rollback and db/rehearsal are never scanned);
  4. runs the `flyway` executable on PATH with -configFiles and that location, never through a shell, and prints its output.
Flyway is not run against any database by this file's tests.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

REPO = pathlib.Path(__file__).resolve().parents[2]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from dt.db import client  # noqa: E402

HERE = pathlib.Path(__file__).resolve().parent
COMMANDS = ("info", "validate", "migrate", "baseline")
MIGRATOR_ROLE = "pgdt_migrator"
# The warehouse of record's system_identifier: the pin of migrate_073 and dbt/dbt_project.yml.
WAREHOUSE_SYSTEM_IDENTIFIER = "7715257019992313899"
PUB_DATABASE = "pgdt_pub"
# The release's `validate` runs before its `migrate`, so the files it is about to apply are pending. Flyway's validate counts a pending migration
# as an error unless ignoreMigrationPatterns admits it (the default admits `*:future` only): #552's production run of 2026-12-11 stopped there,
# after the baseline and before anything was applied. The release admits pending and nothing else: missing, ignored and failed stay errors, and
# so does future (a database ahead of the release). `migrate`'s own validateOnMigrate is left as Flyway has it. Not in the toml files, so that an
# operator's `validate` still reports pending migrations. db/pub/restore_drill.py's handover rehearsal runs the release's sequence with these flags.
RELEASE_FLAGS = {"validate": ("-ignoreMigrationPatterns=*:pending",)}
# The report mode (#2061): the states of `info -outputType=json` that are no drift, the gauge of every other one (statsd-mapping.yml's
# pgdt_migration_drift), and the session option that keeps the check from writing (pgjdbc's `options`, its space URL-encoded).
HEALTHY = ("Success", "Baseline", "Below Baseline")
DRIFT_GAUGE = "pgdt.migration_drift.{}.{}"
READ_ONLY_OPTIONS = "options=-c%20default_transaction_read_only=on"

# A version is three digits (the files numbered before the switch, never renamed) or, for every new file, the UTC minute it was written as one integer, YYYYMMDDHHMM
# (RUNBOOK.md, "Migrations through Flyway"). Flyway orders versions numerically, so a timestamp sorts after every three-digit version; so does
# files_above_baseline, by int().
VERSION = r"(\d{3}|\d{12})"
# folder, file-name pattern (group 1 is the version), configuration file, the host setting of the DSN file
TARGETS = {
    "warehouse": {
        "folder": REPO / "db",
        "pattern": re.compile(rf"^migrate_{VERSION}_.+\.sql$"),
        "config": HERE / "warehouse.toml",
        "setting": "PGDT_MIGRATOR_DSN_FILE",
    },
    "pub": {
        "folder": REPO / "db" / "pub",
        "pattern": re.compile(rf"^migrate_pub_{VERSION}_.+\.sql$"),
        "config": HERE / "pub.toml",
        "setting": "PGDT_PUB_MIGRATOR_DSN_FILE",
    },
    # the privileged lane: its setting is the DSN itself, in the environment alone (admin_dsn)
    "privileged": {
        "folder": HERE / "privileged",
        "pattern": re.compile(rf"^migrate_{VERSION}_.+\.sql$"),
        "config": HERE / "privileged.toml",
        "setting": "PGDT_DB_ADMIN_DSN",
    },
}
PRIVILEGED = "privileged"
ADMIN_DSN = TARGETS[PRIVILEGED]["setting"]


def baseline_of(config: pathlib.Path) -> int:
    """The baselineVersion of a configuration file, as a number."""
    return int(tomllib.loads(config.read_text(encoding="utf-8"))["flyway"]["baselineVersion"])


def files_above_baseline(target: str) -> list[pathlib.Path]:
    """The target's migration files whose version is above its baseline, in version order. Only the folder's own files: no subfolder is read."""
    t = TARGETS[target]
    base = baseline_of(t["config"])
    found = []
    for p in t["folder"].iterdir():
        m = t["pattern"].match(p.name)
        if m and p.is_file() and int(m.group(1)) > base:
            found.append((int(m.group(1)), p))
    return [p for _, p in sorted(found)]


def stage(target: str, into: pathlib.Path) -> list[pathlib.Path]:
    """Copy those files, and the script configuration file (`<file>.conf`) beside each that has one, into `into`; the copies."""
    copies = []
    for p in files_above_baseline(target):
        copies.append(pathlib.Path(shutil.copy2(p, into / p.name)))
        conf = p.with_name(p.name + ".conf")
        if conf.is_file():
            shutil.copy2(conf, into / conf.name)
    return copies


def setting_value(target: str) -> str | None:
    """The target's DSN-file setting: the environment's, else the host env file's (dt.paths.setting), which is then put in this process's
    environment for dt/db's reader; None when neither has a value. The privileged lane's DSN is the environment's alone, never the host env file's."""
    from dt import paths

    setting = TARGETS[target]["setting"]
    if target == PRIVILEGED:
        return (os.environ.get(setting) or "").strip() or None
    value = (os.environ.get(setting) or "").strip() or paths.setting(setting, required=False)
    if value:
        os.environ[setting] = value
    return value or None


def admin_dsn() -> str:
    """The privileged lane's DSN, from PGDT_DB_ADMIN_DSN in the environment; stops the process, naming the variable, when it has no value."""
    dsn = setting_value(PRIVILEGED)
    if not dsn:
        sys.exit(f"[FATAL] {ADMIN_DSN} is not set: the privileged lane runs as the administrative login whose DSN the deploy job maps from the "
                 f"production environment's secret {ADMIN_DSN} (RUNBOOK.md, \"Migrations through Flyway\"). Refusing; the lane is never skipped.")
    return dsn


def dsn_parts(dsn: str, setting: str) -> dict:
    """The DSN's fields; stops the process when it is not a libpq connection string, without echoing it (it may carry a password)."""
    from psycopg.conninfo import conninfo_to_dict

    try:
        return conninfo_to_dict(dsn)
    except Exception:
        sys.exit(f"[FATAL] the DSN {setting} names is not a libpq connection string. Refusing.")


def connection(target: str, read_only: bool = False) -> tuple[str, str]:
    """(JDBC URL, user) from the target's DSN file (the privileged lane: admin_dsn), after the refusals. Stops the process when the setting or the
    file is wrong, or when the server is not the right one for the target. Nothing but the DSN's own connection is opened. `read_only` adds
    READ_ONLY_OPTIONS to the URL."""
    setting = TARGETS[target]["setting"]
    if target == PRIVILEGED:
        dsn = admin_dsn()
    else:
        setting_value(target)
        dsn = client.read_only_dsn(setting, MIGRATOR_ROLE)
    parts = dsn_parts(dsn, setting)
    dbname = parts.get("dbname") or ""
    if not dbname:
        sys.exit(f"[FATAL] the DSN {setting} names has no dbname. Refusing.")
    # libpq falls back to PGHOST, PGPORT or the Unix socket for what the DSN leaves out, and Flyway's JDBC URL to localhost:5432: the server that
    # is checked below would then not be the one Flyway migrates. So the DSN must name one TCP host and port, and the URL is built from exactly those.
    host = parts.get("host") or ""
    port = parts.get("port") or ""
    if not host or not port:
        sys.exit(f"[FATAL] the DSN {setting} names must give an explicit host and port (no default, no environment fallback). Refusing.")
    if host.startswith("/") or "," in host or "," in port or parts.get("hostaddr") or not port.isdigit():
        sys.exit(f"[FATAL] the DSN {setting} names must give one TCP host and one numeric port (no socket path, no host list, no hostaddr). Refusing.")
    if not parts.get("user"):
        sys.exit(f"[FATAL] the DSN {setting} names has no user. Refusing.")
    if target == "pub" and dbname != PUB_DATABASE:
        sys.exit(f"[FATAL] the DSN {setting} names is for the database {dbname!r}, not {PUB_DATABASE}. Refusing.")
    if target in ("warehouse", PRIVILEGED):
        _require_warehouse_of_record(dsn, setting)
    jdbc_host = f"[{host}]" if ":" in host else host
    url = f"jdbc:postgresql://{jdbc_host}:{port}/{dbname}"
    return (f"{url}?{READ_ONLY_OPTIONS}" if read_only else url), parts["user"]


def _require_warehouse_of_record(dsn: str, setting: str) -> None:
    """Stop the process unless the server of `dsn` is the warehouse of record: its system_identifier, read through dt/db on this DSN alone,
    as the DSN's own user and with a 60-second connect timeout unless the DSN sets one. A server that cannot be read stops it too (dt/db's
    `text` exits on any failure). DT_DB_ROLE and DT_DB_CONTAINER (every session sets one) are cleared for the read, so that it cannot reach
    a container's server or another role's DSN instead, and the process's environment is restored afterwards."""
    from psycopg.conninfo import conninfo_to_dict, make_conninfo

    probe = dsn if "connect_timeout" in conninfo_to_dict(dsn) else make_conninfo(dsn, connect_timeout="60")
    saved = {k: os.environ.get(k) for k in ("DT_DB_ROLE", "DT_DSN", "DT_DB_CONTAINER")}
    os.environ.pop("DT_DB_ROLE", None)
    os.environ.pop("DT_DB_CONTAINER", None)
    os.environ["DT_DSN"] = probe
    try:
        ident = client.text("SELECT system_identifier FROM pg_control_system()")
        if ident != WAREHOUSE_SYSTEM_IDENTIFIER:
            sys.exit(
                f"[FATAL] the server {setting} names is not the warehouse of record (its system_identifier is {ident!r}, "
                f"expected {WAREHOUSE_SYSTEM_IDENTIFIER}). Refusing."
            )
    finally:  # the process's own environment is not left holding the migrator's DSN
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def flyway_env(target: str) -> dict[str, str]:
    """The environment of the Flyway process: this process's, less the privileged lane's DSN, and for that lane alone the DSN's password, if it
    carries one, as FLYWAY_PASSWORD (Flyway's own variable), so that no password is on the command line. The other targets' password is the
    pgpass file's."""
    env = {k: v for k, v in os.environ.items() if k != ADMIN_DSN}
    if target == PRIVILEGED and (password := dsn_parts(admin_dsn(), ADMIN_DSN).get("password")):
        env["FLYWAY_PASSWORD"] = password
    return env


def release_flags(command: str) -> tuple[str, ...]:
    """The flags the release step adds to one Flyway command (RELEASE_FLAGS): the one source for the release and for its rehearsal."""
    return RELEASE_FLAGS.get(command, ())


def flyway_argv(target: str, command: str, location: pathlib.Path, url: str, user: str, release: bool = False,
                report: bool = False) -> list[str]:
    """The Flyway command line: no shell, and no secret (the password is the pgpass file's). `release` adds release_flags(command), `report`
    Flyway's JSON output."""
    return [
        "flyway",
        f"-configFiles={TARGETS[target]['config']}",
        f"-locations=filesystem:{location.as_posix()}",          # forward slashes on every host: Flyway reads them on Windows too
        f"-url={url}",
        f"-user={user}",
        *(release_flags(command) if release else ()),
        *(("-outputType=json",) if report else ()),
        command,
    ]


def state_label(state: str) -> str:
    """A Flyway state as a gauge label: lower-cased, each run of characters outside freshness_rows.LABEL one `_`, none at either end."""
    return re.sub(r"[^a-z0-9_-]+", "_", state.lower()).strip("_")


def drift(doc: object) -> list[tuple[str, str]]:
    """(state, version) of every migration of Flyway's `info` JSON whose state is not HEALTHY. ValueError for a document of another shape."""
    migrations = doc.get("migrations") if isinstance(doc, dict) else None
    if not isinstance(migrations, list) or not all(isinstance(m, dict) and isinstance(m.get("state"), str) for m in migrations):
        raise ValueError("not Flyway's info JSON: no migrations list with a state on each")
    return [(m["state"], str(m.get("version") or "")) for m in migrations if m["state"] not in HEALTHY]


def report(target: str, stdout: str, send) -> int:
    """The exit code of the report: one gauge per target and drifted state through `send(name)`, one line per drifted version. 0 on any verdict;
    1 when `stdout` is not Flyway's info JSON or a state gives no label."""
    from dt.publish import freshness_rows

    try:
        found = drift(json.loads(stdout))
        states = sorted({state_label(s) for s, _ in found})
        if not all(freshness_rows.LABEL.fullmatch(s) for s in states + [target]):
            raise ValueError(f"a state of {sorted({s for s, _ in found})} gives no label")
    except ValueError as e:
        print(f"the migration report of {target} failed: {e}", file=sys.stderr)
        return 1
    for state, version in found:
        print(f"drift: {target} {version or '(no version)'} {state}")
    for state in states:
        send(DRIFT_GAUGE.format(target, state))
    print(f"{target}: {len(found)} migrations drifted, {len(states)} gauges sent")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="db/flyway/migrate.py", description=__doc__.split("\n\n")[0])
    ap.add_argument("--target", required=True, choices=sorted(TARGETS))
    ap.add_argument("--release", action="store_true", help="the release step's call: validate admits pending migrations (release_flags)")
    ap.add_argument("--report", action="store_true", help="pgdt_verify's drift check, with info only: each drifted state is a gauge")
    ap.add_argument("command", choices=COMMANDS)
    args = ap.parse_args(argv)
    if args.report and args.command != "info":
        ap.error("--report is accepted with info only")

    send = None
    if args.report:
        from dt.publish import freshness_rows

        if args.target == "pub" and setting_value("pub") is None:
            print(f"pub: {TARGETS['pub']['setting']} has no value on this host; skipped")
            return 0
        try:
            send = freshness_rows.statsd_sender()
        except freshness_rows.ReportError as e:
            print(f"the migration report of {args.target} failed: {e}", file=sys.stderr)
            return 1
    url, user = connection(args.target, read_only=True) if args.report else connection(args.target)
    if shutil.which("flyway") is None:
        sys.exit("[FATAL] the flyway executable is not on PATH. Refusing.")
    with tempfile.TemporaryDirectory(prefix=f"flyway_{args.target}_") as tmp:
        location = pathlib.Path(tmp)
        stage(args.target, location)
        line = flyway_argv(args.target, args.command, location, url, user, release=args.release, report=args.report)
        if send is None:
            return subprocess.run(line, check=False, env=flyway_env(args.target)).returncode
        ran = subprocess.run(line, check=False, capture_output=True, text=True, env=flyway_env(args.target))
    if ran.returncode != 0:
        print(f"flyway info of {args.target} exited {ran.returncode}:\n{ran.stdout}{ran.stderr}", file=sys.stderr)
        return 1
    return report(args.target, ran.stdout, send)
