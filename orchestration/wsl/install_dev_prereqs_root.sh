#!/usr/bin/env bash
# The root part of the WSL host, for the project lead to run (RUNBOOK, "Development environment (WSL)" and "The service account
# pgdt"). No agent runs it, but --dry-run, which changes nothing and needs no sudo.
#
#   wsl -d Ubuntu-24.04 --cd ~ -- sudo bash <the Windows checkout, as WSL sees it>/orchestration/wsl/install_dev_prereqs_root.sh
#   ... install_dev_prereqs_root.sh --service-account [--host-env FILE] [--dry-run]
#
# Without an option: the development prerequisites, once; install_linux_env.sh --dev follows it, as the Linux user, with no sudo.
# What it changes, nothing else:
#   apt packages  from Ubuntu: python3.12-venv, postgresql-client, openssl, ca-certificates, curl, gnupg.
#                 rclone, which the off-site copy of the backups runs (db/archive_offsite.py; RUNBOOK, "Off-site copy (OneDrive)"),
#                 from rclone's own release, the .deb for this architecture, pinned by version and by the SHA-256 that release's
#                 SHA256SUMS states, checked before dpkg installs it: Ubuntu 24.04 ships rclone 1.60.1, older than 1.67, the first
#                 with --onedrive-hard-delete (db/archive_offsite.py MIN_RCLONE). Installed only when `rclone version` is not it.
#                 gh from GitHub's own apt repository (cli.github.com), the route GitHub documents for Ubuntu.
#                 nodejs 24 from NodeSource's apt repository (node_24.x): web/package.json asks for node >=24.16.0 <25,
#                 and Ubuntu 24.04 ships 18. NodeSource rather than the official tarball: apt keeps it current within 24
#                 with the rest of the system, and it lands in /usr/bin, on every PATH, with nothing per user.
#                 Each repository comes with its signing key in /etc/apt/keyrings and `signed-by`; no setup script is
#                 piped into a shell.
#   /etc/wsl.conf [interop] appendWindowsPath=false, so Windows programs on the Windows PATH (claude, node, npm) stop
#                 shadowing Linux ones. Every other line of the file stays; the old file is kept beside it as
#                 /etc/wsl.conf.before_<UTC stamp>. Running it again changes nothing.
#
# The wsl.conf change takes effect when the distribution restarts. This script does not restart it; it prints how.
#
# --service-account: the runtime's own Linux account (the ruling of 2026-12-01, option B with isolation; migration step A4), to which
# Airflow, MLflow, the WSL backup and liveness timers and the jobs clone move as systemd system units. Each step looks first, changes
# only what differs and says what it did, so running it again changes nothing:
#   account     the system user pgdt with a group of its own: no password (locked), shell /usr/sbin/nologin, home /var/lib/pgdt.
#               An account pgdt that exists with another home or shell is refused, never changed.
#   groups      pgdt joins docker (made when absent), for the docker commands the backups and the DAGs run. The personal account (the
#               one that ran sudo, or PGDT_DEV_USER) joins pgdt, so development reads the runtime's clone, logs and backups and writes
#               none of them. A group joined takes effect at that account's next login.
#   folders     owned by pgdt:pgdt: the home and .config/pgdt (0750), .config/pgdt/secrets (0700: the group reads no secret).
#   host.env    with --host-env FILE: FILE becomes ~pgdt/.config/pgdt/host.env (0640), the old one kept beside it as
#               host.env.before_<UTC stamp>. It holds the account's host settings (conf/deploy/host.env.template), paths only; a
#               secret stays in its own file under .config/pgdt/secrets.
#   backups     the backups stay in the Windows folders they are in today, so that the seal job (SYSTEM, which cannot read the WSL
#               disk image) and every Windows reader find them unchanged, and none of them grows the disk image on C:. The host env
#               file names them: DT_BACKUP_DIR (the warehouse twin), DT_PUB_BACKUP_DIR and
#               DT_KEYCLOAK_BACKUP_DIR are each ~pgdt/backups/<name>, and <name> is a subfolder of DT_BACKUP_WINDOWS_DIR, the
#               Windows folder that holds them. Each becomes a mount of that subfolder for pgdt, in /etc/fstab (the old file kept
#               as fstab.before_<UTC stamp>) and mounted now, with no restart of the distribution, by systemd: after the fstab
#               change, `systemctl daemon-reload` makes systemd generate a .mount unit for each line, and `systemctl start` of
#               those units (named by `systemd-escape --path --suffix=mount`) mounts them. Never a plain `mount`: in WSL a shell,
#               under sudo too, is in another mount namespace than systemd (PID 1), so a mount made from it is seen by that shell
#               and by no service (host, 2026-12-01: every backup unit found its folder empty and root's). A unit already active
#               is left alone. The backup services name their folder in RequiresMountsFor= (governance/host_tasks.py), so
#               systemd mounts it again before each run, after a restart of the distribution too:
#                 <drive>: on /var/lib/pgdt-drvfs/<drive>, drvfs, metadata,uid=<pgdt>,gid=<pgdt>,umask=027,fmask=137: the drive,
#                   in a folder only root enters (0700), so pgdt reaches no other folder of it. A drvfs source must be the root
#                   of a volume, not an arbitrary folder; Microsoft's answer for a folder is a bind mount of it.
#                 <drive mount>/<folder>/<name> on ~pgdt/backups/<name>, bind,nofail: what the runtime writes.
#               metadata, because the masks act only with it (Microsoft, "Advanced settings configuration in WSL"): owner pgdt
#               rwx, group pgdt (the personal account) r-x, others nothing; without it every Linux account would get the Windows
#               user's rights. Neither way touches a Windows ACL: a file made there inherits its folder's, as one made through
#               the drive's automount does today. While a mount is missing its mount point is root's (0755), so a backup fails and
#               its check says so, rather than write into the disk image. Then pgdt writes and removes a probe file in each
#               folder, and the personal account must be able to read each, each run through `systemd-run` as a transient unit
#               (User=pgdt, Group=pgdt, UMask=0027, as the backup services run), so that it sees what the services see; a failure
#               stops the mount units the run started, puts /etc/fstab back and reloads systemd.
#   the clone   as pgdt, with PGDT_HOME=/var/lib/pgdt: install_linux_env.sh clones this checkout into ~pgdt/repo (once; sync_clone.sh
#               keeps it at main from then on) and brings its .venv and dbt/.venv to their locks; then install_airflow.sh into
#               ~pgdt/airflow-pgdt, once.
# It installs no systemd unit file and enables nothing; it starts only the .mount units systemd generates from its fstab lines. The
# service units are rendered from conf/deploy/host_tasks.yaml (governance/host_tasks.py render --system-units) and installed as RUNBOOK
# says. --dry-run prints each change as `+ command` and makes none.
# PGDT_HOST_ROOT, for the tests' dry run only (a real run refuses it): every file and folder this script looks at (the fstab, systemd's
# mount table, the folders, the host env file, the Windows folders wslpath names) is looked at under that folder instead of /, so the dry
# run gives the same answer on any host, the service account's own included. What it prints, and what a real run changes, are this
# host's paths.
set -euo pipefail

mode=prereqs
dry=no
host_env=""
while [ "$#" -gt 0 ]; do
  case "$1" in
    --service-account) mode=service ;;
    --host-env) host_env="${2:-}"; [ -n "$host_env" ] || { echo "--host-env needs a file" >&2; exit 2; }; shift ;;
    --dry-run) dry=yes ;;
    *) echo "usage: install_dev_prereqs_root.sh [--service-account [--host-env FILE] [--dry-run]]" >&2; exit 2 ;;
  esac
  shift
done
if [ "$mode" != service ] && { [ "$dry" = yes ] || [ -n "$host_env" ]; }; then
  echo "--host-env and --dry-run go with --service-account" >&2; exit 2
fi
host="${PGDT_HOST_ROOT:-}"                                       # empty: this host (header, PGDT_HOST_ROOT)
if [ -n "$host" ] && [ "$dry" = no ]; then echo "PGDT_HOST_ROOT is for a dry run only" >&2; exit 2; fi
if [ "$(id -u)" != 0 ] && [ "$dry" = no ]; then echo "run this with sudo: it installs packages, edits /etc/wsl.conf or makes an account" >&2; exit 1; fi

SVC=pgdt
SVC_HOME=/var/lib/pgdt
DRIVES=/var/lib/pgdt-drvfs                                       # the service account's mounts of Windows drives; root only (0700)
BACKUP_SETTINGS="DT_BACKUP_DIR DT_PUB_BACKUP_DIR DT_KEYCLOAK_BACKUP_DIR"
PROBE=.pgdt_write_probe
fstab=/etc/fstab
mounts=/proc/1/mounts                                            # systemd's mount table, which the services see; never this shell's
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

run() {           # run <command...>: print it, then run it unless this is a dry run
  echo "+ $*"
  if [ "$dry" = no ]; then "$@"; fi
}

in_group() {      # in_group <user> <group>
  id -nG "$1" 2> /dev/null | tr ' ' '\n' | grep -qxF "$2"
}

folder() {        # folder <mode> <path> [<owner:group>]: a folder with that owner (pgdt:pgdt unless given) and mode
  local own="${3:-$SVC:$SVC}"
  if [ -d "$host$2" ] && [ "$(stat -c '%U:%G %a' "$host$2")" = "$own $1" ]; then
    echo "folder: $2 is $own $1 already"
  else
    run install -d -o "${own%%:*}" -g "${own#*:}" -m "$1" "$2"
  fi
}

mounted() {       # mounted <path>: true when a filesystem is mounted on that very path
  awk -v t="$1" '$2 == t { found = 1 } END { exit !found }' "$host$mounts" 2> /dev/null
}

in_pid1() {       # in_pid1 <user> <command...>: run a command that changes nothing as that user, in systemd's mount namespace (a transient unit)
  local user="$1"; shift
  systemd-run --wait --pipe --quiet --collect -p User="$user" -- "$@"
}

svc_setting() {   # svc_setting <file> <NAME>: a host setting of that file alone (conf/deploy/host_env.sh), never this shell's variable
  env -i PATH="$PATH" PGDT_HOST_ENV="$1" "$BASH" -c '. "$1"; pgdt_setting "$2"' svc_setting "$here/../../conf/deploy/host_env.sh" "$2"
}

as_svc() {        # as_svc <NAME=value...> <command...>: run as pgdt, with a clean environment, its home as HOME and PGDT_HOME
  run runuser -u "$SVC" -- env -i HOME="$SVC_HOME" USER="$SVC" LOGNAME="$SVC" PATH=/usr/local/bin:/usr/bin:/bin PGDT_HOME="$SVC_HOME" "$@"
}

service_account() {
  local dev="${PGDT_DEV_USER:-${SUDO_USER:-}}" entry stamp dest="$SVC_HOME/.config/pgdt/host.env" f
  if [ -z "$dev" ] || [ "$dev" = root ] || ! getent passwd "$dev" > /dev/null; then
    echo "the personal account is unknown: run this with sudo from it, or set PGDT_DEV_USER" >&2; exit 1
  fi
  if [ -n "$host_env" ] && [ ! -f "$host_env" ]; then echo "--host-env $host_env: no such file" >&2; exit 1; fi

  if entry="$(getent passwd "$SVC")"; then
    if [ "$(echo "$entry" | cut -d: -f6,7)" != "$SVC_HOME:/usr/sbin/nologin" ]; then
      echo "account: $SVC exists with home and shell $(echo "$entry" | cut -d: -f6,7), not $SVC_HOME:/usr/sbin/nologin; refusing to change it" >&2
      exit 1
    fi
    echo "account: $SVC exists ($SVC_HOME, /usr/sbin/nologin)"
  else
    run useradd --system --user-group --home-dir "$SVC_HOME" --create-home --shell /usr/sbin/nologin --comment "PGDT runtime" "$SVC"
  fi

  if getent group docker > /dev/null; then echo "group: docker exists"; else run groupadd --system docker; fi
  if in_group "$SVC" docker; then echo "group: $SVC is in docker"; else run usermod -aG docker "$SVC"; fi
  if in_group "$dev" "$SVC"; then echo "group: $dev is in $SVC"; else run usermod -aG "$SVC" "$dev"; fi
  if [ -S "$host/var/run/docker.sock" ]; then
    echo "docker: the socket is $(stat -c '%U:%G %a' "$host/var/run/docker.sock"); $SVC reaches it through the group docker"
  else
    echo "docker: no /var/run/docker.sock in this distribution now; Docker Desktop's WSL integration makes it when Docker runs"
  fi

  folder 750 "$SVC_HOME"
  folder 750 "$SVC_HOME/.config"
  folder 750 "$SVC_HOME/.config/pgdt"
  folder 700 "$SVC_HOME/.config/pgdt/secrets"

  if [ -n "$host_env" ]; then
    if [ -f "$host$dest" ] && cmp -s "$host_env" "$host$dest"; then
      echo "host.env: $dest holds $host_env already"
    else
      stamp="$(date -u +%Y%m%dT%H%M%SZ)"
      if [ -f "$host$dest" ]; then run cp -p "$dest" "$dest.before_$stamp"; fi
      run install -o "$SVC" -g "$SVC" -m 640 "$host_env" "$dest"
    fi
  elif [ -f "$host$dest" ]; then
    echo "host.env: $dest is there, unchanged (--host-env FILE replaces it)"
  else
    echo "host.env: none yet; give --host-env FILE (RUNBOOK, \"The service account pgdt\")"
  fi

  backup_mounts "${host_env:-$host$dest}" "$dev"

  as_svc PGDT_SOURCE="${PGDT_SOURCE:-$(cd "$here/../.." && pwd)}" bash "$here/install_linux_env.sh"
  if [ -x "$host$SVC_HOME/airflow-pgdt/venv/bin/airflow" ]; then
    echo "airflow: installed in $SVC_HOME/airflow-pgdt"
  else
    as_svc bash "$SVC_HOME/repo/orchestration/wsl/install_airflow.sh"
  fi

  echo
  if [ "$dry" = yes ]; then echo "dry run: nothing was changed"; fi
  cat <<EOF
next (RUNBOOK, "The service account pgdt"): $dev logs in again, so that the group $SVC takes effect; the secrets files go into
$SVC_HOME/.config/pgdt/secrets (migration step A5); then the system units are rendered, read, and installed with sudo bash.
Nothing here installed or enabled a unit; the only units it started are the backup folders' mounts.
EOF
}

backup_mounts() {   # backup_mounts <host env file> <personal account>: the Windows backup folders, mounted for pgdt (header, "backups")
  local file="$1" dev="$2" re win drive rel root uid gid s v name t d line want have entry stamp="" i ids
  local -a targets=() lines=() add=() points=() units=() start=() started=() as_unit=()
  if [ ! -r "$file" ]; then
    echo "backups: no host env file to read ($file); the backup folders are not mounted (give --host-env FILE)"
    return 0
  fi
  re='^([A-Za-z]):\\([^[:space:]]+)$'
  win="$(svc_setting "$file" DT_BACKUP_WINDOWS_DIR)"
  if ! [[ "$win" =~ $re ]] || [[ "$win" == *..* ]]; then
    echo "backups: DT_BACKUP_WINDOWS_DIR in $file is '$win', not a folder on a Windows drive (<drive>:\\<folder>, no spaces)" >&2; exit 1
  fi
  drive="${BASH_REMATCH[1]}"
  rel="${BASH_REMATCH[2]//\\//}"
  rel="${rel%/}"
  root="$DRIVES/${drive,,}"
  for s in $BACKUP_SETTINGS; do
    v="$(svc_setting "$file" "$s")"
    name="${v#"$SVC_HOME/backups/"}"
    if [ -z "$v" ] || [ "$name" = "$v" ] || ! [[ "$name" =~ ^[A-Za-z0-9_][A-Za-z0-9._-]*$ ]]; then
      echo "backups: $s in $file is '$v', not $SVC_HOME/backups/<the name of a subfolder of $win>" >&2; exit 1
    fi
    for t in "${targets[@]}"; do
      [ "$t" != "$v" ] || { echo "backups: $s in $file is $v, which another backup setting names too" >&2; exit 1; }
    done
    targets+=("$v")
  done

  if entry="$(getent passwd "$SVC")"; then
    uid="$(echo "$entry" | cut -d: -f3)"; gid="$(echo "$entry" | cut -d: -f4)"
  else
    uid="<uid-of-$SVC>"; gid="<gid-of-$SVC>"                    # a dry run before the account exists
  fi
  lines=("${drive^^}: $root drvfs metadata,uid=$uid,gid=$gid,umask=027,fmask=137 0 0")
  for t in "${targets[@]}"; do lines+=("$root/$rel/${t##*/} $t none bind,nofail 0 0"); done

  # everything that can refuse is looked at before anything changes
  if ! command -v systemd-escape > /dev/null; then
    echo "backups: no systemd-escape here; the mounts are systemd's mount units, so this needs systemd" >&2; exit 1
  fi
  if [ "$dry" = no ] && [ ! -d "$host/run/systemd/system" ]; then
    echo "backups: systemd is not running in this distribution ([boot] systemd=true in /etc/wsl.conf); the mounts are its mount units" >&2; exit 1
  fi
  points=("$root" "${targets[@]}")                              # the drive first: each bind mount's source is on it
  for t in "${points[@]}"; do units+=("$(systemd-escape --path --suffix=mount "$t")"); done
  for line in "${lines[@]}"; do
    t="$(echo "$line" | awk '{ print $2 }')"
    want="$(echo "$line" | awk '{ $1 = $1; print }')"
    have="$(awk -v t="$t" '$1 !~ /^#/ && $2 == t { $1 = $1; print }' "$host$fstab" 2> /dev/null || true)"
    if [ -z "$have" ]; then
      add+=("$line")
    elif [ "$have" = "$want" ]; then
      echo "fstab: $fstab holds: $line"
    else
      echo "fstab: $fstab mounts $t otherwise ($have); refusing to change it" >&2; exit 1
    fi
  done
  for d in warehouse pub keycloak; do                         # the empty folders that an earlier version made in their place
    d="$SVC_HOME/backups/$d"
    if [ -d "$host$d" ] && ! mounted "$d" && [ -n "$(ls -A "$host$d" 2> /dev/null || echo unread)" ]; then
      echo "backups: $d is not empty, or cannot be read: it is the layout before these mounts; look at it first" >&2; exit 1
    fi
  done
  if command -v wslpath > /dev/null; then
    for t in "${targets[@]}"; do
      d="$(wslpath -u "${drive^^}:\\${rel//\//\\}\\${t##*/}" 2> /dev/null || true)"
      if [ -n "$d" ] && [ -d "$host$d" ]; then
        echo "backups: ${win}\\${t##*/} is there"
      else
        echo "backups: ${win}\\${t##*/} is not there; the Windows readers read that folder, so it is not made here" >&2; exit 1
      fi
    done
  fi

  for d in warehouse pub keycloak; do
    if [ -d "$host$SVC_HOME/backups/$d" ] && ! mounted "$SVC_HOME/backups/$d"; then run rmdir "$SVC_HOME/backups/$d"; fi
  done
  folder 700 "$DRIVES" root:root
  if mounted "$root"; then echo "mount: $root is mounted already"; else folder 700 "$root" root:root; fi
  folder 750 "$SVC_HOME/backups" "root:$SVC"
  for t in "${targets[@]}"; do
    if mounted "$t"; then echo "mount: $t is mounted already"; else folder 755 "$t" root:root; fi
  done

  if [ "${#add[@]}" -gt 0 ]; then
    stamp="$(date -u +%Y%m%dT%H%M%SZ)"
    if [ -f "$host$fstab" ]; then run cp -p "$fstab" "$fstab.before_$stamp"; fi
    echo "+ append to $fstab:"
    printf '    %s\n' "${add[@]}"
    if [ "$dry" = no ]; then
      {
        if [ -s "$fstab" ] && [ -n "$(tail -c 1 "$fstab")" ]; then echo; fi
        echo "# PGDT: the backup folders of the service account $SVC (orchestration/wsl/install_dev_prereqs_root.sh --service-account)"
        printf '%s\n' "${add[@]}"
      } >> "$fstab"
    fi
  fi

  undo() {          # undo <what failed>: stop the mount units this run started, put /etc/fstab back if this run changed it, and stop
    echo "backups: $1" >&2
    if [ "${#started[@]}" -gt 0 ]; then run systemctl stop "${started[@]}" || true; fi
    if [ -n "$stamp" ] && [ -f "$host$fstab.before_$stamp" ]; then
      run cp -p "$fstab.before_$stamp" "$fstab"
      run systemctl daemon-reload || true                       # the units generated from the lines taken out go with them
      echo "fstab: put back as it was" >&2
    fi
    exit 1
  }
  # the mounts are systemd's, never this shell's (header, "backups"): its units, generated from the fstab lines, started in its namespace
  for i in "${!points[@]}"; do
    if systemctl is-active --quiet "${units[i]}" 2> /dev/null; then
      echo "mount: ${points[i]} is mounted already (${units[i]} is active)"
    else
      start+=("${units[i]}")
    fi
  done
  if [ -n "$stamp" ] || [ "${#start[@]}" -gt 0 ]; then
    run systemctl daemon-reload || undo "systemctl daemon-reload failed"
  fi
  if [ "${#start[@]}" -gt 0 ]; then
    started=("${start[@]}")
    run systemctl start "${start[@]}" || undo "systemctl start ${start[*]} failed (journalctl -u <unit> says why)"
  fi

  # each check runs as a transient unit of systemd, so it sees the folders exactly as the backup services do
  as_unit=(systemd-run --wait --pipe --quiet --collect -p User="$SVC" -p Group="$SVC" -p UMask=0027 --)
  for t in "${targets[@]}"; do
    if [ "$dry" = no ]; then
      ids="$(in_pid1 root stat -c %d -- "$root" "$t")" || undo "$t cannot be looked at in systemd's mount namespace"
      [ "$(printf '%s\n' "$ids" | sort -u | wc -l)" = 1 ] || undo "$t is mounted, but not from the drive mount $root"
    fi
    run "${as_unit[@]}" touch -- "$t/$PROBE" || undo "$SVC cannot write a file into $t"
    run "${as_unit[@]}" rm -- "$t/$PROBE" || undo "$SVC cannot remove its file $t/$PROBE"
    if [ "$dry" = no ]; then
      in_pid1 "$dev" test -r "$t" -a -x "$t" || undo "$dev cannot read $t (it should, through the group $SVC)"
      if in_pid1 "$dev" test -w "$t"; then echo "backups: WARNING: $dev can write $t; only $SVC should" >&2; fi
      echo "backups: $t: $SVC wrote and removed a file there as its services do; $dev reads it"
    fi
  done
}

if [ "$mode" = service ]; then
  service_account
  exit 0
fi

. /etc/os-release
[ "${VERSION_CODENAME:-}" = noble ] || { echo "this is written for Ubuntu 24.04 (noble), not ${PRETTY_NAME:-unknown}" >&2; exit 1; }

export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y python3.12-venv postgresql-client openssl ca-certificates curl gnupg

# rclone: its own release, pinned (header). A new pin takes the version and the two lines of https://downloads.rclone.org/v<version>/SHA256SUMS
RCLONE_VERSION=1.75.2
case "$(dpkg --print-architecture)" in
  amd64) rclone_deb=rclone-v$RCLONE_VERSION-linux-amd64.deb; rclone_sum=efbfe852181f7191eb3c9043ed1ab49c9b2d0ba045c61c926a5da111c939ec5c ;;
  arm64) rclone_deb=rclone-v$RCLONE_VERSION-linux-arm64.deb; rclone_sum=b8ba161d5c837206fad79ff1aabf0a81aa02a5fb164cdbc0ff5db4160aecd278 ;;
  *) echo "rclone: no pinned release for $(dpkg --print-architecture)" >&2; exit 1 ;;
esac
if [ "$(rclone version 2> /dev/null | head -n 1)" = "rclone v$RCLONE_VERSION" ]; then
  echo "rclone: v$RCLONE_VERSION installed already"
else
  deb_dir="$(mktemp -d)"
  curl -fsSL "https://downloads.rclone.org/v$RCLONE_VERSION/$rclone_deb" -o "$deb_dir/$rclone_deb"
  if ! echo "$rclone_sum  $deb_dir/$rclone_deb" | sha256sum --check --quiet --strict -; then
    rm -rf "$deb_dir"
    echo "rclone: $rclone_deb does not match its pinned SHA-256; nothing was installed" >&2; exit 1
  fi
  dpkg -i "$deb_dir/$rclone_deb"                                # replaces Ubuntu's rclone 1.60.1 when that is installed
  rm -rf "$deb_dir"
fi

install -d -m 0755 /etc/apt/keyrings
# gh: GitHub's binary keyring and repository
curl -fsSL https://cli.github.com/packages/githubcli-archive-keyring.gpg -o /etc/apt/keyrings/githubcli-archive-keyring.gpg
chmod go+r /etc/apt/keyrings/githubcli-archive-keyring.gpg
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/githubcli-archive-keyring.gpg] https://cli.github.com/packages stable main" \
  > /etc/apt/sources.list.d/github-cli.list
# nodejs 24: NodeSource's armored key, dearmored; the pin keeps Ubuntu's own nodejs from being chosen
curl -fsSL https://deb.nodesource.com/gpgkey/nodesource-repo.gpg.key | gpg --dearmor --yes -o /etc/apt/keyrings/nodesource.gpg
chmod go+r /etc/apt/keyrings/nodesource.gpg
echo "deb [signed-by=/etc/apt/keyrings/nodesource.gpg] https://deb.nodesource.com/node_24.x nodistro main" \
  > /etc/apt/sources.list.d/nodesource.list
printf 'Package: nodejs\nPin: origin deb.nodesource.com\nPin-Priority: 600\n' > /etc/apt/preferences.d/nodejs
apt-get update
apt-get install -y gh nodejs

# /etc/wsl.conf: set appendWindowsPath=false in [interop], adding the key or the section when absent
conf=/etc/wsl.conf
touch "$conf"
new="$(mktemp)"
awk '
  /^[[:space:]]*\[/ {
    if (sec == "interop" && !done) { print "appendWindowsPath=false"; done = 1 }
    sec = ($0 ~ /^[[:space:]]*\[[[:space:]]*interop[[:space:]]*\]/) ? "interop" : "other"
  }
  sec == "interop" && /^[[:space:]]*appendWindowsPath[[:space:]]*=/ {
    if (!done) { print "appendWindowsPath=false"; done = 1 }
    next
  }
  { print }
  END {
    if (sec == "interop" && !done) { print "appendWindowsPath=false"; done = 1 }
    if (!done) { print ""; print "[interop]"; print "appendWindowsPath=false" }
  }
' "$conf" > "$new"
if cmp -s "$conf" "$new"; then
  rm -f "$new"
  echo "wsl.conf: appendWindowsPath=false already set; unchanged"
  restart=no
else
  cp -p "$conf" "$conf.before_$(date -u +%Y%m%dT%H%M%SZ)"
  install -m 0644 "$new" "$conf"
  rm -f "$new"
  echo "wsl.conf: appendWindowsPath=false set (the old file is kept beside it)"
  restart=yes
fi

echo
echo "installed: $(python3 --version), gh $(gh --version | head -n 1 | cut -d' ' -f3), node $(node --version), postgresql-client $(dpkg-query -W -f='${Version}' postgresql-client), $(rclone version | head -n 1)"
if [ "$restart" = yes ]; then
  cat <<'EOF'

NOT DONE HERE: restart the distribution so that appendWindowsPath=false takes effect. From Windows, while no DAG
run is in progress (http://localhost:8080) and no WSL timer is due (01:45, 02:00, 02:50, 03:15):

    wsl --terminate Ubuntu-24.04

Never `wsl --shutdown`: it also stops Docker Desktop's distribution, and with it both databases. --terminate stops
this distribution alone. What stops with it, and how each comes back:
  - the systemd user timers (pgdt-liveness-ping-wsl and the four backup twins): start the distribution again, from
    Windows, and systemd starts them with it:
        wsl -d Ubuntu-24.04 --cd ~ -- systemctl --user list-timers 'pgdt-*'
    A backup missed while it was down starts then (Persistent=true); the host liveness check t0 alarms only if the
    distribution stays down past its period and grace (RUNBOOK, "The outside dead-man switch").
  - docker from Ubuntu: Docker Desktop reattaches its WSL integration when the distribution starts; check
        docker version      (no Server: RUNBOOK, "When Docker will not start")
  - every open Ubuntu shell and every Claude session running in the distribution: open them again.
EOF
fi
echo
echo "next, as the personal Linux user, with PGDT_APP_KEY set: install_linux_env.sh --dev (RUNBOOK, \"Development environment (WSL)\")"
