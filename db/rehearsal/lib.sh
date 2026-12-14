#!/bin/bash
# Shared rules for the rehearsal scripts in this directory (source it; do not run it).
#
# These scripts create, stop and remove containers, so they are code, and they are reviewed code. The rules
# are enforced here, in one place, not left to each script's author:
#
#   1. A throwaway is named pgdt_<something> and is never the live database.
#   2. Every throwaway carries the label pgdt.throwaway=true (the database guard, decision D12, refuses to
#      stop or remove a container without it) and has no network: nothing outside can reach it, and it can
#      reach nothing.
#   3. A throwaway never mounts a host path or a volume. It may take the volumes of another *throwaway*
#      (the image-swap rehearsal does), never of a container that is not labelled. The one exception is REH_DATA_DIR (below): its
#      data directory on a bind mount under the rehearsal folder (the host setting PGDT_REHEARSAL_DIR), for a copy too large for
#      the system drive.
#   4. Only a labelled throwaway is ever stopped or removed. An unlabelled container of the same name is
#      left alone and the script stops.
#   5. The live database is only read, and only by pg_dump or pg_dumpall through `reh_from_live`; never psql.
#
# Stopping on a violation is on purpose (exit 2, with the reason). `REH_DOCKER` is the docker program; the
# unit test points it at a recorder so the rules can be tested without Docker.
export MSYS_NO_PATHCONV=1
REH_DOCKER="${REH_DOCKER:-docker}"
REH_LABEL_KEY="pgdt.throwaway"
# The live database is the warehouse container, by the name this host gives it: the host setting PGDT_DB_CONTAINER_NAME, read from the
# host env file only, and pgdt-db when the file does not set it (the name every host gives it after the cut-over). It is never read from
# the environment (DT_DB_CONTAINER, a REH_LIVE override, or a variable PGDT_DB_CONTAINER_NAME): any of them could name another
# container, by name, by container ID or by an ID prefix. reh_live_name sets REH_LIVE, and refuses a value that is not a container name
# or could be an ID or an ID prefix (hexadecimal only).
REH_LIVE=""
REH_NEVER="pgdt-db"
REH_POSTGIS="postgis/postgis@sha256:44126d872ac91993766c341e369c539e8196614321765d36a6f1bab0419a5fa5"
# The host settings (conf/deploy/host.env.template), read by pgdt_setting NAME: the environment first, then the host env file.
. "$(cd "$(dirname "${BASH_SOURCE[0]}")/../../conf/deploy" && pwd)/host_env.sh"

reh_die() { echo "[rehearsal] refused: $*" >&2; exit 2; }

reh_live_name() {
  local v
  v="$(PGDT_DB_CONTAINER_NAME='' pgdt_setting PGDT_DB_CONTAINER_NAME)"
  v="${v:-pgdt-db}"
  if ! [[ "$v" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ ]]; then reh_die "the live database's name '$v' (PGDT_DB_CONTAINER_NAME) is not a container name"; fi
  if [[ "$v" =~ ^[0-9a-fA-F]+$ ]]; then reh_die "the live database's name '$v' (PGDT_DB_CONTAINER_NAME) could be a container ID or an ID prefix"; fi
  REH_LIVE="$v"
}

reh_name_ok() {
  local n="$1"
  [[ "$n" =~ ^pgdt_[a-z0-9_]+$ ]] || reh_die "'$n' is not a throwaway name (pgdt_ then lowercase letters, digits, underscores)"
  local x
  # The environment's name and the host env file's (the one reh_live_name reads) are both refused, even where they disagree.
  for x in $REH_NEVER "$(pgdt_setting PGDT_DB_CONTAINER_NAME)" "$(PGDT_DB_CONTAINER_NAME='' pgdt_setting PGDT_DB_CONTAINER_NAME)"; do
    if [ -n "$x" ] && [ "$n" = "$x" ]; then reh_die "'$n' is a live database container"; fi
  done
  return 0
}

reh_exists() { "$REH_DOCKER" inspect "$1" >/dev/null 2>&1; }

# 0 only for a container that carries the throwaway label, with the exact value true.
reh_is_throwaway() {
  [ "$("$REH_DOCKER" inspect -f "{{index .Config.Labels \"$REH_LABEL_KEY\"}}" "$1" 2>/dev/null)" = "true" ]
}

# reh_rm NAME: remove a throwaway. Absent: fine. Present without the label: refuse.
reh_rm() {
  reh_name_ok "$1"
  reh_exists "$1" || return 0
  reh_is_throwaway "$1" || reh_die "container '$1' exists without the label $REH_LABEL_KEY=true; not touching it"
  # -v: remove the anonymous data volume with the container (the postgis image declares one, about 55 GB after
  # a restore); without it every rehearsal orphans a volume that nothing may prune.
  "$REH_DOCKER" rm -fv "$1" >/dev/null
}

# reh_stop NAME SECONDS: a clean stop of a throwaway.
reh_stop() {
  reh_name_ok "$1"
  reh_is_throwaway "$1" || reh_die "container '$1' is not a labelled throwaway; not stopping it"
  "$REH_DOCKER" stop -t "$2" "$1" >/dev/null
}

# REH_DATA_DIR: where a throwaway keeps its data directory when the copy is too large for the system drive (C: runs at 96%, and
# Docker's named volumes live there). It must be exactly <rehearsal folder>/<lowercase letters, digits, underscores>, where the
# rehearsal folder is the host setting PGDT_REHEARSAL_DIR, written as Docker names it: a bind mount of that one folder as the data
# directory, never any other host path (reh_datadir_ok). PGDATA is a subfolder of it, because the mount point itself cannot be a data
# directory. Without REH_DATA_DIR nothing changes: the labelled named volume, and PGDT_REHEARSAL_DIR is not read.
REH_DATADIR_LABEL="pgdt.datadir"

# reh_datadir_root: the rehearsal folder. Refused when it is unset, or is not an absolute folder (a drive letter allowed) whose last
# part is pgdt_rehearsal and whose parts are letters, digits, _ and - only, so it can never name a dot folder, a parent or another tree.
reh_datadir_root() {
  local root; root="$(pgdt_setting PGDT_REHEARSAL_DIR)"
  [ -n "$root" ] || reh_die "PGDT_REHEARSAL_DIR is not set: REH_DATA_DIR needs the rehearsal folder (conf/deploy/host.env.template)"
  [[ "$root" =~ ^([A-Za-z]:)?(/[A-Za-z0-9_-]+)*/pgdt_rehearsal$ ]] \
    || reh_die "PGDT_REHEARSAL_DIR '$root' is not an absolute folder named pgdt_rehearsal (forward slashes; letters, digits, _ and - only)"
  printf '%s' "$root"
}

reh_datadir_ok() {
  local root; root="$(reh_datadir_root)" || exit 2
  local name="${1#"$root"/}"
  { [ "$1" = "$root/$name" ] && [[ "$name" =~ ^[a-z0-9_]+$ ]]; } \
    || reh_die "REH_DATA_DIR '$1' is not $root/<name> (lowercase letters, digits, underscores)"
}

# reh_datadir_host DIR: the folder DIR names, as the shell sees it: through cygpath under Git Bash, a drive letter as WSL mounts it
# where there is no cygpath, else unchanged. REH_DATA_HOST_ROOT stands in for the rehearsal folder for the unit tests.
reh_datadir_host() {
  reh_datadir_ok "$1"
  local name="${1##*/}" root; root="$(reh_datadir_root)" || exit 2
  if [ -n "${REH_DATA_HOST_ROOT:-}" ]; then
    # a test seam, and only a test seam: honoured only when REH_DOCKER names a stand-in (never the real docker), and then only for a root whose
    # last component is exactly pgdt_rehearsal, so it cannot point rm -rf at another tree
    [ "$REH_DOCKER" != "docker" ] || reh_die "REH_DATA_HOST_ROOT is a test seam and is refused with the real docker"
    [[ "$REH_DATA_HOST_ROOT" =~ (^|/)pgdt_rehearsal$ ]] || reh_die "REH_DATA_HOST_ROOT '$REH_DATA_HOST_ROOT' does not end in /pgdt_rehearsal; refused"
    printf '%s/%s' "$REH_DATA_HOST_ROOT" "$name"
  elif command -v cygpath >/dev/null 2>&1; then printf '%s/%s' "$(cygpath -u "$root")" "$name"
  elif [[ "$root" =~ ^([A-Za-z]):(/.*)$ ]]; then printf '/mnt/%s%s/%s' "${BASH_REMATCH[1],,}" "${BASH_REMATCH[2]}" "$name"
  else printf '%s/%s' "$root" "$name"; fi
}

# reh_datadir_rm DIR: remove a throwaway's data folder, that exact folder, after its container is gone.
reh_datadir_rm() {
  local host; host=$(reh_datadir_host "$1") || exit 2
  [ ! -L "$host" ] || reh_die "'$host' is a symlink; not removing it"
  rm -rf -- "$host"
}

# reh_dispose NAME DIR (NAME must equal the folder's name): the end of a rehearsal that used REH_DATA_DIR: remove the labelled container by name (reh_rm), then that exact
# folder and nothing else. Refuses if the container still exists afterwards, so a folder is never removed under a running database.
reh_dispose() {
  reh_datadir_ok "$2"
  [ "$1" = "${2##*/}" ] || reh_die "container '$1' does not match the folder name '${2##*/}'; a folder is removed only with the container of the same name"
  # the folder is the one the container recorded when it was started (label pgdt.datadir), read before the container is removed
  if reh_exists "$1"; then
    local rec; rec=$("$REH_DOCKER" inspect -f "{{index .Config.Labels \"$REH_DATADIR_LABEL\"}}" "$1" 2>/dev/null)
    [ "$rec" = "$2" ] || reh_die "container '$1' recorded the data folder '$rec', not '$2'; not removing '$2'"
  fi
  reh_rm "$1"
  ! reh_exists "$1" || reh_die "container '$1' still exists; not removing its data folder"
  reh_datadir_rm "$2"
}

# reh_start NAME IMAGE [VOLUMES_FROM_THROWAWAY]: a labelled, networkless throwaway Postgres. Removes an old
# throwaway of the same name first (reh_rm refuses anything else), and takes the volumes of another
# throwaway only when asked and only if that one is labelled.
# The data directory is mounted as a volume that carries the label too. The postgres image declares that directory a
# VOLUME, so without this Docker makes an anonymous, unlabelled volume per container, and a container that is not removed with
# `rm -v` leaves it behind (43 of them, 7.5 GB, by 2026-10-14). A labelled one is found by `docker volume ls --filter
# label=pgdt.throwaway=true`, and reh_volume_rm may remove it. A container that takes another's volumes already has that mount.
reh_start() {
  local name="$1" image="$2" vf="${3:-}" extra=()
  reh_name_ok "$name"
  [ -n "$image" ] || reh_die "no image"
  if [ -n "$vf" ]; then
    reh_name_ok "$vf"
    reh_is_throwaway "$vf" || reh_die "'$vf' is not a labelled throwaway, so its volumes are not taken"
    extra=(--volumes-from "$vf")
  elif [ -n "${REH_DATA_DIR:-}" ]; then
    reh_datadir_ok "$REH_DATA_DIR"
    local host; host=$(reh_datadir_host "$REH_DATA_DIR") || exit 2
    [ ! -L "$host" ] || reh_die "REH_DATA_DIR '$REH_DATA_DIR' is a symlink; not using it"
    if [ -e "$host" ] && [ -n "$(ls -A "$host" 2>/dev/null)" ]; then reh_die "REH_DATA_DIR '$REH_DATA_DIR' exists and is not empty; not reusing it"; fi
    mkdir -p -- "$host"
    extra=(--mount "type=bind,source=$REH_DATA_DIR,target=/var/lib/postgresql/data" -e PGDATA=/var/lib/postgresql/data/pgdata --label "$REH_DATADIR_LABEL=$REH_DATA_DIR")
  else
    extra=(--mount "type=volume,target=/var/lib/postgresql/data,volume-label=$REH_LABEL_KEY=true")
  fi
  reh_rm "$name"
  "$REH_DOCKER" run -d --label "$REH_LABEL_KEY=true" --name "$name" --network none ${extra[@]+"${extra[@]}"} \
    -e POSTGRES_HOST_AUTH_METHOD=trust -e POSTGRES_DB=lab_database "$image" >/dev/null
}

# reh_wait NAME [TRIES]: until Postgres answers after its init process (so not the init-time server).
reh_wait() {
  local n="$1" tries="${2:-90}" i
  for i in $(seq "$tries"); do
    "$REH_DOCKER" logs "$n" 2>&1 | grep -q "init process complete" \
      && "$REH_DOCKER" exec "$n" psql -U postgres -d lab_database -tAc "select 1" >/dev/null 2>&1 && return 0
    sleep 2
  done
  reh_die "'$n' did not accept connections"
}

# reh_psql NAME [psql args]: psql inside a throwaway (the superuser there is the throwaway's own).
reh_psql() {
  local n="$1"; shift
  reh_name_ok "$n"
  "$REH_DOCKER" exec -i "$n" psql -U postgres -d lab_database "$@"
}

# reh_from_live pg_dump|pg_dumpall ARGS: read from the live database, with the two dump programs only.
reh_from_live() {
  local prog="$1"; shift
  case "$prog" in
    pg_dump|pg_dumpall) ;;
    *) reh_die "the live database is only read with pg_dump or pg_dumpall, not '$prog'" ;;
  esac
  # The live database is read as pgdt_platform, never as the superuser (least privilege, decision 0023). A role that is
  # not a superuser cannot read the password hashes, so the roles dump leaves them out; a throwaway needs none (trust).
  local extra=()
  [ "$prog" = pg_dumpall ] && extra=(--no-role-passwords)
  [ "$prog" = pg_dump ] && extra=(-N dbt_dev -N dbt_prod -T 'lab_data.run_registration*')   # dbt_dev and dbt_prod (migrate_030, 061) are the dbt runner's two target schemas: pgdt_platform has no USAGE on them, so a whole-database dump fails on it; a rehearsal copy has no use for it. lab_data.run_registration (and its sequence) is the run registry: no SELECT on the sequence either, same failure
  reh_live_name
  "$REH_DOCKER" exec "$REH_LIVE" "$prog" -U pgdt_platform ${extra[@]+"${extra[@]}"} "$@"
}

# reh_dump_ok WHAT STATUS: stop when the live dump that fed a pipeline failed. Call it straight after the pipeline with
# "${PIPESTATUS[0]}" (or $? for a plain redirect). Without it a refused dump left an empty schema behind and the script
# carried on: the pipeline's status is the last command's, and the loader is happy to read nothing.
reh_dump_ok() {
  [ "$2" = 0 ] || reh_die "$1 failed with exit $2: the throwaway was NOT loaded from it"
}

# reh_h3_guard ERRFILE: stop when loading the live schema into the throwaway failed because the image has no h3 extension. The grid
# tables carry h3 columns; on the plain PostGIS image their definitions fail to load and every later step looks at a schema with
# holes in it (a migration of the grid would be rehearsed against nothing). The repository's own image has the extension:
#   docker build -t pgdt-rehearsal-h3:w1 -f db/Dockerfile db/    then    REH_IMAGE=pgdt-rehearsal-h3:w1
reh_h3_guard() {
  [ -f "$1" ] || reh_die "reh_h3_guard: '$1' is not a file"
  if grep -qE 'extension "h3(_postgis)?" (does not exist|is not available)|type "public\.h3index" does not exist' "$1"; then
    reh_die "the live schema needs the h3 extension and this image has none: use the repository's own image (REH_IMAGE=pgdt-rehearsal-h3:w1, built from db/Dockerfile), not the plain PostGIS one"
  fi
}

# reh_hostpath PATH: a path docker.exe understands (C:/... on Windows under Git Bash; unchanged elsewhere).
reh_hostpath() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }

# reh_cp HOSTFILE NAME:DEST: copy a file into a throwaway (never out of the live database).
reh_cp() {
  local src="$1" dest="$2"
  reh_name_ok "${dest%%:*}"
  "$REH_DOCKER" cp "$(reh_hostpath "$src")" "$dest"
}

# reh_restore NAME FILE_IN_CONTAINER: load the data of a custom-format dump into a throwaway (the superuser there is the throwaway's
# own). It lives here, and not in a script, because this file is the one place under db/rehearsal/ that may spell the superuser
# (the exclude list of the pre-commit hook no-superuser-literal, which only shrinks).
reh_restore() {
  reh_name_ok "$1"
  "$REH_DOCKER" exec "$1" pg_restore -U postgres -d lab_database --data-only --disable-triggers "$2"
}

# reh_exec NAME COMMAND...: run a program inside a throwaway (pg_restore, for instance).
reh_exec() {
  local n="$1"; shift
  reh_name_ok "$n"
  "$REH_DOCKER" exec "$n" "$@"
}

# ---- compose projects and volumes of a throwaway (the external-volume proof, Zetrach-Solution/power-grid-dt-history#208) --------------------------------------------
# The same name guard as the containers above: pgdt_ then lowercase, never a live container's name.

# reh_image_present IMAGE: 0 when the image is local.
reh_image_present() { "$REH_DOCKER" image inspect "$1" >/dev/null 2>&1; }

# reh_leftovers PREFIX: how many volumes plus containers have a name starting with PREFIX (a throwaway prefix).
reh_leftovers() {
  [[ "$1" =~ ^pgdt_[a-z0-9_]+$ ]] || reh_die "'$1' is not a throwaway prefix (pgdt_ then lowercase letters, digits, underscores)"
  local v c
  v=$("$REH_DOCKER" volume ls -q 2>/dev/null | grep -c "^$1")
  c=$("$REH_DOCKER" ps -a --format '{{.Names}}' 2>/dev/null | grep -c "^$1")
  echo $((v + c))
}

reh_volume_exists() { reh_name_ok "$1"; "$REH_DOCKER" volume inspect "$1" >/dev/null 2>&1; }

# 0 only for a volume that carries the throwaway label, with the exact value true.
reh_volume_labelled() {
  reh_name_ok "$1"
  [ "$("$REH_DOCKER" volume inspect -f "{{index .Labels \"$REH_LABEL_KEY\"}}" "$1" 2>/dev/null)" = "true" ]
}

# reh_volume_create NAME: a labelled volume. Refuses one that already exists (it would not be this script's).
reh_volume_create() {
  reh_name_ok "$1"
  ! "$REH_DOCKER" volume inspect "$1" >/dev/null 2>&1 || reh_die "volume '$1' already exists; not touching it"
  "$REH_DOCKER" volume create --label "$REH_LABEL_KEY=true" "$1" >/dev/null
}

# reh_volume_rm NAME: remove a throwaway volume. Absent: fine. Present without the label: refuse.
reh_volume_rm() {
  reh_name_ok "$1"
  "$REH_DOCKER" volume inspect "$1" >/dev/null 2>&1 || return 0
  reh_volume_labelled "$1" || reh_die "volume '$1' exists without the label $REH_LABEL_KEY=true; not removing it"
  "$REH_DOCKER" volume rm "$1" >/dev/null
}

# reh_compose_file_ok PROJECT FILE: read the compose file BEFORE docker sees it and refuse anything but the one narrow shape a
# throwaway project needs. A whitelist, not a search for bad words: every line must be one of the patterns below, so a file cannot
# name a live container, the live volume, a bind mount, an include or a second project. Names must start with pgdt_ (and a volume
# with the project's own name); the project name in the file must be the project it is run as.
reh_compose_file_ok() {
  local proj="$1" file="$2" line m sec="" seen_services=0 seen_volumes=0 seen_name=0
  [ -f "$file" ] || reh_die "compose file '$file' not found"
  while IFS= read -r line || [ -n "$line" ]; do
    line="${line%$'\r'}"
    if [[ -z "${line//[[:space:]]/}" || "$line" =~ ^[[:space:]]*# ]]; then continue; fi
    if   [[ "$line" =~ ^name:\ (pgdt_[a-z0-9_]+)$ ]]; then
      [ "${BASH_REMATCH[1]}" = "$proj" ] || reh_die "compose file '$file' names project '${BASH_REMATCH[1]}', not '$proj'"
      [ "$seen_name" = 0 ] || reh_die "compose file '$file' names its project twice"
      seen_name=1
    elif [[ "$line" == "services:" ]]; then
      [ "$seen_services" = 0 ] || reh_die "compose file '$file' has a second 'services:' key (a duplicate key is how a line is smuggled past a line reader)"
      seen_services=1; sec=services
    elif [[ "$line" == "volumes:" ]]; then
      [ "$seen_volumes" = 0 ] || reh_die "compose file '$file' has a second top-level 'volumes:' key"
      seen_volumes=1; sec=volumes
    elif [[ "$sec" == services ]]; then
      if   [[ "$line" =~ ^\ \ [a-z][a-z0-9_]*:$ ]]; then :                                          # a service key
      elif [[ "$line" =~ ^\ \ \ \ image:\ [A-Za-z0-9][A-Za-z0-9._/:@-]*$ ]]; then :
      elif [[ "$line" =~ ^\ \ \ \ entrypoint:\ \[\"sleep\",\ \"[0-9]+\"\]$ ]]; then :
      elif [[ "$line" == "    network_mode: none" ]]; then :
      elif [[ "$line" == '    labels: ["pgdt.throwaway=true"]' ]]; then :
      elif [[ "$line" =~ ^\ \ \ \ volumes:\ \[\"(pgdt_[a-z0-9_]+):/proof\"\]$ ]]; then
        m="${BASH_REMATCH[1]}"; [[ "$m" == "$proj"* ]] || reh_die "compose file '$file' mounts volume '$m', which is not the project's own ('$proj...')"
      else reh_die "compose file '$file' has a line a throwaway compose file may not have (services): $line"; fi
    elif [[ "$sec" == volumes ]]; then
      if   [[ "$line" =~ ^\ \ (pgdt_[a-z0-9_]+):$ ]]; then                                          # a volume key
        m="${BASH_REMATCH[1]}"; [[ "$m" == "$proj"* ]] || reh_die "compose file '$file' declares volume '$m', which is not the project's own ('$proj...')"
      elif [[ "$line" == "    external: true" ]]; then :
      elif [[ "$line" == '    labels: ["pgdt.throwaway=true"]' ]]; then :
      elif [[ "$line" =~ ^\ \ \ \ name:\ (pgdt_[a-z0-9_]+)$ ]]; then
        m="${BASH_REMATCH[1]}"; [[ "$m" == "$proj"* ]] || reh_die "compose file '$file' names volume '$m', which is not the project's own ('$proj...')"
      else reh_die "compose file '$file' has a line a throwaway compose file may not have (volumes): $line"; fi
    else
      reh_die "compose file '$file' has a line outside services: and volumes: that a throwaway compose file may not have: $line"
    fi
  done < "$file"
}

# reh_compose PROJECT FILE ARGS...: docker compose in a THROWAWAY project. The project name is guarded; the project and the
# file are always explicit (the file is relative to the current directory, which must be the throwaway's own temp directory);
# nothing comes from an environment variable or a .env file; and the file itself is read first (reh_compose_file_ok), so docker is
# never started on a file that names anything outside the throwaway.
reh_compose() {
  local proj="$1" file="$2"; shift 2
  reh_name_ok "$proj"
  [[ "$file" =~ ^[A-Za-z0-9_.-]+\.ya?ml$ ]] || reh_die "'$file' is not a plain compose file name (relative, in the current directory)"
  reh_compose_file_ok "$proj" "$file"
  "$REH_DOCKER" compose --project-name "$proj" --project-directory . -f "$file" "$@"
}

# reh_volume_read VOLUME IMAGE FILE: print one file from a throwaway volume, in a networkless container that is removed again.
reh_volume_read() {
  reh_name_ok "$1"
  "$REH_DOCKER" run --rm --network none --entrypoint cat -v "$1:/proof" "$2" "/proof/$3" 2>/dev/null
}
