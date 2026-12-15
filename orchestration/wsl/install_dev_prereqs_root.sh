#!/usr/bin/env bash
# The root part of the WSL host, for the project lead to run (RUNBOOK, "Development environment (WSL)"). No agent runs it.
#
#   wsl -d Ubuntu-24.04 --cd ~ -- sudo bash <the Windows checkout, as WSL sees it>/orchestration/wsl/install_dev_prereqs_root.sh
#
# The development prerequisites, once; install_linux_env.sh --dev follows it, as the Linux user, with no sudo.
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
set -euo pipefail

[ "$#" -eq 0 ] || { echo "usage: install_dev_prereqs_root.sh (it takes no option)" >&2; exit 2; }
if [ "$(id -u)" != 0 ]; then echo "run this with sudo: it installs packages and edits /etc/wsl.conf" >&2; exit 1; fi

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

NOT DONE HERE: restart the distribution so that appendWindowsPath=false takes effect. From Windows:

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
