#!/bin/sh
# pub-restore.sh: restore a release snapshot (db/pub/make_snapshot.py) into the publication database of the compose stack, prove it, and put the basemap tiles in place. Zetrach-Solution/power-grid-dt-history#1649
#
# It runs as a one-shot service in the pub database image (psql, sha256sum and gunzip are there), with the snapshot folder mounted read-only at /snapshot:
#   entrypoint: ["/bin/sh", "/snapshot/pub-restore.sh"]
# Every setting comes from the environment, and a missing one stops it naming the variable. No secret is on a command line or in a file: the role passwords reach the server
# through psql variables read from the environment, with statement logging off for the session.
#
#   PUB_DB_PASSWORD            the database superuser inside the stack (also the PGPASSWORD of this script)
#   PUB_API_RO_PASSWORD        pub_api_ro, the member view of the API
#   PUB_API_INTERNAL_PASSWORD  pub_api_internal, the internal view
#   PUB_LOG_W_PASSWORD         pub_log_w, the insert-only access log
#   PGHOST (pub-db), PGPORT (5432), PGUSER (postgres), PGDATABASE (pgdt_pub), SNAPSHOT_DIR (/snapshot), BASEMAP_DIR (/basemap)   optional
#
# Order: (1) the checksums of every file; (2) the server is up; (3) an empty database gets the roles, the schema and the rows, or a database that already holds this snapshot is only
# verified; one that holds anything else stops it; (4) the proof: per table the row count and the md5 of the rows' md5s, the privileges and the seal, all equal to the source's
# own answers (expected.tsv), and no row of any other run; (5) the passwords; (6) the basemap tiles are copied to BASEMAP_DIR and checked against their sha256.
# It exits non-zero on the first difference. A restore starts only in a database where none of the five schemas exists, and one that fails before it is proved removes the five schemas it
# created (they did not exist before), so the database is empty again. A database that holds any of them without being a restore of this snapshot is left as it is.
set -eu

SNAP="${SNAPSHOT_DIR:-/snapshot}"
BASEMAP_DIR="${BASEMAP_DIR:-/basemap}"
export PGHOST="${PGHOST:-pub-db}" PGPORT="${PGPORT:-5432}" PGUSER="${PGUSER:-postgres}" PGDATABASE="${PGDATABASE:-pgdt_pub}"
# the same text rendering as the session that made the snapshot (db/pub/make_snapshot.py, SESSION_OPTIONS), so the fingerprints do not depend on the server's time zone
export PGOPTIONS="-c timezone=UTC -c DateStyle=ISO,MDY -c IntervalStyle=postgres -c extra_float_digits=1 -c bytea_output=hex"
PGPASSWORD="${PUB_DB_PASSWORD:?[pub-restore] PUB_DB_PASSWORD is not set}"
export PGPASSWORD
: "${PUB_API_RO_PASSWORD:?[pub-restore] PUB_API_RO_PASSWORD is not set}"
: "${PUB_API_INTERNAL_PASSWORD:?[pub-restore] PUB_API_INTERNAL_PASSWORD is not set}"
: "${PUB_LOG_W_PASSWORD:?[pub-restore] PUB_LOG_W_PASSWORD is not set}"
export PUB_API_RO_PASSWORD PUB_API_INTERNAL_PASSWORD PUB_LOG_W_PASSWORD

log() { echo "[pub-restore] $*"; }
fail() { echo "[pub-restore] FAIL: $*" >&2; exit 1; }
psql_q() { psql -X -At -v ON_ERROR_STOP=1 "$@"; }

STARTED=""
cleanup() {
  code=$?
  if [ "$code" -ne 0 ] && [ -n "$STARTED" ]; then
    log "removing the schemas this restore created, so the database is empty again"
    psql_q -c "DROP SCHEMA IF EXISTS pub, pub_internal, metadata, tenancy, scenario CASCADE" >/dev/null 2>&1 || true
  fi
  exit "$code"
}
trap cleanup EXIT

[ -f "$SNAP/manifest.json" ] || fail "$SNAP/manifest.json is not there: mount the snapshot folder at $SNAP"
RUN="$(sed -n 's/^  "run_id": "\([^"]*\)",$/\1/p' "$SNAP/manifest.json")"
[ -n "$RUN" ] || fail "the manifest names no run"

log "1. checksums of every file in the snapshot"
# a read of a large file through a host mount can fail once under memory pressure ("Cannot allocate memory"); it is tried three times before it counts as a failure
i=0
until (cd "$SNAP" && sha256sum -c SHA256SUMS --quiet); do
  i=$((i + 1))
  [ "$i" -lt 3 ] || fail "a file of the snapshot does not hold the sha256 recorded in SHA256SUMS (or could not be read)"
  log "   checksum check $i did not succeed, trying again"
  sleep 5
done

log "2. waiting for the database"
i=0
until pg_isready -q; do
  i=$((i + 1))
  [ "$i" -le 60 ] || fail "the database at $PGHOST:$PGPORT did not come up in 120 seconds"
  sleep 2
done

verify() {
  # the source's own answers, line for line, and no row of any other run
  psql_q -f "$SNAP/checks.sql" | sort > /tmp/got.tsv || return 1
  sort "$SNAP/expected.tsv" > /tmp/want.tsv
  if ! diff /tmp/want.tsv /tmp/got.tsv > /tmp/diff.txt; then
    cat /tmp/diff.txt >&2
    return 1
  fi
  psql_q -f "$SNAP/extra.sql" > /tmp/extra.tsv || return 1
  want_lines="$(grep -c '^SELECT' "$SNAP/extra.sql" || true)"
  got_lines="$(wc -l < /tmp/extra.tsv | tr -d ' ')"
  [ "$want_lines" = "$got_lines" ] || { echo "[pub-restore] extra.sql asked $want_lines questions and got $got_lines answers" >&2; return 1; }
  if grep -v "$(printf '\t')0\$" /tmp/extra.tsv >&2; then
    echo "[pub-restore] the lines above hold rows of another run" >&2
    return 1
  fi
}

# "empty" is decided on the five schemas, not on one table: a database that holds anything in them, but not a whole restore, is never touched
SCHEMAS_HELD="$(psql_q -c "SELECT count(*) FROM pg_namespace WHERE nspname IN ('pub', 'pub_internal', 'metadata', 'tenancy', 'scenario')")"
PRESENT="$(psql_q -c "SELECT to_regclass('pub.station') IS NOT NULL")"
if [ "$SCHEMAS_HELD" != "0" ] && [ "$PRESENT" != "t" ]; then
  fail "the database already has some of the schemas pub, pub_internal, metadata, tenancy, scenario but not a restore of this snapshot; nothing was changed. Use an empty database"
fi
if [ "$PRESENT" = "t" ]; then
  log "3. the database already holds a restore: verifying it against the snapshot (run $RUN)"
  verify || fail "the database holds data that is not this snapshot; remove its volume to restore again"
else
  log "3. restoring run $RUN into an empty database"
  STARTED=1
  # roles: each CREATE ROLE of roles.sql, skipped if the role exists (roles live in the cluster, outside a database)
  while read -r line; do
    case "$line" in
      "CREATE ROLE "*)
        role="$(echo "$line" | cut -d' ' -f3)"
        psql_q -c "DO \$\$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '$role') THEN ${line%;}; END IF; END \$\$" >/dev/null ;;
    esac
  done < "$SNAP/roles.sql"
  psql_q -1 -f "$SNAP/schema.sql" >/dev/null
  for f in "$SNAP"/data/*.copy.gz; do
    table="$(basename "$f" .copy.gz)"
    gunzip -c "$f" | psql_q -c "COPY $table FROM STDIN" >/dev/null
    log "   $table"
  done
  log "4. the proof"
  verify || fail "the restored database does not give the source's answers"
fi

log "5. the passwords of the three roles the API uses"
psql_q >/dev/null <<'SQL'
SET log_statement = 'none';
SET log_min_duration_statement = -1;
SET password_encryption = 'scram-sha-256';
\getenv ro_pw PUB_API_RO_PASSWORD
\getenv internal_pw PUB_API_INTERNAL_PASSWORD
\getenv log_pw PUB_LOG_W_PASSWORD
ALTER ROLE pub_api_ro PASSWORD :'ro_pw';
ALTER ROLE pub_api_internal PASSWORD :'internal_pw';
ALTER ROLE pub_log_w PASSWORD :'log_pw';
SQL
# the database is restored, proved and has its passwords: a later failure (the basemap) does not remove it
STARTED=""

if grep -q '^  "basemap": {' "$SNAP/manifest.json"; then
  log "6. the basemap tiles"
  [ -d "$BASEMAP_DIR" ] || fail "$BASEMAP_DIR is not a folder: mount the basemap volume there"
  for f in "$SNAP"/basemap/*; do
    name="$(basename "$f")"
    want="$(grep "  basemap/$name\$" "$SNAP/SHA256SUMS" | cut -d' ' -f1)"
    [ -n "$want" ] || fail "basemap/$name has no line in SHA256SUMS"
    if [ -f "$BASEMAP_DIR/$name" ] && [ "$(sha256sum "$BASEMAP_DIR/$name" | cut -d' ' -f1)" = "$want" ]; then
      log "   $name is already in place"
    else
      cp "$f" "$BASEMAP_DIR/$name.part" && mv "$BASEMAP_DIR/$name.part" "$BASEMAP_DIR/$name"
      [ "$(sha256sum "$BASEMAP_DIR/$name" | cut -d' ' -f1)" = "$want" ] || fail "$name was copied but its sha256 is not the one recorded"
      log "   $name copied and checked"
    fi
  done
else
  log "6. no basemap in this snapshot"
fi

log "done: run $RUN restored and verified"
