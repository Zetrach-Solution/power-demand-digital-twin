#!/usr/bin/env bash
# The restore drill of a small store's restic backups (decision 0071; RUNBOOK, "restic for the small stores"):
#   bash conf/deploy/restic/drill.sh airflow|keycloak|pub
# Restores the newest snapshot of the kind (resticprofile's `dump latest <kind>.dump`, profiles.yaml beside this file) into a throwaway
# started from the running database's own image (labelled pgdt.throwaway=true, no network, no published port) with the running database's
# roles (pg_dumpall --roles-only --no-role-passwords, run by the image's entrypoint at first start), into <kind>_drill made from template0
# (the image's init puts PostGIS and its schema tiger in POSTGRES_DB, where pg_restore --exit-on-error fails). Counts every table's rows on
# both sides from pg_dump --data-only (a COPY block a table, a line a row; no psql), the running side read-only. A failed pg_restore, a
# missing table or more rows in the copy fails; fewer is a note (the stores are written all the time). restic may die of SIGPIPE on a clean
# restore (pg_restore stops reading after the last entry): pg_restore's exit status and the counts judge, never the pipeline's.
# Only a container of the drill's name that carries the label is removed.
# pub's role is db/pub/apply_pub.py ADMIN's named setting, DT_PUB_ADMIN_USER with its default postgres (a test holds the two equal).
# Exit 0 with a last line `... clean: ...`; 1 with lines `FAIL: ...`.
set -euo pipefail
kind="${1:?usage: drill.sh airflow|keycloak|pub}"
only=()
case "$kind" in
  airflow) live=pgdt_airflow_db drill=pgdt_airflow_drill user=airflow db=airflow ;;
  keycloak) live=pgdt-prd-kcdb drill=pgdt_kc_drill user=keycloak db=keycloak ;;
  pub) live=pgdt_pub_prd drill=pgdt_pub_drill user="${DT_PUB_ADMIN_USER:-postgres}" db=pgdt_pub only=(-n pub -n pub_internal -n metadata -n tenancy -n scenario) ;;
  *) echo "FAIL: unknown kind $kind (airflow, keycloak, pub)"; exit 1 ;;
esac
target="${kind}_drill"
rp=("$HOME/.local/bin/resticprofile" --quiet --config "$(dirname "$0")/profiles.yaml" --name "$kind")   # by path: a unit's PATH lacks it
# "schema.table|rows" of every table pg_dump --data-only writes (pub: its five schemas only; an extension's own tables are not data)
rows() { awk 't != "" { if ($0 == "\\.") { print t "|" n; t = "" } else n++; next } /^COPY / { t = $2; n = 0 }'; }

remove() {
  local label
  label="$(docker inspect --format '{{ index .Config.Labels "pgdt.throwaway" }}' "$drill" 2> /dev/null)" || return 0
  if [ "$label" != true ]; then echo "FAIL: $drill does not carry the label pgdt.throwaway=true; it is left as it is"; return 1; fi
  docker rm -f -v "$drill" > /dev/null
}
remove
tmp="$(mktemp -d)"
trap 'rm -rf "$tmp"; remove || exit 1' EXIT
t0=$SECONDS
echo "newest snapshot of $kind (its time is the recovery point):"
"${rp[@]}" snapshots --tag "$kind" --latest 1
image="$(docker inspect --format '{{.Config.Image}}' "$live")"
# the copy's own bootstrap role exists already, and the image's entrypoint stops on the first error
docker exec "$live" pg_dumpall -U "$user" -l "$db" --roles-only --no-role-passwords | grep -vxF "CREATE ROLE $user;" > "$tmp/20_roles.sql"
POSTGRES_PASSWORD="$(od -An -N16 -tx1 /dev/urandom | tr -d ' \n')" \
  docker create --rm --name "$drill" --label pgdt.throwaway=true --network none -e POSTGRES_PASSWORD -e POSTGRES_USER="$user" -e POSTGRES_DB="$db" "$image" > /dev/null
docker cp "$tmp/20_roles.sql" "$drill:/docker-entrypoint-initdb.d/20_roles.sql"
docker start "$drill" > /dev/null
for _ in $(seq 120); do   # the image restarts its server once while it initialises
  [ "$(docker logs "$drill" 2>&1 | grep -c 'ready to accept connections')" -ge 2 ] && break
  sleep 2
done
docker exec "$drill" createdb -U "$user" -T template0 "$target"   # fails, and stops the drill, if the copy did not come up
t1=$SECONDS
if ! { "${rp[@]}" dump latest "$kind.dump" --tag "$kind" || true; } | docker exec -i "$drill" pg_restore -U "$user" -d "$target" --exit-on-error; then
  echo "FAIL: pg_restore of the newest $kind snapshot failed"
  exit 1
fi
restore_s=$((SECONDS - t1))
restored="$(docker exec "$drill" pg_dump -U "$user" -d "$target" --data-only "${only[@]}" | rows)"
running="$(docker exec -e "PGOPTIONS=-c default_transaction_read_only=on" "$live" pg_dump -U "$user" -d "$db" --data-only "${only[@]}" | rows)"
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
