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
# --service-account: the runtime's own Linux account (the ruling of 2026-12-01, option B with isolation; migration step A4), made for
# Airflow, MLflow and the WSL timers, which have since moved to ESI (decision 0070) or retired (#744). Each step looks first, changes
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
#   the clone   as pgdt, with PGDT_HOME=/var/lib/pgdt: install_linux_env.sh clones this checkout into ~pgdt/repo (once; sync_clone.sh
#               keeps it at main from then on) and brings its .venv and dbt/.venv to their locks; then install_airflow.sh into
#               ~pgdt/airflow-pgdt, once.
# It installs no systemd unit file, and starts and enables nothing. --dry-run prints each change as `+ command` and makes none.
# PGDT_HOST_ROOT, for the tests' dry run only (a real run refuses it): every file and folder this script looks at (the folders, the host
# env file, the Docker socket) is looked at under that folder instead of /, so the dry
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
$SVC_HOME/.config/pgdt/secrets (migration step A5).
Nothing here installed, started or enabled a unit.
EOF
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
RCLONE_VERSION=1.76.1
case "$(dpkg --print-architecture)" in
  amd64) rclone_deb=rclone-v$RCLONE_VERSION-linux-amd64.deb; rclone_sum=4518e2fe43af85d241153f03e85e0fc16f52d89c07425fc500cfa23b8b59d108 ;;
  arm64) rclone_deb=rclone-v$RCLONE_VERSION-linux-arm64.deb; rclone_sum=9265560cfed1f2aad3f1db645cc807df1d635e7d0db276343f1f5d3dd94b9163 ;;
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
run is in progress (http://localhost:8080):

    wsl --terminate Ubuntu-24.04

Never `wsl --shutdown`: it also stops Docker Desktop's distribution, and with it both databases. --terminate stops
this distribution alone. What stops with it, and how each comes back:
  - docker from Ubuntu: Docker Desktop reattaches its WSL integration when the distribution starts; check
        docker version      (no Server: RUNBOOK, "When Docker will not start")
  - every open Ubuntu shell and every Claude session running in the distribution: open them again.
EOF
fi
echo
echo "next, as the personal Linux user, with PGDT_APP_KEY set: install_linux_env.sh --dev (RUNBOOK, \"Development environment (WSL)\")"
