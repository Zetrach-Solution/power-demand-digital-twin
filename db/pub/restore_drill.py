#!/usr/bin/env python3
"""Restore drills of the publication database's and Keycloak's backups: open the newest archive, restore it into a throwaway container, count what came back, time every step.

    python db/pub/restore_drill.py [--archive FILE] [--stage DIR] [--env-file FILE] [--rehearse-handover]  # the publication database (DT_PUB_CONTAINER)
    python db/pub/restore_drill.py --keycloak STACK [--archive FILE] [--stage DIR] [--env-file FILE]       # Keycloak's PostgreSQL of a stack (prd)
    python db/pub/restore_drill.py --pgbackrest STANZA --container NAME [--env-file FILE] [--rehearse-handover]   # the warehouse of record's pgBackRest repository (pgdt-db)
    python db/pub/restore_drill.py --pgbackrest STANZA --container NAME --upgrade-to 18 [--build] --upgrade-image TAG --new-image TAG   # and the major upgrade on its copy
    python db/pub/restore_drill.py --restic KIND [--env-file FILE]                                             # a small store's restic repository (airflow, keycloak, pub)

A backup nobody has restored is a hope. This does RUNBOOK.md's "Restore" end to end and says how long it took, so the recovery time is measured, not guessed, and how
old the archive was, so the recovery point is too. It runs on any host that takes the backups (the WSL account, the production account pgdt-prd of ESI): the archive
folder and the key file are the backups' own host settings (dt/paths.py), the running database is the one the backup reads (DT_PUB_CONTAINER, as archive_pub.py; for
Keycloak the container of the stack's compose labels, as archive_keycloak.py finds it), and docker and 7-Zip are the ones on PATH (7zz on ESI; DOCKER_HOST names a
rootless daemon). The publication database:
  1. open the archive with the key (7-Zip), into a staging folder;
  2. check the dump's sha256 against manifest.json;
  3. start a container from the image the manifest names (pgdt_pub_drill: labelled pgdt.throwaway=true, no network, no published port, only its own anonymous data
     volume), create the roles from roles.sql, pg_restore the dump;
  4. compare the sha256 the restored database records for pub_001 to pub_011 (at or below Flyway's baseline: Flyway does not checksum them) with manifest.json and
     the files here (`apply_pub.recorded_form`); a version above it, from Flyway's history, by presence only (`flyway validate` checks its checksum), and Flyway applies next any the archive lacks (migrate.py --target pub);
  5. count the rows of every table in the four schemas, here and in the running pgdt_pub (read-only). A table missing here, or more rows here than there, fails;
     fewer rows here is information only: the live database may have been loaded since the archive was taken.
  With --rehearse-handover (#832; by hand, never by the timer), and only when the copy came back whole, pgdt_pub's Flyway handover is then rehearsed on
  the copy as the warehouse's is (steps 6 to 10 below), with db/flyway/handover_pub.sql run as the administrative role, db/flyway/pub.toml and the files
  above its baseline, the same release flags, and the same checks (on a copy already handed over, the release's Flyway step alone, as the
  warehouse's); the ledger's versions are pub_NNN. The copy is a fresh server of the archive's image,
  listening on its own loopback, so it has no pg_hba.conf step.
Keycloak's database (--keycloak STACK, a stack whose store is PostgreSQL; the identity's compose file names the database, its user and its image):
  1. open only keycloak.dump and manifest.json of the newest <STACK>-<stamp>.7z with the key (the JSON files of the export, which hold names and e-mail addresses,
     are never written out), and check the dump's sha256 against manifest.json;
  2. start pgdt_kc_drill from the image of the stack's database service, as the publication database's drill copy is started, and pg_restore the dump;
  3. count the rows of every table of the restored copy and of the running database, in read-only sessions on both: the realm pgdt must be there, the tables of
     realms, clients, users and credentials must hold rows, and the realm's users and clients must be the counts the archive's own export recorded. A difference
     from the running database is information only (accounts invited or removed since the archive). Nothing but table names and counts is read or printed.
     No Keycloak server is started against the copy.
The warehouse of record (--pgbackrest STANZA --container NAME, decision 0062; the unit pgdt-restore-drill of the ESI account pgdt-svc, monthly):
  1. refuse unless the free space on Docker's data root is at least 1.2 times the newest backup's database size, read from `pgbackrest info` in the live container;
  2. start pgdt_wh_drill from the live container's own image: labelled pgdt.throwaway=true, --network none, no published port, an anonymous data volume, the live
     repository volume mounted read-only, the cipher key by environment name;
  3. `pgbackrest --type=default --archive-mode=off restore`: a recovery to the end of the archive, as a disaster restore does (the server promotes itself
     there; pgBackRest refuses --target-action without a target); then
     start the server with shared_buffers=2GB and wait for the promotion; archive_mode stays off in the copy, so the drill can never write WAL into the live
     stanza. Should a psql call in the copy fail, the tail of its server log is printed first, so the failure names its cause;
  4. verify: the last replayed transaction is not later than the copy's promotion (one archived during the drill is a note); the row-security policies of substation_master and
     estimation_run, by name, the running warehouse's (migrations add policies, so the drill counts none of its own); the register's row count equal on both sides; the row count of every table on both sides, the running side in read-only sessions: a missing
     table or more rows in the copy fails, fewer rows is information (writes not yet archived, or made during the drill);
  5. print the measured RTO (restore, recovery, checks, total) and the RPO (the drill's start minus the copy's last replayed transaction, never below 0).
With --rehearse-handover (decision 0064, #552's rehearsal; by hand, never by the timer), and only when the copy came back whole, the Flyway handover is then
rehearsed on the copy, which keeps the warehouse of record's system_identifier, so handover_warehouse.sql and the migrations' pins accept it. On a copy
that already holds metadata.flyway_schema_history (the record was handed over before its backup was taken, as it was on 2026-12-10), the release's
Flyway step alone is rehearsed: step 6 and the baseline are not run, the history must start with the one baseline row at the toml's baseline, and
migrate must apply exactly the files above it that the history does not hold yet (the pending ones). Otherwise:
  6. run db/flyway/handover_warehouse.sql as the copy's superuser in one transaction, and count what pgdt_migrator owns per schema afterwards;
  7. admit pgdt_migrator, pgdt_engine and dbt_dev_runner over TCP in the copy's pg_hba.conf, the record's (record_hba.sh), with production's own step:
     db/dev_database.py's admit_tcp_roles, which `archive_warehouse.py record admit-tcp-roles` runs on pgdt-db (the lines before the reject,
     a reload, a read-back);
  8. give pgdt_migrator a random throwaway password, on the copy only (made here, never printed, never on a command line, not logged by the copy's server);
  9. run the official Flyway image, pinned by digest (FLYWAY_IMAGE), in the copy's own network namespace (--network container:pgdt_wh_drill: no network, no
     port) against 127.0.0.1, with db/flyway/warehouse.toml and the files above its baseline: info, baseline (the toml's), then the release's own
     sequence with its own flags (db/flyway/migrate.py's release_flags): validate, migrate (every file above it) and info; then a second migrate that
     must apply nothing; the password reaches Flyway by environment name;
 10. check that metadata.schema_migrations is a view that lists the rows it listed before and the versions Flyway applied.
With --upgrade-to 18 --upgrade-image TAG --new-image TAG (#786; by hand, never by the timer), the copy lives on the labelled named volume pgdt_wh_drill_data,
mounted at the 16 PGDATA as the record's data volume is, and only when it came back whole is the major upgrade of the production cut rehearsed on it.
With --build, the three images it runs are built first, --no-cache, before anything is restored (db/build_image.py's rehearsal_commands): the 18
server image (the --new-image tag without its -pgbackrest<v> suffix), --upgrade-image (db/Dockerfile's `upgrade` target) and --new-image
(db/pgbackrest/Dockerfile on the 18 server image); a build that fails stops the drill. Without it, the images must exist:
  U1. `pgbackrest stanza-create` of a throwaway stanza (pgdt-upgrade-drill) in a throwaway repository volume (pgdt_wh_drill_repo), never the live ones;
  U2. stop the copy cleanly, read pg_controldata, and move the 16 cluster into 16/data on the same volume (one mv, the cut's step);
  U3. in pgdt_wh_upgrade from --upgrade-image, --network none, the volume at /var/lib/postgresql: initdb of 18/data with the old cluster's encoding, locale,
      WAL segment size and checksum setting, `pg_upgrade --link --check`, `pg_upgrade --link --jobs 4` (its output printed), the old pg_hba.conf carried over;
  U4. pgdt_wh_drill again, from --new-image: `stanza-upgrade --no-online`, start the 18 server (archive_mode on, into the throwaway stanza only), update
      PostGIS (postgis_extensions_upgrade), h3 and h3_postgis where installed, then `vacuumdb --all --analyze-in-stages --missing-stats-only`;
  U5. judge the 18 copy as step 4 judges the 16 one, every table's rows equal to the 16 copy's, server_version_num 18xxxx, each extension at its default version;
  U6. a full backup of the 18 copy into the throwaway stanza, whose `info` must show the database histories 16 then 18;
  U7. print the downtime as the operator sees it (stop, move, pg_upgrade, start, extension updates, and their total), ANALYZE and pgBackRest apart, and the
      columns with an explicit collation other than C or POSIX (expected: none).
A small store's restic repository (--restic KIND, decision 0071; RESTIC_DRILLS: airflow of pgdt-svc, keycloak and pub of pgdt-prd): the newest snapshot (db/restic_store.py, the
key as RESTIC_PASSWORD in restic's environment only; its age at the start is the recovery point) is streamed by `restic dump latest <kind>.dump --tag <kind>` into
`pg_restore --exit-on-error` in the kind's drill copy, started from the running container's own image as the other copies are (pub's gets grants.yml's roles first, as roles.sql does above),
with no file on disk; then the rows of every table (pub's: of its four schemas) are counted on both sides, the running side read-only: a missing table or more rows in the copy
fails, fewer is information (the stores are written all the time). It prints the recovery time and the recovery point.
Only a drill container is ever written, started or removed (DRILL_CONTAINERS: pgdt_pub_drill, pgdt_kc_drill, pgdt_wh_drill, pgdt_wh_upgrade, pgdt_airflow_drill), by its own
name, and only when it carries the label pgdt.throwaway=true that db/rehearsal/lib.sh gives every throwaway: an unlabelled container of that name is left alone and the
drill stops. `docker rm -v` removes its anonymous data volume with it; the two named volumes of --upgrade-to (WH_VOLUMES) are removed after the containers, by the
same rule. The staging folder is deleted at the end; an archive is never moved or deleted. The running databases are only read, in read-only
sessions (default_transaction_read_only, given to the container as apply_pub's read-only mode gives it). Every failure is a line `FAIL: ...` and exit 1; a clean
drill's last line says `clean`, with the recovery time and the archive's age.
"""
import argparse
import datetime
import functools
import json
import os
import pathlib
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import time

HERE = pathlib.Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent), str(HERE.parent / "flyway")]      # db/pub, then db/ (archive_keycloak, archive_warehouse), db/flyway
import apply_pub  # noqa: E402  (it puts the repository root on the path)
import archive_keycloak as akc  # noqa: E402
import archive_pub as ap  # noqa: E402
import build_image  # noqa: E402  (db/build_image.py: the images of --upgrade-to, built with --build)
import dev_database as dd  # noqa: E402  (the warehouse's server settings and database name, for the pgBackRest drill)
import migrate as flyway_migrate  # noqa: E402  (db/flyway/migrate.py: the warehouse's Flyway configuration and the files above its baseline)
import restic_store  # noqa: E402  (db/restic_store.py: the small stores' restic repository, for the --restic drill)
import yaml  # noqa: E402
from archive_warehouse import Failure  # noqa: E402

from dt import db, paths  # noqa: E402

DRILL = "pgdt_pub_drill"
KC_DRILL = "pgdt_kc_drill"
WH_DRILL = "pgdt_wh_drill"                      # the warehouse of record's restore drill from its pgBackRest repository (--pgbackrest)
WH_UPGRADE = "pgdt_wh_upgrade"                  # the pg_upgrade throwaway of the major upgrade rehearsal (--upgrade-to)
# The small stores' restic drills (--restic KIND, decision 0071): {kind: the running container, the drill copy, the role, the database[, the schemas compared]}.
RESTIC_DRILLS = {"airflow": {"live": "pgdt_airflow_db", "drill": "pgdt_airflow_drill", "user": "airflow", "db": "airflow"},
                 "keycloak": {"live": "pgdt-prd-kcdb", "drill": KC_DRILL, "user": "keycloak", "db": "keycloak"},
                 "pub": {"live": "pgdt_pub_prd", "drill": DRILL, "user": apply_pub.ADMIN, "db": apply_pub.DATABASE, "schemas": ap.SCHEMAS}}
DRILL_CONTAINERS = (DRILL, KC_DRILL, WH_DRILL, WH_UPGRADE, *(d["drill"] for d in RESTIC_DRILLS.values()))   # the only containers this script starts or removes
WH_VOLUME = "pgdt_wh_drill_data"                # --upgrade-to: the copy's named data volume, the 16 PGDATA at its root as on the record's data volume
WH_UPGRADE_REPO = "pgdt_wh_drill_repo"          # --upgrade-to: a throwaway pgBackRest repository, never the live one
WH_VOLUMES = (WH_VOLUME, WH_UPGRADE_REPO)       # the only volumes this script creates or removes
THROWAWAY = ("pgdt.throwaway", "true")          # db/rehearsal/lib.sh's label: a container without it is never removed
DATABASE = "pgdt_pub"
SCHEMAS = ("pub", "pub_internal", "metadata", "tenancy")
def psql_run(container, data, quiet=False, single_transaction=False, user=None, database=DATABASE, timeout=1800, write=False, env=None):
    """(exit code, stdout, stderr) of a script sent on stdin. A session in any container but the publication database's drill copy is read-only: the server
    refuses a write in it. `user` defaults to apply_pub's administrative role; the Keycloak drill names its stack's user and database, the warehouse drill the
    server's role and its database, and a longer `timeout` for its counts. `write` lifts the read-only option in the warehouse drill copy, and only there (the
    handover rehearsal); `env` reaches psql by name only (`docker exec -e NAME`), never with its value on the command line."""
    if write and container != WH_DRILL:
        raise ValueError(f"a writing warehouse session runs only in {WH_DRILL}, not in {container}")
    guard = [] if container == DRILL or write else ["-e", apply_pub.READ_ONLY_OPTIONS]
    names = [a for name in (env or {}) for a in ("-e", name)]
    cmd = ["docker", "exec", "-i"] + guard + names + [container, "psql", "-U", user or apply_pub.ADMIN, "-d", database, "-X", "-At", "-v", "ON_ERROR_STOP=1"]
    cmd += (["-q"] if quiet else []) + (["-1"] if single_transaction else []) + ["-f", "-"]
    r = subprocess.run(cmd, input=data, capture_output=True, timeout=timeout, env=dict(os.environ, **env) if env else None)
    return r.returncode, r.stdout.decode("utf-8", "replace"), r.stderr.decode("utf-8", "replace")


def psql_in(container, sql=None, data=None, **session):
    code, out, err = psql_run(container, sql.encode("utf-8") if sql is not None else data, **session)
    if code != 0:
        sys.exit(f"psql failed in {container}: " + err[-600:])
    return out


# ---- the drill containers: started and removed here only ------------------------------------------------------------------------------------

def remove_drill(name, volume=False):
    """None once no container `name` is left, else why it was left alone. Only a drill container (DRILL_CONTAINERS) that carries db/rehearsal/lib.sh's
    label pgdt.throwaway=true is removed, with its anonymous data volume (docker rm -v); a running database, or any other name, is refused before Docker is asked.
    With `volume`, the same rule for one of the upgrade rehearsal's named volumes (WH_VOLUMES), which docker rm -v leaves."""
    allowed, kind = (WH_VOLUMES, "volumes") if volume else (DRILL_CONTAINERS, "containers")
    if name not in allowed:
        return f"refusing to remove {name}: this drill removes only its own {kind} {', '.join(allowed)}"
    docker = ["docker", "volume"] if volume else ["docker"]
    label = "{{ index ." + ("Labels" if volume else "Config.Labels") + f' "{THROWAWAY[0]}"' + " }}"
    r = subprocess.run([*docker, "inspect", "--format", label, name], capture_output=True, timeout=60)
    if r.returncode != 0:
        err = r.stderr.decode("utf-8", "replace")
        return None if "no such" in err.lower() else f"{' '.join(docker)} inspect {name} failed (exit {r.returncode}): {err.strip()[-300:]}"
    if r.stdout.decode("utf-8", "replace").strip() != THROWAWAY[1]:
        return f"refusing to remove {name}: it does not carry the label {'='.join(THROWAWAY)}, so no drill made it; it is left as it is"
    # a container goes with its anonymous volume (docker rm -f -v); a named volume is removed on its own
    rm = ["docker", "volume", "rm", name] if volume else ["docker", "rm", "-f", "-v", name]
    r = subprocess.run(rm, capture_output=True, timeout=300)
    if r.returncode != 0:
        return f"{' '.join(rm)} failed (exit {r.returncode}): {r.stderr.decode('utf-8', 'replace').strip()[-300:]}"
    return None


def start_drill(name, image, settings):
    """Start the drill container `name` from `image` and wait until its server is up: labelled pgdt.throwaway=true, no network and no published port (everything
    reaches it by docker exec), and no volume but the image's own anonymous one. `settings` ({name: value}) reach Docker in its environment, by name, never on
    its command line. The caller has removed a leftover of an earlier run first, by remove_drill's rule."""
    cmd =["docker", "run", "-d", "--name", name, "--label", "=".join(THROWAWAY), "--network", "none"]
    for key in settings:
        cmd += ["-e", key]
    r = subprocess.run(cmd + [image], capture_output=True, timeout=300, env=dict(os.environ, **settings))
    if r.returncode != 0:
        sys.exit(f"docker run of {name} from {image} failed (exit {r.returncode}): {r.stderr.decode('utf-8', 'replace').strip()[-300:]}")
    for _ in range(120):                              # the image restarts its server once while it initialises
        logs = subprocess.run(["docker", "logs", name], capture_output=True, timeout=60)
        if (logs.stdout + logs.stderr).count(b"ready to accept connections") >= 2:
            return
        time.sleep(2)
    sys.exit(f"the drill container {name} did not come up")


def docker_answers():
    r = subprocess.run(["docker", "version", "--format", "{{.Server.Version}}"], capture_output=True, timeout=60)
    if r.returncode != 0:
        sys.exit(f"Docker does not answer (docker version exit {r.returncode}); on a rootless account: export DOCKER_HOST=unix://$XDG_RUNTIME_DIR/docker.sock")


def archive_age(archive, now=None):
    """(the archive's written time in UTC, its age in hours): the recovery point a restore of it gives."""
    written = datetime.datetime.fromtimestamp(archive.stat().st_mtime, datetime.UTC)
    return written, max(0.0, ((now or datetime.datetime.now(datetime.UTC)) - written).total_seconds() / 3600)


def open_archive(seven, password, archive, stage, members=()):
    """`7z x` of the archive (only `members`, when named) into the staging folder, the key on 7-Zip's standard input."""
    ap.run([seven, "x", f"-o{stage}", "-y", str(archive), *members], 3600, "7z x", secret=True, feed=ap.key_stdin(password))


def tables(container):
    out = psql_in(container, db.bind("SELECT schemaname || '.' || tablename FROM pg_tables WHERE schemaname = ANY(%s) ORDER BY 1", [list(SCHEMAS)]))
    return [t for t in out.splitlines() if t]


def count(container, table):
    return int(psql_in(container, db.bind(db.sql.SQL("SELECT count(*) FROM {}").format(db.sql.Identifier(*table.split("."))))).strip())


def newest_archive(folder, pattern=ap.ARCHIVE):
    """The newest archive in the folder whose name `pattern` matches (pgdt_pub_YYYYMMDD_HHMMSS.7z; <stack>-<yyyymmdd>T<hhmmss>Z.7z for Keycloak), by the
    stamp in its name. Archives are only read: the drill never moves or deletes one."""
    found = [f for f in folder.iterdir() if pattern.match(f.name)] if folder.is_dir() else []
    if not found:
        sys.exit(f"no archive matching {pattern.pattern} in {folder}")
    return max(found, key=lambda f: f.name)


def compare(restored, live):
    """(failures, notes) from {table: rows} of the restored copy and of the running database."""
    failures = [f"{t}: not in the restored copy" for t in sorted(live) if t not in restored]
    failures += [f"{t}: {restored[t]:,} rows restored but only {live[t]:,} in the running database" for t in sorted(restored) if t in live and restored[t] > live[t]]
    notes = [f"{t}: {live[t] - restored[t]:,} more rows in the running database than in the archive" for t in sorted(restored) if t in live and live[t] > restored[t]]
    return failures, notes


def compare_migrations(done, manifest_migrations, repo):
    """(failures, notes): {version: sha256} the restored database records (`apply_pub.applied`), manifest.json's `version|sha256` lines, and {version: f} for the repository's files, f(recorded sha256) being "disk", "LF", "CRLF" or None
    (`apply_pub.recorded_form`): a hash equal in either line-end form is a note, any other is a failure. A version Flyway applied (sha256 "") counts by presence: its checksum is `flyway validate`'s."""
    listed = {str(m) for m in manifest_migrations or []}
    legacy = bool(listed) and not any(m.endswith("|") for m in listed)   # written before Flyway's versions entered the manifest (#922)
    recorded = {f"{v}|{h}" for v, h in done.items() if h or not legacy}
    failures = ["manifest.json lists no migrations"] if not listed else [] if recorded == listed else [
        f"the restored database records {sorted(recorded - listed)} that manifest.json does not list, and lacks {sorted(listed - recorded)}"]
    forms = {v: repo[v](h) for v, h in sorted(done.items()) if v in repo and h}
    failures += [f"{v}: recorded with a different hash than the file in this repository" for v, form in forms.items() if form is None]
    notes = [f"{v}: recorded with {form} line ends, the file here has the other; the content is the same" for v, form in forms.items() if form not in (None, "disk")]
    notes += [f"{v}: in this repository, not in the archive: a recovery applies it next" for v in sorted(repo) if v not in done]
    notes += [f"{v}: recorded in the archive, with no file in this checkout" for v in sorted(done) if v not in repo]
    flyway = [v for v, h in sorted(done.items()) if not h]
    notes += [f"{', '.join(flyway)}: in Flyway's history, whose checksums `flyway validate` checks, not this drill" + ("; this manifest predates their listing" if legacy else "")] if flyway else []
    return failures, notes


# ---- the Keycloak drill (--keycloak STACK) ----------------------------------------------------------------------------------------------------

KC_DUMP = "keycloak.dump"                       # archive_keycloak.dump_postgres's file; with manifest.json, the only members the drill opens
KC_REQUIRED = ("realm", "client", "user_entity", "credential")   # a store that serves anyone has rows in each: empty or missing in the copy is a failure
# Every statement the Keycloak drill sends, to the restored copy and to the running database alike, each in a read-only session. They read table names
# and counts only: never a user name, an e-mail address, a credential or a hash (a test holds them to that). The realm is archive_keycloak.REALM.
KC_SQL = {
    "tables": "SELECT tablename || '|' || (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM public.%I', tablename), false, true, '')))[1]::text"
              " FROM pg_tables WHERE schemaname = 'public' ORDER BY 1",
    "realm": "SELECT count(*) FROM public.realm WHERE name = 'pgdt'",
    "users": "SELECT count(*) FROM public.user_entity WHERE realm_id = (SELECT id FROM public.realm WHERE name = 'pgdt')"
             " AND service_account_client_link IS NULL",                  # the admin API's user list, which archive_keycloak counted, has no service account
    "clients": "SELECT count(*) FROM public.client WHERE realm_id = (SELECT id FROM public.realm WHERE name = 'pgdt')",
}


def kc_image(s):
    """The image of the stack's database service in its compose file: the one its running database uses (the production units take compose.yaml's digests)."""
    try:
        image = yaml.safe_load((akc.GATEWAY / s["compose"]).read_text(encoding="utf-8"))["services"][s["db_service"]]["image"]
    except (OSError, yaml.YAMLError, KeyError, TypeError) as e:
        sys.exit(f"the image of the service {s['db_service']} in {s['compose']} cannot be read: {type(e).__name__}: {e}")
    return image


def kc_tables(container, session):
    """{table: rows} of the public schema, in a read-only session."""
    out = psql_in(container, KC_SQL["tables"], **session)
    return {t: int(n) for t, n in (line.split("|", 1) for line in out.splitlines() if line)}


def kc_count(container, name, session):
    return int(psql_in(container, KC_SQL[name], **session).strip() or 0)


def kc_reason(err):
    """A pg_restore or psql error as one line, without the DETAIL a constraint error carries: its key values may be a user name or an address."""
    lines = [ln.strip() for ln in err.splitlines() if ("ERROR" in ln or "error:" in ln) and "DETAIL" not in ln and "Key (" not in ln]
    return re.sub(r"\)=\(.*?\)", ")=(...)", (lines[0] if lines else "no error line")[:240])


def compare_keycloak(restored, live, realm, users, clients, exported):
    """(failures, notes) from {table: rows} of the restored copy and of the running database, the count of the realm pgdt in the copy, its users and clients
    there, and the counts the archive's export recorded (manifest.json `counts`)."""
    failures = [f"{t}: not in the restored copy" for t in KC_REQUIRED if t not in restored]
    failures += [f"{t}: no rows in the restored copy" for t in KC_REQUIRED if restored.get(t) == 0]
    if realm != 1:
        failures.append(f"the realm {akc.REALM} is not in the restored copy")
    for what, n in (("users", users), ("clients", clients)):
        want = (exported or {}).get(what)
        if want is None:
            failures.append(f"manifest.json records no count of {what}")
        elif n != want:
            failures.append(f"{n:,} {what} of the realm {akc.REALM} restored, but the archive's export recorded {want:,}")
    notes = [f"{t}: in the running database, not in the restored copy (Keycloak's schema changed since the archive?)" for t in sorted(live)
             if t not in restored and t not in KC_REQUIRED]
    notes += [f"{t}: {restored[t]:,} rows restored, {live[t]:,} in the running database" for t in sorted(restored) if t in live and restored[t] != live[t]]
    return failures, notes


def keycloak_drill(a, step):
    s = akc.stack_settings(a.keycloak)
    if s["store"] != "postgres":
        sys.exit(f"the stack {a.keycloak} keeps Keycloak in the embedded file store (KC_DB {s['kc_db']}); this drill restores a PostgreSQL dump only")
    image = kc_image(s)
    session = {"user": s["db_user"], "database": s["db"]}
    docker_answers()
    live_name = akc.find_container(s["project"], s["db_service"])        # by its compose labels, as the backup finds it
    if live_name in DRILL_CONTAINERS:
        sys.exit(f"the running database of {a.keycloak} is named {live_name}, a drill container's name: the drill never takes it for its copy")
    seven = ap.find_seven_zip()
    try:                                                  # the folder and the key file are the Keycloak backup's host settings (dt/paths.py)
        archive = pathlib.Path(a.archive) if a.archive else newest_archive(pathlib.Path(paths.setting(akc.DIR_SETTING)), akc.archive_pattern(a.keycloak))
        env_file = a.env_file or paths.setting(ap.KEY_FILE_SETTING)
    except paths.Unset as e:
        sys.exit(str(e))
    password = ap.read_password(env_file)
    leftover = remove_drill(KC_DRILL)
    if leftover:
        sys.exit(leftover)
    stage = pathlib.Path(a.stage or tempfile.mkdtemp(prefix="pgdt_kc_drill_"))
    t0 = time.monotonic()
    written, age = archive_age(archive)
    try:
        print(f"archive {archive.name} ({archive.stat().st_size:,} bytes, written {written:%Y-%m-%d %H:%M} UTC, {age:.1f} h ago), staging in {stage}", flush=True)
        t = time.monotonic()
        open_archive(seven, password, archive, stage, (akc.MANIFEST, KC_DUMP))   # the export's JSON files, names and addresses, stay in the archive
        t = step("opened the dump and the manifest with the key", t)
        manifest = json.loads((stage / akc.MANIFEST).read_text(encoding="utf-8"))
        dump = stage / KC_DUMP
        if manifest.get("store") != "postgres" or not dump.is_file():
            sys.exit(f"{archive.name} holds no {KC_DUMP} (its manifest gives the store {manifest.get('store')!r}): not a backup of a PostgreSQL store")
        if akc.sha256(dump) != (manifest.get("files") or {}).get(KC_DUMP, {}).get("sha256"):
            sys.exit(f"the sha256 of {KC_DUMP} does not match manifest.json: the backup is damaged")
        t = step(f"dump {dump.stat().st_size:,} bytes, the sha256 manifest.json gives", t)
        start_drill(KC_DRILL, image, {"POSTGRES_PASSWORD": secrets.token_hex(16), "POSTGRES_USER": s["db_user"], "POSTGRES_DB": s["db"]})
        t = step(f"container {KC_DRILL} up from {image}, no network", t)
        docker(["docker", "cp", str(dump), f"{KC_DRILL}:/tmp/{KC_DUMP}"], 1800, "docker cp of the dump")
        r = subprocess.run(["docker", "exec", KC_DRILL, "pg_restore", "-U", s["db_user"], "-d", s["db"], "--exit-on-error", f"/tmp/{KC_DUMP}"],
                           capture_output=True, timeout=3600)
        if r.returncode != 0:
            sys.exit("pg_restore failed: " + kc_reason(r.stderr.decode("utf-8", "replace")))
        t = step("dump restored", t)
        restored, live = kc_tables(KC_DRILL, session), kc_tables(live_name, session)
        realm, users, clients = (kc_count(KC_DRILL, name, session) for name in ("realm", "users", "clients"))
        step(f"counted {len(restored)} restored tables against {len(live)} in {live_name}, read-only on both", t)
        exported = manifest.get("counts") or {}
        print(f"   realm {akc.REALM}: {'present' if realm == 1 else 'MISSING'}; {users:,} users and {clients:,} clients restored, the archive's export recorded "
              f"{exported.get('users', '?')} and {exported.get('clients', '?')}")
        print("   rows restored (running): " + ", ".join(f"{t} {restored.get(t, 0):,} ({live.get(t, 0):,})" for t in KC_REQUIRED))
        failures, notes = compare_keycloak(restored, live, realm, users, clients, exported)
        for n in notes:
            print("   note: " + n)
        for f in failures:
            print("   FAIL: " + f)
        total = time.monotonic() - t0
        print(f"Keycloak restore drill of {a.keycloak} {'FAILED' if failures else 'clean'}: {sum(restored.values()):,} rows in {len(restored)} tables; "
              f"the whole run took {total:.0f} s ({total / 60:.1f} min); the archive was {age:.1f} h old")
        result = 1 if failures else 0
    finally:
        leftover = remove_drill(KC_DRILL)                 # only our own container, by name and label, with its anonymous volume
        shutil.rmtree(stage, ignore_errors=True)
        if leftover:
            print("FAIL: " + leftover, flush=True)
    return 1 if leftover else result


# ---- the warehouse of record's restore drill from pgBackRest (--pgbackrest STANZA --container NAME; decision 0062) ---------------------------------

WH_DATA = "/var/lib/postgresql/data"
WH_REPO = "/var/lib/pgbackrest"                 # where the live container mounts its repository volume, and the drill, read-only
WH_KEY_ENV = "PGBACKREST_REPO1_CIPHER_PASS"      # the repository's cipher key reaches the drill container by this name, never on a command line
WH_ROOT = "/var/lib/postgresql"                  # --upgrade-to: where the 18 images mount WH_VOLUME (their VOLUME); the 16 cluster is moved to 16/data in it
WH_UPGRADE_REPO_PATH = "/var/lib/pgbackrest-upgrade"   # where WH_UPGRADE_REPO is mounted, beside the live repository, never over it
WH_UPGRADE_STANZA = "pgdt-upgrade-drill"         # the throwaway stanza in WH_UPGRADE_REPO, never the live one
WH_OLD = 16                                      # the major the warehouse runs (db/Dockerfile)
WH_UPGRADE_JOBS = 4                              # pg_upgrade --jobs, as pgbackrest.conf's process-max
WH_SERVER_LOG = "/tmp/drill_server.log"         # the copy's server log (pg_ctl -l), whose tail a failed psql call in the copy prints
WH_LOG_LINES = 30
WH_SPACE = 1.2                                   # free space on Docker's data root, as a multiple of the newest backup's database size
WH_SHARED_BUFFERS = "shared_buffers=2GB"
WH_CONNECTIONS = next(s for s in dd.SERVER if s.startswith("max_connections="))   # a recovered server must allow at least what the live one did
WH_TIMEOUT = {"restore": 8 * 3600, "recovery": 8 * 3600, "sql": 8 * 3600, "docker": 300}
WH_FACTS_SQL = """
SELECT 'policies|' || count(*) FROM pg_policies WHERE tablename IN ('substation_master', 'estimation_run');
SELECT 'policy_names|' || coalesce(string_agg(tablename || '.' || policyname, ',' ORDER BY tablename, policyname), '')
  FROM pg_policies WHERE tablename IN ('substation_master', 'estimation_run');
SELECT 'replay|' || coalesce(extract(epoch FROM pg_last_xact_replay_timestamp())::text, '');
SELECT 'registers|' || count(*) FROM pg_class WHERE relname = 'substation_master' AND relkind IN ('r', 'p');
SELECT 'register_rows|' || coalesce(sum((xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM %s', c.oid::regclass::text), false, true, '')))[1]::text::bigint), -1)
  FROM pg_class c WHERE c.relname = 'substation_master' AND c.relkind IN ('r', 'p');
"""
# Every table, as check.sql counts them: ordinary and partitioned tables outside the server's schemas and not an extension's own, each with its row count.
WH_TABLES_SQL = """
SELECT n.nspname || '.' || c.relname || '|' || (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r', 'p') AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%'
   AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
 ORDER BY 1;
"""


def wh_run(argv, timeout, what, env=None, errors_first=False):
    """stdout of a Docker command of this drill; a failure stops the drill, naming the step. Nothing of the output is echoed on failure but the tails of
    both streams: pgBackRest writes its errors to stdout (exit 31 of 2026-12-10 printed nothing on stderr). Neither carries the key: pgBackRest redacts it.
    With `errors_first` (Flyway's commands) the two streams go through error_first instead, so the error lines come before the tail (#552)."""
    r = subprocess.run(argv, capture_output=True, timeout=timeout, env=env)
    if r.returncode != 0:
        out, err = r.stdout.decode("utf-8", "replace").strip(), r.stderr.decode("utf-8", "replace").strip()
        if errors_first:
            sys.exit(f"{what} failed (exit {r.returncode}):\n" + error_first("\n".join(t for t in (out, err) if t)))
        tails = " | ".join(t for t in (out[-300:], err[-300:]) if t)
        sys.exit(f"{what} failed (exit {r.returncode}): {tails}")
    return r.stdout.decode("utf-8", "replace")


def wh_sql(container, sql):
    """The rows of a script sent to psql in `container` by psql_run, as the server's own role (named by dt.db.client): the drill counts every table, which a
    session under row security would not see whole. Every session of this drill, in the copy as in the running warehouse, is read-only."""
    code, out, err = psql_run(container, sql.encode("utf-8"), user=dd.SUPERUSER, database=dd.DEFAULT_DB, timeout=WH_TIMEOUT["sql"])
    if code != 0:
        if container == WH_DRILL:
            print_server_log(container)
        sys.exit(f"psql failed in {container}: " + err[-400:])
    return out


def print_server_log(container):
    """Print the last WH_LOG_LINES lines of the copy's server log, so that a failure after pg_ctl start names its cause: `pg_ctl -w` returns once the server
    answers, and the server may stop after that (a recovery that ends early, a setting refused). The log holds no secret: pgBackRest redacts the cipher pass."""
    try:
        r = subprocess.run(["docker", "exec", "-u", "postgres", container, "tail", "-n", str(WH_LOG_LINES), WH_SERVER_LOG],
                           capture_output=True, timeout=WH_TIMEOUT["docker"])
        text = (r.stdout + r.stderr).decode("utf-8", "replace").rstrip()
    except (OSError, subprocess.SubprocessError) as e:
        text = f"(not read: {type(e).__name__})"
    print(f"   the last {WH_LOG_LINES} lines of {WH_SERVER_LOG} in {container}:", flush=True)
    for line in text.splitlines() or ["(empty)"]:
        print("   | " + line, flush=True)


def wh_pairs(text):
    return dict(line.split("|", 1) for line in text.splitlines() if "|" in line)


def newest_backup(info, stanza):
    """(the newest backup of the stanza by its stop time, from `pgbackrest --output=json info`); the drill stops when there is none."""
    entry = next((s for s in info if isinstance(s, dict) and s.get("name") == stanza), None)
    backups = sorted((entry or {}).get("backup") or [], key=lambda b: b["timestamp"]["stop"])
    if not backups:
        sys.exit(f"the stanza {stanza} has no backup in `pgbackrest info`: nothing to restore")
    return backups[-1]


def space_problem(free, size, full=0):
    """None when `free` bytes on Docker's data root are at least WH_SPACE times the newest backup's database size `size`, plus `full`, the repository size of
    the newest full backup (--upgrade-to takes one into its throwaway repository), else why the drill must not start."""
    if free is None:
        return "the free space on Docker's data root cannot be measured by this account: refusing to start a restore that may fill the disk"
    if free < WH_SPACE * size + full:
        plus = f" plus a full backup's repository size ({full / 2**30:,.1f} GiB)" if full else ""
        return (f"the free space on Docker's data root, {free / 2**30:,.1f} GiB, is under {WH_SPACE} times the newest backup's database size "
                f"({size / 2**30:,.1f} GiB){plus}: refusing to start a restore that may fill the disk")
    return None


def restore_argv(container, stanza):
    """The restore, run as postgres in the drill container: the newest backup, then every WAL segment of the archive (pgBackRest's default type, which a
    disaster restore uses), promoted at the end, and archive_mode off in the copy, so that the copy can never write WAL into the live stanza. A recovery to
    a named time is done by hand (RUNBOOK)."""
    return ["docker", "exec", "-u", "postgres", container, "pgbackrest", f"--stanza={stanza}", "--type=default", "--archive-mode=off",
            "restore"]


def wh_argv(name, image, mounts, pgdata=WH_DATA, key=True):
    """`docker run` of a container of this drill: labelled throwaway, no network, no published port, the volumes `mounts` and no other but the image's anonymous
    one, and only the names of the key (when `key`) and of the data path in the environment. Its servers and tools are started by docker exec."""
    return ["docker", "run", "-d", "--name", name, "--label", "=".join(THROWAWAY), "--network", "none", "--shm-size=1g",
            *(["-e", WH_KEY_ENV] if key else []), "-e", f"PGBACKREST_PG1_PATH={pgdata}", *[a for m in mounts for a in ("--volume", m)],
            "--entrypoint", "sleep", image, "infinity"]


def drill_run_argv(image, repo_volume, upgrade=False):
    """`docker run` of the drill container: an anonymous data volume (the image's own) and the live repository volume mounted read-only. With `upgrade`, the
    named throwaway WH_VOLUME at the 16 image's PGDATA instead (the record's layout: the volume's root is PGDATA, and the image's VOLUME is not shadowed by an
    anonymous one) and the throwaway repository beside the live one."""
    extra = [f"{WH_VOLUME}:{WH_DATA}", f"{WH_UPGRADE_REPO}:{WH_UPGRADE_REPO_PATH}"] if upgrade else []
    return wh_argv(WH_DRILL, image, [f"{repo_volume}:{WH_REPO}:ro", *extra])


def server_options(rehearse=False):
    """The copy's server settings; a handover rehearsal also has it listen on 127.0.0.1, the loopback of its own network namespace, for Flyway's JDBC."""
    return f"-c {WH_SHARED_BUFFERS} -c {WH_CONNECTIONS} -c archive_mode=off" + (" -c listen_addresses=127.0.0.1" if rehearse else "")


def judge_warehouse(copy, live, start, promoted, restored, live_tables):
    """(failures, notes) of the restored copy against the running warehouse. `copy` and `live` are WH_FACTS_SQL's pairs, `start` and `promoted` are the
    drill's start and the copy's promotion as epoch seconds, `restored` and `live_tables` are {table: rows}. Recovery to the end of the archive keeps reading
    the live repository, so a transaction the warehouse archived during the drill may be replayed: later than the start is a note, later than the promotion
    cannot be and fails. A missing table or more rows in the copy fails; fewer rows is information (writes not yet archived, or made during the drill)."""
    failures, notes = [], []
    if copy.get("policies") != live.get("policies"):
        failures.append(f"{copy.get('policies')} row-security policies on substation_master and estimation_run in the copy, "
                        f"{live.get('policies')} in the running warehouse")
    elif copy.get("policy_names") != live.get("policy_names"):
        failures.append("the row-security policies on substation_master and estimation_run are not the running warehouse's, by name")
    if not copy.get("replay"):
        notes.append("no transaction was replayed after the backup: the copy is the backup's own state")
    elif float(copy["replay"]) > promoted:
        failures.append("the copy's last replayed transaction is later than its promotion")
    elif float(copy["replay"]) > start:
        notes.append("the copy replayed a transaction the warehouse archived during the drill")
    if copy.get("registers") != "1" or live.get("registers") != "1":
        failures.append(f"the register substation_master is {copy.get('registers')} table(s) in the copy and {live.get('registers')} in the running warehouse, not one each")
    elif copy.get("register_rows") != live.get("register_rows"):
        failures.append(f"the register has {copy.get('register_rows')} rows in the copy and {live.get('register_rows')} in the running warehouse")
    more, info = compare(restored, live_tables)
    return failures + more, notes + info


def warehouse_drill(a, step):
    stanza, live_name = a.pgbackrest, a.container
    if live_name == WH_DRILL:
        sys.exit(f"--container names the drill container {WH_DRILL}: the drill compares its copy with the running warehouse")
    if a.rehearse_handover and not flyway_pinned():
        sys.exit(f"--rehearse-handover: FLYWAY_DIGEST in {pathlib.Path(__file__).name} is not the sha256 digest of flyway/flyway:{FLYWAY_VERSION}; "
                 "the rehearsal never runs an image by its tag alone")
    builds = build_image.rehearsal_commands(str(a.upgrade_to), a.upgrade_image, a.new_image) if a.build else []   # a tag it cannot build stops here
    docker_answers()
    if builds:                                        # before the space check, which then sees the disk the images took
        t = time.monotonic()
        build_image.build(builds)
        step(f"built {', '.join(cmd[cmd.index('-t') + 1] for cmd in builds)}, --no-cache", t)
    exec_live = ["docker", "exec", "-u", "postgres", live_name]
    info = json.loads(wh_run([*exec_live, "pgbackrest", f"--stanza={stanza}", "--output=json", "info"], WH_TIMEOUT["docker"], f"pgbackrest info in {live_name}"))
    newest = newest_backup(info, stanza)
    size = newest["info"]["size"]
    full = 0
    if a.upgrade_to:                                  # the throwaway repository takes a full backup of the 18 copy: about what the newest full took
        entry = next(s for s in info if isinstance(s, dict) and s.get("name") == stanza)       # newest_backup has found it
        full = max((b["info"]["repository"]["size"] for b in entry["backup"] if b["type"] == "full"), default=size)
    root = wh_run(["docker", "info", "--format", "{{.DockerRootDir}}"], WH_TIMEOUT["docker"], "docker info").strip()
    try:
        free = shutil.disk_usage(root).free
    except OSError:
        free = None
    problem = space_problem(free, size, full)
    if problem:
        sys.exit(problem)
    image = wh_run(["docker", "inspect", "--format", "{{.Config.Image}}", live_name], WH_TIMEOUT["docker"], f"docker inspect of {live_name}").strip()
    repo = wh_run(["docker", "inspect", "--format", '{{range .Mounts}}{{if eq .Destination "' + WH_REPO + '"}}{{.Name}}{{end}}{{end}}', live_name],
                  WH_TIMEOUT["docker"], f"docker inspect of {live_name}").strip()
    if not repo:
        sys.exit(f"{live_name} has no volume mounted at {WH_REPO}: its pgBackRest repository is not a named volume the drill can mount")
    try:
        key = ap.read_password(a.env_file or paths.setting(ap.KEY_FILE_SETTING))
    except paths.Unset as e:
        sys.exit(str(e))
    volumes = WH_VOLUMES if a.upgrade_to else ()
    leftover = cleanup(volumes)
    if leftover:
        sys.exit(leftover)
    t0 = time.monotonic()
    start = datetime.datetime.now(datetime.UTC)
    print(f"stanza {stanza} in {live_name}: newest backup {newest['label']} ({newest['type']}, database {size:,} bytes); free space {free / 2**30:,.1f} GiB; "
          f"drill start {start:%Y-%m-%d %H:%M:%S} UTC, recovery to the end of the archive; image {image}; repository volume {repo}, read-only", flush=True)
    try:
        t = time.monotonic()
        for v in volumes:
            wh_run(["docker", "volume", "create", "--label", "=".join(THROWAWAY), v], WH_TIMEOUT["docker"], f"docker volume create {v}")
        wh_run(drill_run_argv(image, repo, bool(a.upgrade_to)), WH_TIMEOUT["docker"], f"docker run of {WH_DRILL}", env=dict(os.environ, **{WH_KEY_ENV: key}))
        t = step(f"container {WH_DRILL} up from {image}, no network, repository read-only", t)
        wh_run(restore_argv(WH_DRILL, stanza), WH_TIMEOUT["restore"], "pgbackrest restore")
        restore_s = time.monotonic() - t
        t = step("pgbackrest restore of the newest backup, recovery to the end of the archive, promote, archive_mode off", t)
        wh_run(["docker", "exec", "-u", "postgres", WH_DRILL, "pg_ctl", "-D", WH_DATA, "-w", "-t", "3600", "-l", WH_SERVER_LOG, "-o", server_options(a.rehearse_handover), "start"],
               WH_TIMEOUT["docker"] + 3600, "pg_ctl start of the copy")
        deadline = time.monotonic() + WH_TIMEOUT["recovery"]
        while wh_sql_pair(WH_DRILL, "SELECT 'recovery|' || pg_is_in_recovery()::text;", "recovery") != "false":
            if time.monotonic() > deadline:
                sys.exit(f"the copy was still in recovery after {WH_TIMEOUT['recovery']} s")
            time.sleep(10)
        recovery_s = time.monotonic() - t
        promoted = time.time()
        t = step("server started, recovered to the end of the archive and promoted", t)
        copy, live = wh_pairs(wh_sql(WH_DRILL, WH_FACTS_SQL)), wh_pairs(wh_sql(live_name, WH_FACTS_SQL))
        restored, live_tables = wh_pairs(wh_sql(WH_DRILL, WH_TABLES_SQL)), wh_pairs(wh_sql(live_name, WH_TABLES_SQL))
        restored, live_tables = ({k: int(v) for k, v in d.items()} for d in (restored, live_tables))
        failures, notes = judge_warehouse(copy, live, start.timestamp(), promoted, restored, live_tables)
        checks_s = time.monotonic() - t
        step(f"counted {len(restored)} restored tables against {len(live_tables)} in {live_name}, read-only on the running side", t)
        for n in notes:
            print("   note: " + n)
        for f in failures:
            print("   FAIL: " + f)
        total = time.monotonic() - t0
        replay = float(copy["replay"]) if copy.get("replay") else None
        rpo = f"{max(0.0, start.timestamp() - replay) / 60:.1f} min" if replay is not None else "not measured (no transaction replayed)"
        print(f"RTO: restore {restore_s:.0f} s, recovery {recovery_s:.0f} s, checks {checks_s:.0f} s, total {total:.0f} s ({total / 60:.1f} min); "
              f"RPO: {rpo} (the drill's start minus the copy's last replayed transaction; on a quiet warehouse, the time since its last write)")
        what = "warehouse restore drill"
        if a.rehearse_handover:
            what += " and handover rehearsal"
            if failures:
                print("   handover rehearsal: not run, the restore did not come back whole")
            else:
                print(f"handover rehearsal: {', '.join(rehearse_handover(step)) or 'nothing'} applied by Flyway on {WH_DRILL}")
        if a.upgrade_to:
            what += f" and {WH_OLD} to {a.upgrade_to} upgrade rehearsal"
            if failures:
                print("   upgrade rehearsal: not run, the restore did not come back whole")
            else:
                failures = upgrade_copy(a, key, live, live_tables, restored, step)
                for f in failures:
                    print("   FAIL: " + f)
        print(f"{what} of {stanza} {'FAILED' if failures else 'clean'}: {sum(restored.values()):,} rows in {len(restored)} tables")
        result = 1 if failures else 0
    finally:
        leftover = cleanup(volumes)                       # only our own containers and volumes, by name and label
        if leftover:
            print("FAIL: " + leftover, flush=True)
    return 1 if leftover else result


def cleanup(volumes=()):
    """None once the warehouse drill's container (with its anonymous volume) and, for --upgrade-to, its pg_upgrade container and then `volumes`, which a
    container may hold until it is gone, are removed by remove_drill's rule, else every reason one was left alone."""
    names = (WH_DRILL, WH_UPGRADE) if volumes else (WH_DRILL,)
    left = [remove_drill(name) for name in names] + [remove_drill(v, volume=True) for v in volumes]
    return "; ".join(r for r in left if r) or None


def wh_sql_pair(container, sql, key):
    return wh_pairs(wh_sql(container, sql)).get(key)


# ---- the major upgrade rehearsal on the warehouse drill copy (--upgrade-to 18 --upgrade-image TAG --new-image TAG; #786) ------------------------------

TEMPLATE_SQL = "SELECT 'template|' || pg_encoding_to_char(encoding) || '|' || datcollate || '|' || datctype || '|' || datlocprovider FROM pg_database WHERE datname = 'template1';"
# The upgraded copy's own facts: its server version, each extension's version beside the image's default, and every table column with an explicit collation
# other than C or POSIX, whose order may differ under trixie's glibc (the default collation is C, so none is expected).
UPGRADE_SQL = """
SELECT 'version|' || current_setting('server_version_num');
SELECT 'ext ' || e.extname || '|' || e.extversion || '|' || coalesce(a.default_version, '') FROM pg_extension e LEFT JOIN pg_available_extensions a ON a.name = e.extname;
SELECT 'collation ' || n.nspname || '.' || r.relname || '.' || t.attname || '|' || c.collname
  FROM pg_attribute t JOIN pg_class r ON r.oid = t.attrelid JOIN pg_namespace n ON n.oid = r.relnamespace JOIN pg_collation c ON c.oid = t.attcollation
 WHERE t.attnum > 0 AND NOT t.attisdropped AND r.relkind IN ('r', 'p', 'm') AND c.collname NOT IN ('default', 'C', 'POSIX')
   AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%';
"""
# The statements that bring the extensions to the new image's versions, each run only when its extension is installed: PostGIS's own function (it updates
# postgis and every postgis_* extension), then h3 and h3_postgis.
EXTENSION_UPDATES = {"postgis": "SELECT postgis_extensions_upgrade();", "h3": "ALTER EXTENSION h3 UPDATE;", "h3_postgis": "ALTER EXTENSION h3_postgis UPDATE;"}
DOWNTIME = ("stop", "move", "pg_upgrade", "start", "extension updates")   # the window as the operator sees it: the writers are paused for all of it


def bindir(major):
    return f"/usr/lib/postgresql/{major}/bin"


def datadir(major):
    return f"{WH_ROOT}/{major}/data"


def move_argv():
    """The one move of the production cut, in the stopped 16 copy: every entry at the volume's root (the 16 PGDATA) into 16/data on the same filesystem,
    renames and no copy, so that the 18 images, which mount the volume one level up, find the old cluster at WH_ROOT/16/data."""
    script = (f"set -e; cd {WH_DATA}; mkdir -m 0700 {WH_OLD} {WH_OLD}/data; "
              f"find . -mindepth 1 -maxdepth 1 ! -name {WH_OLD} -exec mv -t {WH_OLD}/data -- {{}} +")
    return ["docker", "exec", "-u", "postgres", WH_DRILL, "sh", "-c", script]


def initdb_argv(controldata, template, major):
    """initdb of the new cluster with what pg_upgrade needs equal on both sides: template1's encoding and locale (TEMPLATE_SQL's row), and from the old
    cluster's `pg_controldata` the WAL segment size and the checksum setting: 18's initdb turns checksums on by default, so an old cluster without them
    needs --no-data-checksums. Only the libc locale provider is carried; another stops the rehearsal."""
    fields = {k.strip(): v.strip() for k, v in (line.split(":", 1) for line in controldata.splitlines() if ":" in line)}
    encoding, collate, ctype, provider = template.split("|")
    if provider != "c":
        sys.exit(f"template1 of the {WH_OLD} copy has the locale provider {provider!r}: this rehearsal carries libc ('c') only")
    if "Data page checksum version" not in fields or "Bytes per WAL segment" not in fields:
        sys.exit("pg_controldata of the stopped copy names no checksum version or WAL segment size")
    checksums = "--no-data-checksums" if fields["Data page checksum version"] == "0" else "--data-checksums"
    return [f"{bindir(major)}/initdb", "-D", datadir(major), "-U", dd.SUPERUSER, f"--encoding={encoding}", f"--lc-collate={collate}", f"--lc-ctype={ctype}",
            "--locale-provider=libc", f"--wal-segsize={int(fields['Bytes per WAL segment']) // 2**20}", "--auth-local=trust", checksums]


def pg_upgrade_argv(major, check):
    """pg_upgrade in WH_UPGRADE, as postgres in the volume's root (its scripts and socket go there): --link with --check first, then the run itself."""
    return ["docker", "exec", "-u", "postgres", "-w", WH_ROOT, WH_UPGRADE, f"{bindir(major)}/pg_upgrade", "-b", bindir(WH_OLD), "-B", bindir(major),
            "-d", datadir(WH_OLD), "-D", datadir(major), "-U", dd.SUPERUSER, "--link", *(["--check"] if check else [f"--jobs={WH_UPGRADE_JOBS}"])]


def backrest_argv(*args):
    """pgbackrest in the drill container against the throwaway stanza and repository only (never the live ones), the data path from the container's environment."""
    return ["docker", "exec", "-u", "postgres", WH_DRILL, "pgbackrest", f"--stanza={WH_UPGRADE_STANZA}", f"--repo1-path={WH_UPGRADE_REPO_PATH}",
            "--pg1-socket-path=/var/run/postgresql", *args]


def upgraded_options():
    """The upgraded copy's server settings: archive_mode on, for its full backup, into the throwaway stanza and repository only; the live repository is not
    mounted in its container at all."""
    push = f"pgbackrest --stanza={WH_UPGRADE_STANZA} --repo1-path={WH_UPGRADE_REPO_PATH} archive-push %p"
    return f"-c {WH_SHARED_BUFFERS} -c {WH_CONNECTIONS} -c archive_mode=on -c archive_command='{push}'"


def extension_updates(installed):
    return [sql for name, sql in EXTENSION_UPDATES.items() if name in installed]


def judge_upgrade(facts, major):
    """(failures, collations) of UPGRADE_SQL's pairs from the upgraded copy: the server must be `major` and every extension at the new image's default version;
    the columns with an explicit collation other than C or POSIX are listed (expected: none), not judged."""
    failures = [] if re.fullmatch(rf"{major}\d{{4}}", facts.get("version", "")) else [f"server_version_num is {facts.get('version')!r}, not {major}xxxx"]
    for name, versions in sorted(facts.items()):
        have, default = (versions.split("|", 1) + [""])[:2]
        if name.startswith("ext ") and have != default:
            failures.append(f"the extension {name[4:]} is at {have}, not the new image's default {default or '(none)'}")
    return failures, [f"{name[10:]} ({c})" for name, c in sorted(facts.items()) if name.startswith("collation ")]


def downtime_report(seconds):
    """The lines that say what the rehearsal measured: the window step by step and its total, then ANALYZE (the server answers meanwhile) and pgBackRest apart."""
    total = sum(seconds[k] for k in DOWNTIME)
    lines = ["downtime: " + ", ".join(f"{k} {seconds[k]:.0f} s" for k in DOWNTIME) + f"; total {total:.0f} s ({total / 60:.1f} min)",
             f"apart: ANALYZE of the missing statistics {seconds['analyze']:.0f} s, the server answering"]
    if "pgbackrest" in seconds:
        lines.append(f"apart: pgBackRest stanza-create, stanza-upgrade, full backup and info {seconds['pgbackrest']:.0f} s")
    return lines


def upgrade_copy(a, key, live, live_tables, restored, step):
    """failures of the major upgrade rehearsal on the restored, judged 16 copy (the docstring's steps U1 to U7). A step that goes wrong stops the drill
    naming it; the caller removes every container and volume. The running warehouse is only read, and its repository is never written."""
    major, seconds, env = a.upgrade_to, {}, dict(os.environ, **{WH_KEY_ENV: key})
    exec_drill, exec_up = ["docker", "exec", "-u", "postgres", WH_DRILL], ["docker", "exec", "-u", "postgres", "-w", WH_ROOT, WH_UPGRADE]
    docker_t, long_t = WH_TIMEOUT["docker"], WH_TIMEOUT["restore"]
    print(f"upgrade rehearsal {WH_OLD} to {major} on {WH_VOLUME}: pg_upgrade from {a.upgrade_image}, the {major} server from {a.new_image}", flush=True)
    t = time.monotonic()
    wh_run(backrest_argv("stanza-create"), docker_t, "pgbackrest stanza-create of the throwaway stanza")
    seconds["pgbackrest"] = time.monotonic() - t
    t = step(f"stanza {WH_UPGRADE_STANZA} created on the {WH_OLD} copy in the throwaway repository {WH_UPGRADE_REPO}", t)
    template = wh_sql_pair(WH_DRILL, TEMPLATE_SQL, "template")
    t = time.monotonic()
    wh_run([*exec_drill, "pg_ctl", "-D", WH_DATA, "-m", "fast", "-w", "-t", "3600", "stop"], docker_t + 3600, "pg_ctl stop of the copy")
    controldata = wh_run([*exec_drill, "pg_controldata", "-D", WH_DATA], docker_t, "pg_controldata of the copy")
    seconds["stop"] = time.monotonic() - t
    t = step(f"the {WH_OLD} copy stopped cleanly (pg_ctl -m fast)", t)
    wh_run(move_argv(), docker_t, f"the move into {WH_OLD}/data")
    seconds["move"] = time.monotonic() - t
    t = step(f"moved into {WH_OLD}/data on the same volume", t)
    leftover = remove_drill(WH_DRILL)                 # the 16 container goes; the named volume stays
    if leftover:
        sys.exit(leftover)
    wh_run(wh_argv(WH_UPGRADE, a.upgrade_image, [f"{WH_VOLUME}:{WH_ROOT}"], datadir(major), key=False), docker_t, f"docker run of {WH_UPGRADE}")
    wh_run([*exec_up, *initdb_argv(controldata, template, major)], docker_t, f"initdb of {datadir(major)}")
    for check in (True, False):
        out = wh_run(pg_upgrade_argv(major, check), long_t, "pg_upgrade --check" if check else "pg_upgrade --link")
        for line in out.splitlines():
            print("   | " + line)
    wh_run([*exec_up, "cp", f"{datadir(WH_OLD)}/pg_hba.conf", f"{datadir(major)}/pg_hba.conf"], docker_t, "the copy of pg_hba.conf")
    leftover = remove_drill(WH_UPGRADE)
    if leftover:
        sys.exit(leftover)
    seconds["pg_upgrade"] = time.monotonic() - t
    t = step(f"initdb, pg_upgrade --check and pg_upgrade --link --jobs={WH_UPGRADE_JOBS}, no network", t)
    mounts = [f"{WH_VOLUME}:{WH_ROOT}", f"{WH_UPGRADE_REPO}:{WH_UPGRADE_REPO_PATH}"]
    wh_run(wh_argv(WH_DRILL, a.new_image, mounts, datadir(major)), docker_t, f"docker run of {WH_DRILL} from {a.new_image}", env=env)
    u = time.monotonic()
    wh_run(backrest_argv("--no-online", "stanza-upgrade"), docker_t, "pgbackrest stanza-upgrade of the throwaway stanza")
    seconds["pgbackrest"] += time.monotonic() - u
    t += time.monotonic() - u                         # the stanza-upgrade is counted with pgBackRest, not in the window
    wh_run([*exec_drill, "pg_ctl", "-D", datadir(major), "-w", "-t", "3600", "-l", WH_SERVER_LOG, "-o", upgraded_options(), "start"],
           docker_t + 3600, f"pg_ctl start of the {major} copy")
    seconds["start"] = time.monotonic() - t
    t = step(f"the {major} server started on the upgraded copy", t)
    updates = extension_updates({name[4:] for name in wh_pairs(wh_sql(WH_DRILL, UPGRADE_SQL)) if name.startswith("ext ")})
    for sql in updates:
        wh_write(sql, sql)
    seconds["extension updates"] = time.monotonic() - t
    t = step("extensions updated: " + (" ".join(updates) or "none installed"), t)
    wh_run([*exec_drill, "vacuumdb", "--all", "--analyze-in-stages", "--missing-stats-only"], WH_TIMEOUT["sql"], "vacuumdb --analyze-in-stages")
    seconds["analyze"] = time.monotonic() - t
    t = step("vacuumdb --all --analyze-in-stages --missing-stats-only", t)
    facts = wh_pairs(wh_sql(WH_DRILL, WH_FACTS_SQL))
    tables = {k: int(v) for k, v in wh_pairs(wh_sql(WH_DRILL, WH_TABLES_SQL)).items()}
    failures, _ = judge_warehouse(dict(facts, replay=""), live, 0.0, 0.0, tables, live_tables)   # its replay was the 16 copy's, judged there
    failures += [f"{tb}: {restored.get(tb)} rows in the {WH_OLD} copy, {tables.get(tb)} after the upgrade" for tb in sorted(set(restored) | set(tables))
                 if restored.get(tb) != tables.get(tb)]
    more, collations = judge_upgrade(wh_pairs(wh_sql(WH_DRILL, UPGRADE_SQL)), major)
    failures += more
    t = step(f"judged the {major} copy against {a.container} and the {WH_OLD} copy, read-only", t)
    u = time.monotonic()
    wh_run(backrest_argv("--type=full", "backup"), long_t, "pgbackrest full backup of the upgraded copy")
    info = json.loads(wh_run(backrest_argv("--output=json", "info"), docker_t, "pgbackrest info of the throwaway stanza"))
    histories = [str(h.get("version")) for s in info if s.get("name") == WH_UPGRADE_STANZA for h in s.get("db") or []]
    if histories != [str(WH_OLD), str(major)]:
        failures.append(f"the throwaway stanza holds the database histories {histories}, not {WH_OLD} then {major}")
    seconds["pgbackrest"] += time.monotonic() - u
    step(f"stanza-upgrade, a full backup of the {major} copy and info: histories {', '.join(histories)}", t)
    for line in downtime_report(seconds):
        print(line)
    print("columns with an explicit collation other than C or POSIX: " + (", ".join(collations) or "none"))
    return failures


# ---- the rehearsal of the Flyway handover on the warehouse drill copy (--rehearse-handover; decision 0064, #552) ------------------------------------

HANDOVER = HERE.parent / "flyway" / "handover_warehouse.sql"
HANDOVER_PUB = HERE.parent / "flyway" / "handover_pub.sql"
FLYWAY_VERSION = "13.13.0"                       # orchestration/host/install_user_env.sh's FLYWAY_VERSION (a test holds them equal)
# The digest of the official image flyway/flyway:<FLYWAY_VERSION> on Docker Hub: its OCI image index (amd64 and arm64), as
# `docker buildx imagetools inspect flyway/flyway:13.13.0` prints it (read 2026-12-11). A version bump changes both lines together; an
# empty or malformed digest makes --rehearse-handover refuse before anything is restored, and a unit test refuses it first.
FLYWAY_DIGEST = "53b3979ee3928ffab3019aadac89704dc939d54489e02dc3a600d86a4afb110c"
FLYWAY_IMAGE = f"flyway/flyway:{FLYWAY_VERSION}@sha256:{FLYWAY_DIGEST}"
FLYWAY_PASSWORD_ENV = "FLYWAY_PASSWORD"          # Flyway reads its password from this environment name; only the name is on the command line
FLYWAY_SQL, FLYWAY_CONF_DIR = "/flyway/sql", "/flyway/conf"
WH_PORT = 5432                                   # the copy's server port, the warehouse's and the publication database's alike
# Whether the copy already holds Flyway's history: a copy of a record handed over before its backup was taken (the warehouse's, 2026-12-10).
HAS_HISTORY_SQL = "SELECT 'history|' || (to_regclass('metadata.flyway_schema_history') IS NOT NULL)::text;"
HISTORY_SQL = "SELECT type || '|' || coalesce(version, '') FROM metadata.flyway_schema_history WHERE success ORDER BY installed_rank;"
LEDGER_SQL = "SELECT 'version|' || version FROM metadata.schema_migrations ORDER BY 1;"
LEDGER_KIND_SQL = "SELECT 'kind|' || relkind::text FROM pg_class WHERE oid = 'metadata.schema_migrations'::regclass;"
# The statements below name db/flyway/migrate.py's MIGRATOR_ROLE as written, pgdt_migrator, so that none is built by string formatting (ruff's
# S608); a test holds the name equal to MIGRATOR_ROLE.
# What pgdt_migrator owns per schema after the handover (it owned nothing before: the handover creates it): relations, functions and schemas.
OWNED_SQL = """
SELECT n.nspname || '|' || count(*) FROM (
  SELECT relnamespace AS ns FROM pg_class WHERE relowner = 'pgdt_migrator'::regrole
  UNION ALL SELECT pronamespace FROM pg_proc WHERE proowner = 'pgdt_migrator'::regrole
  UNION ALL SELECT oid FROM pg_namespace WHERE nspowner = 'pgdt_migrator'::regrole) o
  JOIN pg_namespace n ON n.oid = o.ns GROUP BY n.nspname ORDER BY 1;
"""
# The throwaway password, set without its value in the statement text: psql reads it from the environment name FLYWAY_PASSWORD_ENV (\getenv, psql 15 and
# later; the copy runs 16), and the session turns statement logging off first, so the copy's server log never records it.
PASSWORD_SQL = r"""
SET log_statement = 'none';
SET log_min_duration_statement = -1;
\getenv migrator_password FLYWAY_PASSWORD
ALTER ROLE pgdt_migrator PASSWORD :'migrator_password';
"""


def flyway_pinned():
    return re.fullmatch(r"[0-9a-f]{64}", FLYWAY_DIGEST) is not None


def rehearsal(target):
    """What a target's handover rehearsal runs on (db/flyway/migrate.py's TARGETS): the drill copy, the handover file, the superuser and database of
    the copy's sessions, how the ledger writes a version, and whether pg_hba.conf takes production's admit step. The warehouse's copy carries the
    record's pg_hba.conf, which rejects pgdt_migrator over TCP; the publication database's copy is a fresh server of the archive's image, whose
    own pg_hba.conf admits a TCP login, so it takes none."""
    if target == "warehouse":
        return {"container": WH_DRILL, "handover": HANDOVER, "user": dd.SUPERUSER, "db": dd.DEFAULT_DB, "version": "{:03d}", "admit_tcp": True}
    if target == "pub":
        return {"container": DRILL, "handover": HANDOVER_PUB, "user": apply_pub.ADMIN, "db": DATABASE, "version": "pub_{:03d}", "admit_tcp": False}
    raise ValueError(f"no handover rehearsal for {target!r}")


def copy_sql(target, sql):
    """The rows of `sql` in the target's drill copy, as its superuser: wh_sql in the warehouse's copy (read-only), psql_in in the publication
    database's (which only reads here)."""
    r = rehearsal(target)
    return wh_sql(r["container"], sql) if target == "warehouse" else psql_in(r["container"], sql, user=r["user"], database=r["db"])


# Flyway's report of a failed migration: `ERROR: Migration <file> failed`, then `SQL State  : ...`, `Error Code : ...`, `Message    : ERROR: ...`,
# `Location   : ...`, `Line       : ...`, the statement, and `Caused by: ...`. The statement can be a whole DO block, which pushes the rest out of a tail.
FLYWAY_ERROR_LINE = re.compile(r"^\s*(?:Message|SQL State|Caused by|Location|Line)\s*:")


def error_first(err, tail=600):
    """The error lines first, then the tail: a long statement echoed after the error must never push the error itself out of the message
    (2026-12-11, #552: the rehearsal printed the last 600 characters and the ERROR line was cut off). psql's lines (ERROR:, HINT:) and
    Flyway's (FLYWAY_ERROR_LINE) both count."""
    errors = [line for line in err.splitlines() if "ERROR:" in line or line.startswith("HINT:") or FLYWAY_ERROR_LINE.match(line)][:8]
    return ("\n".join(errors) + "\n...\n" + err[-tail:]) if errors else err[-tail:]


def wh_write(sql, what, secret=None, env=None, target="warehouse"):
    """Run `sql` in the target's drill copy, and only there, as its superuser in one transaction (psql_run with -1 and ON_ERROR_STOP; `write` in the
    warehouse's copy, the one warehouse session of this drill that may write). `env` reaches psql by name only. A failure stops the drill naming
    `what`; `secret` is blanked from what is printed."""
    r = rehearsal(target)
    code, out, err = psql_run(r["container"], sql.encode("utf-8"), single_transaction=True, user=r["user"], database=r["db"], timeout=WH_TIMEOUT["sql"],
                              write=target == "warehouse", env=env)
    if code != 0:
        sys.exit(f"{what} failed on {r['container']} (exit {code}): " + error_first(err.replace(secret, "***") if secret else err))
    return out


def flyway_argv(command, location, target="warehouse"):
    """`docker run` of the pinned Flyway image in the drill copy's network namespace: it reaches the copy on 127.0.0.1 and nothing else, publishes no port,
    reads the staged files and the target's toml read-only, and gets the password by environment name. Each command carries the flags the release step
    gives it (db/flyway/migrate.py's release_flags; #552: the release's validate admits pending migrations), so the rehearsal fails where the release would."""
    r, config = rehearsal(target), flyway_migrate.TARGETS[target]["config"]
    conf = f"{FLYWAY_CONF_DIR}/{config.name}"
    return ["docker", "run", "--rm", "--label", "=".join(THROWAWAY), "--network", f"container:{r['container']}",
            "-e", FLYWAY_PASSWORD_ENV, "-e", "REDGATE_DISABLE_TELEMETRY=true",
            "--volume", f"{location}:{FLYWAY_SQL}:ro", "--volume", f"{config}:{conf}:ro",
            FLYWAY_IMAGE, f"-configFiles={conf}", f"-locations=filesystem:{FLYWAY_SQL}",
            f"-url=jdbc:postgresql://127.0.0.1:{WH_PORT}/{r['db']}", f"-user={flyway_migrate.MIGRATOR_ROLE}",
            *flyway_migrate.release_flags(command), command]


def admit_tcp_roles():
    """The pg_hba.conf step on the copy, by production's own code (db/dev_database.py's admit_tcp_roles, which `archive_warehouse.py record
    admit-tcp-roles` runs on pgdt-db): the restored data folder carries the record's pg_hba.conf, which may reject pgdt_migrator,
    pgdt_engine and dbt_dev_runner over TCP. Its statements run in the copy's own read-only superuser session (wh_sql), where production's go through dt.db's
    logged superuser route."""
    try:
        return dd.admit_tcp_roles(dd.Docker("docker"), WH_DRILL, lambda line, err=False: print("   " + line, flush=True), lambda sql: wh_sql(WH_DRILL, sql))
    except Failure as e:
        print_server_log(WH_DRILL)
        sys.exit(f"the TCP roles' pg_hba.conf lines failed on {WH_DRILL}: {e}")


def history(target="warehouse"):
    """[(type, version as a number)] of Flyway's successful rows on the copy, in the order they were installed."""
    rows = [line.split("|", 1) for line in copy_sql(target, HISTORY_SQL).splitlines() if "|" in line]
    return [(k, int(v)) for k, v in rows]


def ledger(target="warehouse"):
    return {line.split("|", 1)[1] for line in copy_sql(target, LEDGER_SQL).splitlines() if line.startswith("version|")}


def rehearse_handover(step, target="warehouse"):
    """Rehearse the target's Flyway handover on its drill copy (the docstring's steps 6 to 10; #552 for the warehouse, #832 for pgdt_pub). On a copy
    that already holds Flyway's history (a record handed over before its backup was taken) there is no handover left to rehearse: the release's
    Flyway step alone is, on the files above the baseline that the history does not hold yet. Every failure stops the drill naming its step; the
    caller removes the copy. The versions Flyway applied in this run, as the ledger writes them."""
    r = rehearsal(target)
    copy, handover, version = r["container"], r["handover"], r["version"].format
    handed_over = wh_pairs(copy_sql(target, HAS_HISTORY_SQL)).get("history") == "true"
    base = flyway_migrate.baseline_of(flyway_migrate.TARGETS[target]["config"])
    files = flyway_migrate.files_above_baseline(target)
    above = [int(flyway_migrate.TARGETS[target]["pattern"].match(f.name).group(1)) for f in files]
    t = time.monotonic()
    if handed_over:
        start = history(target)
        if not start or start[0] != ("BASELINE", base) or [k for k, _ in start[1:] if k == "BASELINE"]:
            sys.exit(f"Flyway's history on {copy} does not start with the one baseline row {version(base)}: it holds {start[:3]}"
                     f"{' ...' if len(start) > 3 else ''}")
        done = [v for k, v in start if k == "SQL"]
        expected = [v for v in above if v not in done]
        print(f"rehearsal of the release's Flyway step on {copy}: history at {version(start[-1][1])}, pending "
              f"{', '.join(version(v) for v in expected) or 'nothing'}; Flyway {FLYWAY_IMAGE}", flush=True)
        before = ledger(target)
        t = step(f"Flyway's history on {copy}: the baseline {version(base)}, then {len(done)} applied" +
                 (f", up to {version(done[-1])}" if done else "") + "; the handover is not run again", t)
    else:
        start, expected = [], above
        print(f"rehearsal of the Flyway handover on {copy}: baseline {version(base)}, then {', '.join(version(v) for v in expected) or 'nothing'}; "
              f"Flyway {FLYWAY_IMAGE}", flush=True)
        before = ledger(target)
        wh_write(handover.read_text(encoding="utf-8"), f"the handover ({handover.name})", target=target)
        owned = wh_pairs(copy_sql(target, OWNED_SQL))
        t = step(f"{handover.name} as {r['user']}, one transaction: pgdt_migrator owns " + (", ".join(f"{s} {n}" for s, n in sorted(owned.items())) or "nothing"), t)
    if r["admit_tcp"]:
        admit_tcp_roles()
        t = step(f"pg_hba.conf admits {flyway_migrate.MIGRATOR_ROLE}, pgdt_engine and {dd.DBT_DEV_ROLE} over TCP (dev_database.admit_tcp_roles, "
                 f"production's `record admit-tcp-roles`)", t)
    password = secrets.token_urlsafe(32)
    wh_write(PASSWORD_SQL, "the throwaway password of pgdt_migrator", secret=password, env={FLYWAY_PASSWORD_ENV: password}, target=target)
    t = step(f"a throwaway password for {flyway_migrate.MIGRATOR_ROLE}, on the copy only", t)
    env = dict(os.environ, **{FLYWAY_PASSWORD_ENV: password})
    with tempfile.TemporaryDirectory(prefix=f"pgdt_{target}_flyway_") as tmp:
        location = pathlib.Path(tmp)
        location.chmod(0o755)                          # the image's user reads the staged files through the bind mount
        flyway_migrate.stage(target, location)

        def flyway(command, label):
            out = wh_run(flyway_argv(command, location, target), WH_TIMEOUT["sql"], f"Flyway {label}", env=env, errors_first=True)
            return out.replace(password, "***")

        for line in flyway("info", "info (before migrate)" if handed_over else "info (before the baseline)").splitlines():
            print("   | " + line)
        t = step("Flyway info", t)
        if not handed_over:
            flyway("baseline", "baseline")
            start = history(target)
            if start != [("BASELINE", base)]:
                sys.exit(f"Flyway baseline: the history holds {start}, expected the one baseline row {version(base)}")
            t = step(f"Flyway baseline at {version(base)}", t)
        # From here the release's own sequence (governance/host_tasks.py MIGRATE_STEPS), each command with the release's flags (flyway_argv).
        flyway("validate", "validate (the release's, pending admitted)")
        t = step(f"Flyway validate with the release's flags ({' '.join(flyway_migrate.release_flags('validate'))})", t)
        flyway("migrate", "migrate")
        got = history(target)
        applied = [v for k, v in got[len(start):] if k == "SQL"] if got[:len(start)] == start else None
        if applied != expected:
            sys.exit(f"Flyway migrate: applied {[version(v) for v in applied] if applied is not None else 'over a history it changed'}, "
                     f"expected {[version(v) for v in expected]}")
        t = step(f"Flyway migrate: applied {', '.join(version(v) for v in applied) or 'nothing'}", t)
        for line in flyway("info", "info (after migrate)").splitlines():
            print("   | " + line)
        t = step("Flyway info", t)
        first = history(target)
        flyway("migrate", "migrate run a second time")
        if history(target) != first:
            sys.exit("Flyway migrate run a second time applied something")
        t = step("Flyway migrate a second time: nothing applied", t)
    kind = wh_pairs(copy_sql(target, LEDGER_KIND_SQL)).get("kind")
    after = ledger(target)
    missing = sorted((before | {version(v) for v in expected}) - after)
    if kind != "v" or missing:
        sys.exit(f"metadata.schema_migrations after the rehearsal: relkind {kind!r} (a view is 'v'), missing {missing}")
    step(f"metadata.schema_migrations is a view: {len(before)} rows of before plus {len(expected)} of Flyway", t)
    return [version(v) for v in expected]


# ---- a small store's restic drill (--restic KIND; decision 0071) ------------------------------------------------------------------------------

SIGPIPE = 13  # POSIX's number; the drill runs on Linux, and Python's signal module has no SIGPIPE on Windows


def restic_restore_argv(kind):
    """`pg_restore` in the kind's drill copy, reading the dump from its standard input (restic dump streams it there)."""
    d = RESTIC_DRILLS[kind]
    return ["docker", "exec", "-i", d["drill"], "pg_restore", "-U", d["user"], "-d", d["db"], "--exit-on-error"]


def restic_tables(container, d):
    """{table: rows} of every table (WH_TABLES_SQL) in `container`, as the kind's role in a read-only session (psql_run's guard)."""
    code, out, err = psql_run(container, WH_TABLES_SQL.encode("utf-8"), user=d["user"], database=d["db"])
    if code != 0:
        sys.exit(f"psql failed in {container}: " + err[-400:])
    return {k: int(v) for k, v in wh_pairs(out).items() if "schemas" not in d or k.split(".", 1)[0] in d["schemas"]}


def restic_drill(a, step, store=None):
    kind = a.restic
    d = RESTIC_DRILLS[kind]
    docker_answers()
    store = store or restic_store.Store(restic_store.read_key(a.env_file))
    start = datetime.datetime.now(datetime.UTC)
    snaps = store.snapshots(kind)
    if not snaps:
        sys.exit(f"the restic repository {store.repository} holds no snapshot of {kind}: nothing to restore")
    newest = snaps[-1]
    rpo = max(0.0, (start - newest.time).total_seconds())
    image = wh_run(["docker", "inspect", "--format", "{{.Config.Image}}", d["live"]], WH_TIMEOUT["docker"], f"docker inspect of {d['live']}").strip()
    leftover = remove_drill(d["drill"])
    if leftover:
        sys.exit(leftover)
    t0 = time.monotonic()
    size = "?" if newest.size is None else f"{newest.size:,}"
    print(f"restic snapshot {newest.id} of {kind} in {store.repository} ({size} bytes, taken {newest.time:%Y-%m-%d %H:%M} {newest.time:%z}, "
          f"{rpo / 3600:.1f} h before the drill's start); image {image}", flush=True)
    try:
        t = time.monotonic()
        start_drill(d["drill"], image, {"POSTGRES_PASSWORD": secrets.token_hex(16), "POSTGRES_USER": d["user"], "POSTGRES_DB": d["db"]})
        if "schemas" in d:                                # pub: grants.yml's roles first, no password, as roles.sql in the archive's drill
            psql_in(d["drill"], ap.roles_sql())
        t = step(f"container {d['drill']} up from {image}, no network", t)
        source, sink, source_err, sink_err = store.dump_into(kind, restic_restore_argv(kind))
        if sink != 0:
            sys.exit("pg_restore failed: " + sink_err[-800:])
        # pg_restore stops reading once the archive's last entry is restored, so restic can die of SIGPIPE on the unread tail
        # after a clean restore; the row counts below judge the copy.
        if source != 0 and source != -SIGPIPE:
            sys.exit(f"restic dump of {kind} failed (exit {source}): {source_err}")
        restore_s = time.monotonic() - t
        t = step(f"restic dump of {newest.id} streamed into pg_restore", t)
        restored, live = restic_tables(d["drill"], d), restic_tables(d["live"], d)
        checks_s = time.monotonic() - t
        step(f"counted {len(restored)} restored tables against {len(live)} in {d['live']}, read-only on the running side", t)
        failures, notes = compare(restored, live)
        if not restored:
            failures.append("the restored copy holds no table")
        for n in notes:
            print("   note: " + n)
        for f in failures:
            print("   FAIL: " + f)
        total = time.monotonic() - t0
        print(f"RTO: restore {restore_s:.0f} s, checks {checks_s:.0f} s, total {total:.0f} s ({total / 60:.1f} min); "
              f"RPO: {rpo / 60:.1f} min (the drill's start minus the snapshot's time)")
        print(f"restic restore drill of {kind} {'FAILED' if failures else 'clean'}: {sum(restored.values()):,} rows in {len(restored)} tables")
        result = 1 if failures else 0
    finally:
        leftover = remove_drill(d["drill"])               # only our own container, by name and label, with its anonymous volume
        if leftover:
            print("FAIL: " + leftover, flush=True)
    return 1 if leftover else result


# ---- the publication database drill ---------------------------------------------------------------------------------------------------------

def docker(cmd, timeout, what):
    """A Docker command that writes only the drill container; a failure stops the drill, naming the step."""
    r = subprocess.run(cmd, capture_output=True, timeout=timeout)
    if r.returncode != 0:
        sys.exit(f"{what} failed (exit {r.returncode}): {r.stderr.decode('utf-8', 'replace').strip()[-300:]}")


def pub_drill(a, step):
    live_name = apply_pub.container()
    if live_name in DRILL_CONTAINERS:
        sys.exit(f"DT_PUB_CONTAINER names the drill container {live_name}: the drill compares its copy with the running database, which it never removes")
    if a.rehearse_handover and not flyway_pinned():
        sys.exit(f"--rehearse-handover: FLYWAY_DIGEST in {pathlib.Path(__file__).name} is not the sha256 digest of flyway/flyway:{FLYWAY_VERSION}; "
                 "the rehearsal never runs an image by its tag alone")
    seven = ap.find_seven_zip()
    try:                                                  # the folder and the key file are archive_pub's host settings (dt/paths.py)
        archive = pathlib.Path(a.archive) if a.archive else newest_archive(pathlib.Path(paths.setting(ap.DIR_SETTING)))
        env_file = a.env_file or paths.setting(ap.KEY_FILE_SETTING)
    except paths.Unset as e:
        sys.exit(str(e))
    password = ap.read_password(env_file)
    docker_answers()
    leftover = remove_drill(DRILL)
    if leftover:
        sys.exit(leftover)
    stage = pathlib.Path(a.stage or tempfile.mkdtemp(prefix="pgdt_pub_drill_"))
    t0 = time.monotonic()
    written, age = archive_age(archive)
    try:
        print(f"archive {archive.name} ({archive.stat().st_size:,} bytes, written {written:%Y-%m-%d %H:%M} UTC, {age:.1f} h ago), staging in {stage}", flush=True)
        t = time.monotonic()
        open_archive(seven, password, archive, stage)     # the key on 7-Zip's stdin
        t = step("opened the archive with the key", t)
        manifest = json.loads((stage / "manifest.json").read_text(encoding="utf-8"))
        dump = next(stage.glob("pgdt_pub_*.dump"))
        if ap.sha256_of(dump) != manifest["dump_sha256"]:
            sys.exit("the dump's sha256 does not match manifest.json: the backup is damaged")
        t = step(f"dump {dump.stat().st_size:,} bytes, the sha256 manifest.json gives", t)
        image = manifest["image"]
        start_drill(DRILL, image, {"POSTGRES_PASSWORD": secrets.token_hex(16), "POSTGRES_DB": DATABASE})
        t = step(f"container {DRILL} up from {image}, no network", t)
        psql_in(DRILL, data=(stage / "roles.sql").read_bytes())
        docker(["docker", "cp", str(dump), f"{DRILL}:/tmp/pub.dump"], 1800, "docker cp of the dump")
        r = subprocess.run(["docker", "exec", DRILL, "pg_restore", "-U", apply_pub.ADMIN, "-d", DATABASE, "--exit-on-error", "/tmp/pub.dump"], capture_output=True, timeout=7200)
        if r.returncode != 0:
            sys.exit("pg_restore failed: " + r.stderr.decode("utf-8", "replace")[-800:])
        t = step("roles created and dump restored", t)
        done = apply_pub.applied(DRILL)                                # pub_001 to pub_011 with their sha256; above the baseline, Flyway's versions with ""
        repo = {apply_pub.version_of(f): functools.partial(apply_pub.recorded_form, path=f) for f in apply_pub.files()}
        mfailures, mnotes = compare_migrations(done, manifest.get("migrations"), repo)
        t = step(f"read {len(done)} recorded migrations, {sum(not h for h in done.values())} of them Flyway's, from the restored database", t)
        live = {tb: count(live_name, tb) for tb in tables(live_name)}
        restored = {tb: count(DRILL, tb) for tb in tables(DRILL)}
        t = step(f"counted {len(restored)} restored tables against {len(live)} in {live_name}", t)
        failures, notes = compare(restored, live)
        failures += mfailures
        notes += mnotes
        for n in notes:
            print("   note: " + n)
        for f in failures:
            print("   FAIL: " + f)
        total = time.monotonic() - t0
        what = "restore drill"
        if a.rehearse_handover:
            what += " and handover rehearsal"
            if failures:
                print("   handover rehearsal: not run, the restore did not come back whole")
            else:
                print(f"handover rehearsal: {', '.join(rehearse_handover(step, 'pub')) or 'nothing'} applied by Flyway on {DRILL}")
            total = time.monotonic() - t0
        print(f"{what} {'FAILED' if failures else 'clean'}: {sum(restored.values()):,} rows in {len(restored)} tables; the whole run took {total:.0f} s "
              f"({total / 60:.1f} min); the archive was {age:.1f} h old")
        result = 1 if failures else 0
    finally:
        leftover = remove_drill(DRILL)                    # only our own container, by name and label, with its anonymous volume
        shutil.rmtree(stage, ignore_errors=True)
        if leftover:
            print("FAIL: " + leftover, flush=True)
    return 1 if leftover else result


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split(chr(10))[0])
    p.add_argument("--keycloak", metavar="STACK", choices=akc.stacks(), help="drill the newest Keycloak archive of this stack (prd on ESI) instead of the publication database")
    p.add_argument("--pgbackrest", metavar="STANZA", help="drill the warehouse of record's pgBackRest repository: restore to the end of the archive into a throwaway "
                                                          "(pgdt_wh_drill) and check it against the running container named by --container")
    p.add_argument("--restic", metavar="KIND", choices=sorted(RESTIC_DRILLS), help="drill the newest restic snapshot of a small store (airflow, keycloak, pub) into its "
                                                                                   "throwaway and check it against the running container")
    p.add_argument("--container", default=None, help="--pgbackrest: the running warehouse's container (pgdt-db on ESI)")
    p.add_argument("--archive", default=None)
    p.add_argument("--stage", default=None)
    p.add_argument("--env-file", default=None)
    p.add_argument("--rehearse-handover", action="store_true", help="--pgbackrest, or the publication database's drill: after the restore, rehearse "
                                                                     "the Flyway handover (handover_warehouse.sql or handover_pub.sql, baseline, the "
                                                                     "release's validate, migrate and info) on a drill copy that predates it; on a "
                                                                     "copy already handed over, the release's Flyway step alone (the pending files)")
    p.add_argument("--upgrade-to", type=int, choices=(18,), default=None, help="--pgbackrest: after the restore, rehearse pg_upgrade --link of the copy to this major")
    p.add_argument("--upgrade-image", default=None, help="--upgrade-to: the image with both majors' binaries (db/Dockerfile's upgrade target)")
    p.add_argument("--new-image", default=None, help="--upgrade-to: the new major's server image with pgBackRest (db/pgbackrest/Dockerfile on the new major's "
                                                     "db/Dockerfile), tagged <server image>-pgbackrest<v> when --build builds it")
    p.add_argument("--build", action="store_true", help="--upgrade-to: first build the new major's server image, --upgrade-image and --new-image, --no-cache "
                                                        "(db/build_image.py)")
    a = p.parse_args(argv)
    if a.upgrade_to and not (a.pgbackrest and a.upgrade_image and a.new_image) or (a.upgrade_image or a.new_image or a.build) and not a.upgrade_to:
        p.error("--upgrade-to rehearses the major upgrade on a pgBackRest restore: it needs --pgbackrest, --upgrade-image and --new-image, which go with it "
                "only, as --build does")
    if a.upgrade_to and a.rehearse_handover:
        p.error("--upgrade-to and --rehearse-handover are rehearsed in separate runs")
    if a.rehearse_handover and (a.keycloak or a.restic):
        p.error("--rehearse-handover rehearses a Flyway handover: on the warehouse's pgBackRest restore (--pgbackrest) or the publication database's drill")
    if a.pgbackrest and not a.container:
        p.error("--pgbackrest needs --container, the running warehouse the copy is checked against")
    if a.container and not a.pgbackrest:
        p.error("--container is for --pgbackrest")
    if a.pgbackrest and (a.keycloak or a.archive or a.stage):
        p.error("--pgbackrest restores from the repository: it does not go with --keycloak, --archive or --stage")
    if a.restic and (a.pgbackrest or a.keycloak or a.container or a.rehearse_handover or a.archive or a.stage):
        p.error("--restic restores from the restic repository: it goes with --env-file only")
    marks = []

    def step(label, since):
        marks.append((label, time.monotonic() - since))
        print(f"{len(marks)}. {label}: {marks[-1][1]:.0f} s", flush=True)
        return time.monotonic()

    try:
        return (restic_drill if a.restic else warehouse_drill if a.pgbackrest else keycloak_drill if a.keycloak else pub_drill)(a, step)
    except Failure as e:                                  # archive_keycloak's and archive_warehouse's steps
        print(f"FAIL: {e}", flush=True)
        return 1
    except SystemExit as e:                               # a step that stopped the drill, with its reason; argparse's own exits pass through
        if not isinstance(e.code, str):
            raise
        print(f"FAIL: {e.code}", flush=True)
        return 1


if __name__ == "__main__":
    sys.exit(main())
