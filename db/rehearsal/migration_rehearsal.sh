#!/bin/bash
# One command before a migration touches the live database: snapshot what it touches, rehearse it on a throwaway copy,
# report. It never writes to the live database (lib.sh rule 5: the live database is only read, with pg_dump).
#
#   db/rehearsal/migration_rehearsal.sh VERSION [--include-big] [--keep] [--name pgdt_mig_VERSION]
#   --creates-only   the migration only creates new objects (nothing it names exists yet); without it, a rehearsal that finds none of the
#                    relations the file names FAILS, because it would have looked at nothing.
#   Environment: PGDT_STATE_DIR (required: snapshot and report go there), REH_IMAGE (default the plain PostGIS image; a dump of the grid
#   needs the repository's own image with h3, e.g. pgdt-rehearsal-h3:w1), REH_MIGRATION_ROOT (the checkout holding the migration file
#   when it is on a branch not yet merged), REH_PYTHON (default python).
#
# VERSION is the migration's version (db/migrate_VERSION_*.sql): three digits for the files numbered before the switch, a twelve-digit UTC timestamp (YYYYMMDDHHMM) for every new one. What it does, in order:
#   1. Throwaway (labelled, no network) with the live roles and the live schema (pg_dump --section=pre-data).
#   2. Which relations the migration touches: the schema.name tokens in the file (migration_touches.py), plus the base tables
#      of any view among them and the partitions of any partitioned table, read from the throwaway's catalog. Big tables (flow_measured, estimated_demand) need --include-big: a copy of them is slow and large.
#   3. The pre-write snapshot: pg_dump -Fc of exactly those tables from the live database into
#      $PGDT_STATE_DIR/rehearsals/VERSION-<time>/snapshot.dump, with its sha256 and the row count and fingerprint of each table.
#      This file is the undo for an additive change; the same file loads the throwaway, so what is rehearsed is what is saved.
#   4. The migration on the throwaway with ON_ERROR_STOP, then a second time (migrations are idempotent by convention: the
#      second run must change nothing).
#   5. report.md and report.json next to the snapshot: relations created, tables whose contents changed, tables the migration
#      names that the copy did not have, timings, the verdict. Exit 0 only when the verdict is PASS.
# A version at or below Flyway's baseline (db/flyway/warehouse.toml) is refused: Flyway never applies it. It prints the live route last:
# Flyway applies the migration in the release step (db/flyway/migrate.py), which this script does not run; the release's own sequence is
# rehearsed on a restored copy of the warehouse with db/pub/restore_drill.py --rehearse-handover.
set -u
HERE=$(cd "$(dirname "$0")" && pwd); ROOT=$(cd "$HERE/../.." && pwd)
. "$HERE/lib.sh"
PY=${REH_PYTHON:-python}

V="${1:-}"; shift || true
BIG=0; KEEP=0; CREATES_ONLY=0; N=""
while [ $# -gt 0 ]; do
  case "$1" in
    --include-big) BIG=1 ;;
    --keep) KEEP=1 ;;
    --creates-only) CREATES_ONLY=1 ;;
    --name) shift; N="${1:-}" ;;
    *) reh_die "unknown argument '$1'" ;;
  esac; shift
done
[[ "$V" =~ ^([0-9]{3}|[0-9]{12})$ ]] || reh_die "usage: migration_rehearsal.sh VERSION (three digits or a twelve-digit UTC timestamp) [--include-big] [--keep] [--name NAME]"
N=${N:-pgdt_mig_$V}
reh_name_ok "$N"
[ -n "${PGDT_STATE_DIR:-}" ] || reh_die "PGDT_STATE_DIR is not set: the snapshot and the report go there, not into the repository"

shopt -s nullglob
MROOT=${REH_MIGRATION_ROOT:-$ROOT}        # the checkout that holds the migration file (a branch not yet merged lives in its own worktree)
files=("$MROOT"/db/migrate_${V}_*.sql)
[ ${#files[@]} -eq 1 ] || reh_die "expected exactly one db/migrate_${V}_*.sql, found ${#files[@]}"
MIG=${files[0]}
# Flyway applies only the files above the warehouse's baseline (db/flyway/migrate.py): one at or below it is never applied again, so there is
# nothing to rehearse (013 and 014, the incident of 2026-07-28 and its reversal, are among them: contract C26).
BASELINE=$(sed -nE 's/^baselineVersion[[:space:]]*=[[:space:]]*"([0-9]+)".*/\1/p' "$ROOT/db/flyway/warehouse.toml")
[[ "$BASELINE" =~ ^[0-9]+$ ]] || reh_die "cannot read baselineVersion from db/flyway/warehouse.toml"
if [ $((10#$V)) -le $((10#$BASELINE)) ]; then reh_die "migration $V is at or below Flyway's baseline $BASELINE: Flyway never applies it"; fi

IMAGE=${REH_IMAGE:-$REH_POSTGIS}
STAMP=$(date +%Y%m%dT%H%M%S)
OUT="$PGDT_STATE_DIR/rehearsals/$V-$STAMP"
mkdir -p "$OUT" || reh_die "cannot create $OUT"
t0=$(date +%s); verdict=PASS; problems=()
say() { echo "[migration_rehearsal $V] $*" >&2; }
note_problem() { verdict=FAIL; problems+=("$1"); say "PROBLEM: $1"; }

# --- 1. the throwaway with the live schema ---------------------------------------------------------------------------------
say "starting $N from $IMAGE"
reh_start "$N" "$IMAGE"
# whatever happens next (a refusal, an error, a failed migration), the throwaway and its labelled volume are removed unless --keep
trap '[ "$KEEP" = 1 ] || reh_rm "$N"' EXIT
reh_wait "$N"
reh_from_live pg_dumpall --roles-only | reh_psql "$N" -q -v ON_ERROR_STOP=0 >/dev/null 2>"$OUT/roles.err"
reh_dump_ok "the roles dump" "${PIPESTATUS[0]}"
reh_from_live pg_dump -d lab_database --section=pre-data | reh_psql "$N" -q -v ON_ERROR_STOP=0 >/dev/null 2>"$OUT/schema.err"
reh_dump_ok "the pre-data dump" "${PIPESTATUS[0]}"
reh_h3_guard "$OUT/schema.err"
say "schema loaded ($(grep -c ERROR "$OUT/schema.err") errors, $(( $(date +%s)-t0 ))s)"

# --- 2. what the migration touches -----------------------------------------------------------------------------------------
"$PY" "$(reh_hostpath "$HERE/migration_touches.py")" qualified "$(reh_hostpath "$MIG")" | tr -d '\015' > "$OUT/named.txt" || reh_die "could not read $MIG"
"$PY" "$(reh_hostpath "$HERE/migration_touches.py")" unqualified "$(reh_hostpath "$MIG")" | tr -d '\015' > "$OUT/unqualified.txt" || reh_die "could not read $MIG"
NAMED=$(paste -sd, "$OUT/named.txt")
cat > "$OUT/closure.sql" <<'SQL'
WITH RECURSIVE r(oid) AS (
  SELECT c.oid FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
   WHERE n.nspname || '.' || c.relname = ANY (string_to_array(:'names', ','))
  UNION
  SELECT q.oid FROM r CROSS JOIN LATERAL (
    SELECT d.refobjid AS oid FROM pg_rewrite w JOIN pg_depend d ON d.objid = w.oid AND d.classid = 'pg_rewrite'::regclass
        AND d.refclassid = 'pg_class'::regclass WHERE w.ev_class = r.oid AND d.refobjid <> r.oid
    UNION ALL
    SELECT i.inhrelid FROM pg_inherits i WHERE i.inhparent = r.oid) q)
SELECT n.nspname || '.' || c.relname, c.relkind::text FROM r JOIN pg_class c ON c.oid = r.oid JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND c.relkind IN ('r', 'p', 'm', 'v', 'f')
 ORDER BY 1;
SQL
reh_psql "$N" -q -tA -F'|' -v ON_ERROR_STOP=1 -v "names=$NAMED" < "$OUT/closure.sql" > "$OUT/closure.txt" 2>"$OUT/closure.err" || reh_die "closure query failed: $(head -c 300 "$OUT/closure.err")"
mapfile -t LINES < "$OUT/closure.txt"
TABLES=(); VIEWS=()
for l in "${LINES[@]}"; do
  [ -n "$l" ] || continue
  case "${l#*|}" in r|p) TABLES+=("${l%|*}") ;; *) VIEWS+=("${l%|*}") ;; esac
done
BIGRE=${REH_BIG:-'^(public_data\.flow_measured|lab_data\.estimated_demand)'}
DUMP_TABLES=()
for t in "${TABLES[@]}"; do
  if [[ "$t" =~ $BIGRE ]] && [ "$BIG" = 0 ]; then
    note_problem "$t is a big table the migration reads; run again with --include-big (a copy is slow and large)"
  else DUMP_TABLES+=("$t"); fi
done
say "touches ${#TABLES[@]} tables (${#DUMP_TABLES[@]} to copy), ${#VIEWS[@]} views; named but absent from the live schema (created by the migration, or a typo): $(comm -23 <(sort "$OUT/named.txt") <(cut -d'|' -f1 "$OUT/closure.txt" | sort) | paste -sd' ' -)"
# A rehearsal that looked at nothing proves nothing. Whatever the migration names (even nothing qualified at all, or only unqualified
# tables that this reading cannot resolve), the copy must have found at least one relation, unless the migration says it only creates
# new objects with --creates-only. An empty touch set FAILS: it is not "nothing to copy", it is "nothing was looked at".
if [ $(( ${#TABLES[@]} + ${#VIEWS[@]} )) -eq 0 ] && [ "$CREATES_ONLY" = 0 ]; then
  note_problem "the rehearsal found 0 relations to copy: the migration names $(wc -l < "$OUT/named.txt") qualified relation(s), none of which exists in the copy of the live schema, and $(wc -l < "$OUT/unqualified.txt") unqualified name(s) that cannot be resolved; it would look at nothing (a migration that only creates new objects: --creates-only)"
fi
[ -s "$OUT/unqualified.txt" ] && say "WARNING unqualified names the reading cannot resolve (search_path): $(paste -sd' ' "$OUT/unqualified.txt")"
if [ "$verdict" = FAIL ]; then
  say "stopping before the dump"; [ "$KEEP" = 1 ] || reh_rm "$N"
  printf 'verdict FAIL\n%s\n' "${problems[@]}" > "$OUT/report.md"; exit 1
fi

# --- 3. the pre-write snapshot (live read only), loaded into the throwaway --------------------------------------------------
targs=(); for t in "${DUMP_TABLES[@]}"; do targs+=(-t "$t"); done
if [ ${#targs[@]} -gt 0 ]; then
  reh_from_live pg_dump -d lab_database -Fc --extra-float-digits=3 "${targs[@]}" > "$OUT/snapshot.dump"
  reh_dump_ok "the snapshot dump" "$?"
  (cd "$OUT" && sha256sum snapshot.dump > snapshot.dump.sha256)
  say "snapshot $(du -h "$OUT/snapshot.dump" | cut -f1), $(cut -c1-16 "$OUT/snapshot.dump.sha256"), $(( $(date +%s)-t0 ))s"
  reh_cp "$OUT/snapshot.dump" "$N:/tmp/snapshot.dump"
  reh_restore "$N" /tmp/snapshot.dump 2>"$OUT/restore.err" \
    || note_problem "pg_restore of the snapshot into the throwaway failed: $(head -c 300 "$OUT/restore.err")"
fi
reh_from_live pg_dump -d lab_database --section=post-data | reh_psql "$N" -q -v ON_ERROR_STOP=0 >/dev/null 2>"$OUT/post.err"
reh_dump_ok "the post-data dump" "${PIPESTATUS[0]}"

fp() {   # per copied table: row count, an order-independent fingerprint of the rows, and a fingerprint of its definition and comments
  local t out
  for t in "${DUMP_TABLES[@]}"; do
    out=$(reh_psql "$N" -tA -F'|' -v ON_ERROR_STOP=1 -c "SELECT count(*), coalesce(sum(hashtextextended(x::text, 0)::numeric), 0),
        (SELECT md5(coalesce(string_agg(a.attname || ':' || format_type(a.atttypid, a.atttypmod) || ':' || coalesce(col_description(a.attrelid, a.attnum), ''), ';' ORDER BY a.attnum), '')
                    || coalesce(obj_description('$t'::regclass, 'pg_class'), ''))
           FROM pg_attribute a WHERE a.attrelid = '$t'::regclass AND a.attnum > 0 AND NOT a.attisdropped)
      FROM $t x" 2>&1) || { note_problem "could not fingerprint $t: $(echo "$out" | head -c 200)"; out="ERROR"; }
    printf '%s|%s\n' "$t" "$out"
  done
}
rels() { reh_psql "$N" -tA -v ON_ERROR_STOP=1 -c "SELECT n.nspname || '.' || c.relname || ' ' || c.relkind::text FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
  WHERE n.nspname NOT IN ('pg_catalog','information_schema','pg_toast') AND c.relkind IN ('r','p','m','v','f','S') ORDER BY 1" \
  || note_problem "could not list the relations of the throwaway"; }
fp > "$OUT/fp_live_copy.txt"; rels > "$OUT/rels_before.txt"
say "copy loaded: $(wc -l < "$OUT/fp_live_copy.txt") tables fingerprinted, $(( $(date +%s)-t0 ))s"

# --- 4. the migration, twice ------------------------------------------------------------------------------------------------
reh_cp "$MIG" "$N:/tmp/migration.sql"
s=$(date +%s)
reh_psql "$N" -v ON_ERROR_STOP=1 -f /tmp/migration.sql > "$OUT/run1.out" 2>&1; rc1=$?
d1=$(( $(date +%s)-s ))
[ $rc1 = 0 ] || note_problem "the migration failed on the throwaway (exit $rc1): $(grep -m1 -E 'ERROR' "$OUT/run1.out" | head -c 300)"
fp > "$OUT/fp_after1.txt"; rels > "$OUT/rels_after1.txt"
s=$(date +%s)
reh_psql "$N" -v ON_ERROR_STOP=1 -f /tmp/migration.sql > "$OUT/run2.out" 2>&1; rc2=$?
d2=$(( $(date +%s)-s ))
[ $rc2 = 0 ] || note_problem "the second run failed (exit $rc2): the migration is not idempotent: $(grep -m1 -E 'ERROR' "$OUT/run2.out" | head -c 300)"
fp > "$OUT/fp_after2.txt"; rels > "$OUT/rels_after2.txt"
cmp -s "$OUT/fp_after1.txt" "$OUT/fp_after2.txt" || note_problem "the second run changed table contents: $(diff "$OUT/fp_after1.txt" "$OUT/fp_after2.txt" | head -c 300)"
cmp -s "$OUT/rels_after1.txt" "$OUT/rels_after2.txt" || note_problem "the second run changed the set of relations"

# --- 5. the report ----------------------------------------------------------------------------------------------------------
created=$(comm -13 "$OUT/rels_before.txt" "$OUT/rels_after1.txt" | paste -sd';' -)
dropped=$(comm -23 "$OUT/rels_before.txt" "$OUT/rels_after1.txt" | paste -sd';' -)
# fingerprint = table | rows | row hash | definition-and-comments hash
rows_changed=$(diff <(cut -d'|' -f1-3 "$OUT/fp_live_copy.txt") <(cut -d'|' -f1-3 "$OUT/fp_after1.txt") | grep '^>' | cut -c3- | cut -d'|' -f1 | paste -sd';' -)
def_changed=$(diff <(cut -d'|' -f1,4 "$OUT/fp_live_copy.txt") <(cut -d'|' -f1,4 "$OUT/fp_after1.txt") | grep '^>' | cut -c3- | cut -d'|' -f1 | paste -sd';' -)
[ -n "$dropped" ] && note_problem "relations that existed before are gone after the migration: $dropped"
{
  echo "# Migration $V rehearsal: $verdict"
  echo
  echo "- file: $(basename "$MIG") (sha256 $(sha256sum "$MIG" | cut -c1-16)); throwaway $N on $IMAGE; time $(( $(date +%s)-t0 ))s"
  echo "- snapshot: $OUT/snapshot.dump ($( [ -f "$OUT/snapshot.dump" ] && cut -c1-16 "$OUT/snapshot.dump.sha256" || echo none)); tables ${#DUMP_TABLES[@]}, views ${#VIEWS[@]}"
  echo "- run 1: exit $rc1, ${d1}s; run 2 (must change nothing): exit $rc2, ${d2}s"
  echo "- relations created: ${created:-none}"
  echo "- relations dropped: ${dropped:-none}"
  echo "- tables whose ROWS changed: ${rows_changed:-none}"
  echo "- tables whose definition or comments changed: ${def_changed:-none}"
  echo "- unqualified names the reading could not resolve: $(paste -sd' ' "$OUT/unqualified.txt")"
  echo "- problems: ${problems[*]:-none}"
  echo
  echo "Table fingerprints (live copy, after run 1): see fp_live_copy.txt, fp_after1.txt."
  echo "Undo of an additive change: drop what was created; the snapshot holds the touched tables as they were (pg_restore)."
} > "$OUT/report.md"
printf '{"migration":"%s","verdict":"%s","snapshot_sha256":"%s","created":"%s","rows_changed":"%s","definition_changed":"%s","run1_exit":%s,"run2_exit":%s}\n' \
  "$V" "$verdict" "$( [ -f "$OUT/snapshot.dump.sha256" ] && cut -c1-64 "$OUT/snapshot.dump.sha256")" "$created" "$rows_changed" "$def_changed" "$rc1" "$rc2" > "$OUT/report.json"
[ "$KEEP" = 1 ] || reh_rm "$N"
say "$verdict. Report: $OUT/report.md"
if [ "$verdict" = PASS ]; then
  say "live: Flyway applies it in the release step (db/flyway/migrate.py --target warehouse --release validate, then migrate); rehearse that on a restored copy first: db/pub/restore_drill.py --pgbackrest STANZA --container NAME --rehearse-handover"
  exit 0
fi
exit 1
