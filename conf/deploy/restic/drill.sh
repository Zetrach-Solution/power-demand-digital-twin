#!/usr/bin/env bash
# The restore drill of a small store's restic backups (decision 0071; RUNBOOK, "restic for the small stores"):
#   bash conf/deploy/restic/drill.sh airflow|keycloak|pub
# Restores the newest snapshot of the kind (resticprofile's `dump latest <kind>.dump`, profiles.yaml beside this file) into a throwaway
# container started from the running database's own image (labelled pgdt.throwaway=true, no network, no published port), with the running
# database's roles first (pg_dumpall --roles-only --no-role-passwords), then counts the rows of every table on both sides, the running side
# in a read-only session. A failed pg_restore, a missing table or more rows in the copy fails; fewer rows is a note (the stores are written
# all the time). pg_restore stops reading after the archive's last entry, so restic may die of SIGPIPE on a clean restore: pg_restore's exit
# status and the row counts judge the copy, never the pipeline's. Only a container of the drill's name that carries the label is removed.
# pub's role is db/pub/apply_pub.py ADMIN's named setting, DT_PUB_ADMIN_USER with its default postgres (a test holds the two equal).
# Exit 0 with a last line `... clean: ...`; 1 with lines `FAIL: ...`.
set -euo pipefail
kind="${1:?usage: drill.sh airflow|keycloak|pub}"
schemas=""
case "$kind" in
  airflow) live=pgdt_airflow_db drill=pgdt_airflow_drill user=airflow db=airflow ;;
  keycloak) live=pgdt-prd-kcdb drill=pgdt_kc_drill user=keycloak db=keycloak ;;
  pub) live=pgdt_pub_prd drill=pgdt_pub_drill user="${DT_PUB_ADMIN_USER:-postgres}" db=pgdt_pub schemas="'pub','pub_internal','metadata','tenancy'" ;;
  *) echo "FAIL: unknown kind $kind (airflow, keycloak, pub)"; exit 1 ;;
esac
rp=("$HOME/.local/bin/resticprofile" --quiet --config "$(dirname "$0")/profiles.yaml" --name "$kind")   # by path: a unit's PATH lacks it
# every table outside the server's schemas and not an extension's own, with its row count (pub: its four schemas only)
sql="SELECT n.nspname || '.' || c.relname || '|' || (xpath('/row/n/text()', query_to_xml(format('SELECT count(*) AS n FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text
  FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
 WHERE c.relkind IN ('r', 'p') AND n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname NOT LIKE 'pg_toast%'
   AND NOT EXISTS (SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass AND d.objid = c.oid AND d.deptype = 'e')
   ${schemas:+AND n.nspname IN ($schemas)} ORDER BY 1"

remove() {
  local label
  label="$(docker inspect --format '{{ index .Config.Labels "pgdt.throwaway" }}' "$drill" 2> /dev/null)" || return 0
  if [ "$label" != true ]; then echo "FAIL: $drill does not carry the label pgdt.throwaway=true; it is left as it is"; return 1; fi
  docker rm -f -v "$drill" > /dev/null
}
remove
trap 'remove || exit 1' EXIT
t0=$SECONDS
echo "newest snapshot of $kind (its time is the recovery point):"
"${rp[@]}" snapshots --tag "$kind" --latest 1
image="$(docker inspect --format '{{.Config.Image}}' "$live")"
POSTGRES_PASSWORD="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')" \
  docker run -d --rm --name "$drill" --label pgdt.throwaway=true --network none -e POSTGRES_PASSWORD -e POSTGRES_USER="$user" -e POSTGRES_DB="$db" "$image" > /dev/null
for _ in $(seq 120); do   # the image restarts its server once while it initialises
  [ "$(docker logs "$drill" 2>&1 | grep -c 'ready to accept connections')" -ge 2 ] && break
  sleep 2
done
docker exec "$live" pg_dumpall -U "$user" -l "$db" --roles-only --no-role-passwords | docker exec -i "$drill" psql -q -U "$user" -d "$db" > /dev/null 2>&1
t1=$SECONDS
if ! { "${rp[@]}" dump latest "$kind.dump" --tag "$kind" || true; } | docker exec -i "$drill" pg_restore -U "$user" -d "$db" --exit-on-error; then
  echo "FAIL: pg_restore of the newest $kind snapshot failed"
  exit 1
fi
restore_s=$((SECONDS - t1))
count() { docker exec "$@" psql -U "$user" -d "$db" -X -At -v ON_ERROR_STOP=1 -c "$sql"; }
restored="$(count "$drill")"
running="$(count -e "PGOPTIONS=-c default_transaction_read_only=on" "$live")"
awk -F'|' -v kind="$kind" -v restore_s="$restore_s" -v total_s="$((SECONDS - t0))" '
  $1 == "" { next }
  NR == FNR { r[$1] = $2; rows += $2; tables++; next }
  !($1 in r) { print "FAIL: " $1 ": not in the restored copy"; bad = 1; next }
  r[$1] + 0 > $2 + 0 { print "FAIL: " $1 ": " r[$1] " rows restored but only " $2 " in the running database"; bad = 1; next }
  r[$1] + 0 < $2 + 0 { print "note: " $1 ": " $2 - r[$1] " more rows in the running database than in the snapshot" }
  END {
    if (!tables) { print "FAIL: the restored copy holds no table"; bad = 1 }
    print "RTO: restore " restore_s " s, total " total_s " s"
    print "restic restore drill of " kind " " (bad ? "FAILED" : "clean") ": " rows + 0 " rows in " tables + 0 " tables"
    exit bad
  }' <(printf '%s\n' "$restored") <(printf '%s\n' "$running")
