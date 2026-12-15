#!/usr/bin/env bash
# The user-space host: a Linux account with no sudo, such as the account on the shared university server (RUNBOOK, "A user-space host
# (no sudo)"), set up as code.
#
#   bash ~/pgdt/repo/orchestration/host/install_user_env.sh                  # install what is missing, fix what differs, then a summary
#   bash ~/pgdt/repo/orchestration/host/install_user_env.sh --check          # report only: changes nothing; exit 1 when anything differs
#   bash ~/pgdt/repo/orchestration/host/install_user_env.sh --disk-budget    # what the timer pgdt-disk-budget runs
#   bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role svc [--check]   # the same, for the data platform account pgdt-svc
#   bash ~/pgdt/repo/orchestration/host/install_user_env.sh --role prd [--check]   # the same, for the production account pgdt-prd
#
# --role: which account of the host this is, and so which units and tools it gets (ROLE_UNITS, ROLE_TIMERS; governance/host_tasks.py
# HOST_ROLES). `user`, the default, is the account where the agent sandbox, the runner pool, staging and the development database run:
# conf/deploy/host_tasks.yaml user_host_timers and user_host_services, the kernel modules and the devcontainer CLI. `svc` is the service
# account pgdt-svc (to-do E13: the warehouse, Airflow and the nightly backups): user_host_timers, svc_host_timers and svc_host_services, and
# 7-Zip (7zz) and rclone for the backups and the off-site copy instead of the modules and the devcontainer CLI. `prd` is the production
# account pgdt-prd (to-do E21b, RUNBOOK "Production on ESI": the members' site and its backups): user_host_timers, prd_host_timers and
# prd_host_services, and the same two backup tools as svc (backup_tools, one step for both roles).
#
# A script of its own, not a mode of orchestration/wsl/install_linux_env.sh: that one builds a checkout's environments and leaves the host's
# prerequisites to its root half (install_dev_prereqs_root.sh, with sudo). Here there is no root half; this script is that half done in user
# space, and it builds no checkout environment.
#
# Each step looks first and changes only what differs, so a second run changes nothing:
#   1. verifies, never installs, what needs an administrator: subordinate ids for rootless Docker, linger (the account's systemd runs with
#      no one logged in) and, for the role user, the kernel modules ip_set and xt_set (the agent sandbox's egress allowlist). A missing one prints the exact
#      command to forward to an administrator, and the run ends with exit 1. It also checks that rootless Docker answers (`docker info`).
#   2. installs the user-space tools of the table below, each checked against its pinned checksum before it is put in place: the buildx
#      plugin (~/.docker/cli-plugins/docker-buildx); uv into ~/.local/bin when there is none (one of another version is left as it is);
#      for the role user, the devcontainer CLI, unpacked into ~/.local/lib/pgdt/devcontainers-cli and started by ~/.local/bin/devcontainer
#      with nvm's Node, which a non-interactive shell does not have on PATH; sops and age (age, age-keygen) into ~/.local/bin, for the
#      units' secrets; for the roles svc and prd, 7zz (7-Zip's own Linux build: the backups' encryption) and rclone (unpacked from its release's
#      .deb with dpkg-deb, which needs no root) into ~/.local/bin, where the units find them on PATH, and restic (the small stores' backups,
#      decision 0071: its release's .bz2, decompressed with bzip2) into ~/.local/bin, once its pin is filled in; for the role svc, Flyway's command-line
#      tool (Community, Linux x64 with its own Java), unpacked into ~/.local/opt/flyway-<version> and started by ~/.local/bin/flyway, for
#      the release's migration step (governance/host_tasks.py migrate); for the role svc, psql 16 with its own libpq (the PostgreSQL project's
#      Ubuntu .deb files, unpacked with dpkg-deb) into ~/.local/opt/psql-<version> and started by ~/.local/bin/psql, for the DSN route of
#      dt/db/client.py (DT_DSN: the production estimate as pgdt_engine); and for the role svc, Prometheus, otelcol-contrib and Grafana OSS
#      (decision 0058), each release archive unpacked into ~/.local/lib/pgdt/<name>, where the units of the metrics store run them.
#      Once the account has an age key (~/.config/sops/age/keys.txt, mode 0600, made by the Lead on the host, never by this script),
#      the sops creation rule ~/.config/pgdt/.sops.yaml: a file named *.sops.env is encrypted to that key's public recipient.
#   3. PATH for non-interactive shells: ~/bin and ~/.local/bin, in ~/.config/environment.d/50-pgdt-path.conf (the account's systemd and
#      its units) and in a marked block at the top of ~/.bashrc, above Ubuntu's return for a shell that is not interactive, so that
#      `ssh host command` has it too. The block is added once and replaced in place when its text changes.
#   4. the home layout ~/pgdt/{repo,setup,logs} and its retention: setup and logs by age (SETUP_AGE, LOGS_AGE) in
#      ~/.config/user-tmpfiles.d/pgdt.conf, which systemd's own user timer systemd-tmpfiles-clean.timer applies daily. repo is the git
#      clone of this repository (never made here) and has no age; its origin and pinned release tag are printed, and an origin that is
#      not GitHub's is a `not done` line with the git remote set-url command (governance/host_tasks.py checkout --target clone); Docker's data root has the hygiene timer. The role svc, whose
#      pgdt-airflow.service starts start_airflow.sh, adds ~/airflow-pgdt/logs (AIRFLOW_LOGS_AGE): files by age, the folder kept; and the landing
#      folder ~/pgdt/landing/check_results (LANDING_AGE), where its DAGs leave check-result rows for pgdt-prd, the same way.
#   5. the units of the role: for user, the timers of conf/deploy/host_tasks.yaml user_host_timers, Docker hygiene and the disk budget, and
#      the services of its user_host_services, the runner pool's scaler, the three staging units, its agent collector and the dev database; for svc,
#      the same two timers, the timers of svc_host_timers (the backups, the off-site copy and its check, the restore drill, the restic backup, check and drill, the alerting dead-man) and the services of
#      svc_host_services (pgdt-db, the warehouse of record, pgdt-airflow-db, pgdt-airflow, the three MLflow units, and the metrics store's
#      pgdt-prometheus, pgdt-otelcol, pgdt-grafana, the alert units and pgdt-blackbox, the deploy runner pgdt-svc-runner of decision 0073); for prd, the same two timers,
#      the timers of prd_host_timers (the Keycloak, publication and off-site backups, the check results, the restore drill, the two restic backups and the restic check) and the services of
#      prd_host_services (the three production units, the agent collector and the two Keycloak units). Each unit's text from
#      governance/host_tasks.py render, written into ~/.config/systemd/user, then each timer the file declares enabled is enabled
#      (ROLE_TIMERS: of svc_host_timers the three backups; the restore drill, the three restic timers and the dead-man are written disabled; of prd_host_timers the three backups and
#      the check results; the restore drill and the three restic timers are written disabled). A service is written and never enabled here: RUNBOOK does it,
#      in "Runner pool on ESI", "Staging on ESI", "Development database on ESI", "Warehouse of record on ESI", "The data platform on
#      ESI", "Observability on ESI (decision 0058)" and "Production on ESI".
# A file it replaces is kept beside it first as <file>.before_<UTC stamp>.
#
# --disk-budget: du of ~/pgdt and of the Docker data root (`docker info`, else ~/.local/share/docker; du runs in rootless Docker's user
# namespace, where it reads the containers' files), against PGDT_DISK_BUDGET_GB (default BUDGET_GB, in GB of 10^9 bytes). Over the budget
# it prints the sizes and exits 1, so the unit is failed and `systemctl --user --failed` shows it.
#
# PGDT_HOST_ROOT, for the tests' --check only (a run that changes anything refuses it): the host's own files this script reads (/etc/subuid,
# /etc/subgid, systemd's linger folder, /sys/module) are read under that folder instead of /. HOME is the account's; the tests give a
# temporary one. PGDT_PYTHON: the Python that runs governance/host_tasks.py; else this checkout's .venv, else uv with the lock's PyYAML.
set -euo pipefail

# ---- the pinned tools: one row each, the version, the file, its checksum and where that checksum is published. A new pin changes the row whole.
BUILDX_VERSION=0.39.1
BUILDX_URL=https://github.com/docker/buildx/releases/download/v$BUILDX_VERSION/buildx-v$BUILDX_VERSION.linux-amd64
BUILDX_SHA256=903090816da68f8bc1a2ff5346dd163a5adacfce4548d003c75df42cd47a9bf4   # the release's checksums.txt, its line for buildx-v0.39.1.linux-amd64
UV_VERSION=0.12.13                                                                 # the same as orchestration/wsl/install_linux_env.sh (a test holds them equal)
UV_URL=https://github.com/astral-sh/uv/releases/download/$UV_VERSION/uv-x86_64-unknown-linux-gnu.tar.gz
UV_SHA256=745765a3b6e360ad76743599ae5c42e9278c7edf8bbff9fc76d05bf2623a04dd       # the release's uv-x86_64-unknown-linux-gnu.tar.gz.sha256
DEVCONTAINER_CLI_VERSION=0.91.0                                                    # @devcontainers/cli: no dependencies, engines.node >=20.0.0
DEVCONTAINER_CLI_URL=https://registry.npmjs.org/@devcontainers/cli/-/cli-$DEVCONTAINER_CLI_VERSION.tgz
DEVCONTAINER_CLI_SHA512=2abaefab0a4e0ef11a9098685f079a024a0c1b7f8d66295ba13e1ee124137fa7715572de8b22c32aea6712d50c6957b51495c73b86267bb4d38eac6c9123ae72   # npm's dist.integrity of 0.91.0 (sha512-KrrvqwpO...), as hex
NODE_MIN_MAJOR=20                                                                  # the devcontainer CLI's engines.node
SOPS_VERSION=3.13.3                                                                # getsops/sops; it reads age's post-quantum keys since 3.12.0
SOPS_URL=https://github.com/getsops/sops/releases/download/v$SOPS_VERSION/sops-v$SOPS_VERSION.linux.amd64
SOPS_SHA256=e5bec3346a873ae91d871550f3e698c1aad962aff462a080e40f25fde17fef6b       # the release's sops-v3.13.3.checksums.txt, its line for sops-v3.13.3.linux.amd64
AGE_VERSION=1.4.0                                                                  # FiloSottile/age: age and age-keygen, whose new keys are post-quantum by default
AGE_URL=https://github.com/FiloSottile/age/releases/download/v$AGE_VERSION/age-v$AGE_VERSION-linux-amd64.tar.gz
AGE_SHA256=63d2f666efd5456eff86c956449ecb322f2b6eb6c5a5af4714ebb318650867cd        # the release page's sha256 digest of age-v1.4.0-linux-amd64.tar.gz (no checksums file is published)
RCLONE_VERSION=1.76.1                                                              # the same as orchestration/wsl/install_dev_prereqs_root.sh (a test holds them equal); 1.76 or later for OneDrive for Business and SharePoint from 2027-04-01
RCLONE_URL=https://downloads.rclone.org/v$RCLONE_VERSION/rclone-v$RCLONE_VERSION-linux-amd64.deb
RCLONE_SHA256=4518e2fe43af85d241153f03e85e0fc16f52d89c07425fc500cfa23b8b59d108     # the release's SHA256SUMS, its line for rclone-v1.76.1-linux-amd64.deb (install_dev_prereqs_root.sh's pin)
SEVEN_ZIP_VERSION=26.06                                                            # ip7z/7zip, 7-Zip's own releases; `7zz` prints "7-Zip (z) 26.06 (x64)"
SEVEN_ZIP_URL=https://github.com/ip7z/7zip/releases/download/$SEVEN_ZIP_VERSION/7z${SEVEN_ZIP_VERSION//./}-linux-x64.tar.xz
SEVEN_ZIP_SHA256=2b539cf067b2ad48e1baa5093dbaa8818b73542d1222a0ffde9dc5f2922ea62e  # the digest GitHub publishes for the release asset 7z2606-linux-x64.tar.xz (1,575,552 bytes)
# restic (BSD-2-Clause; decision 0071): the release's bzip2-compressed binary. Its pin is the Lead's, read from the release's SHA256SUMS
# (issue #530, Pins). While a value is empty, backup_tools installs no restic and names it in `not done`.
RESTIC_VERSION=0.20.0
RESTIC_URL=https://github.com/restic/restic/releases/download/v$RESTIC_VERSION/restic_${RESTIC_VERSION}_linux_amd64.bz2
RESTIC_SHA256=0ccd9fa7885074a24603b051e01bf9bd8b5e45d6a1791e9d9887e9e9372107f7  # restic_0.20.0_linux_amd64.bz2 in https://github.com/restic/restic/releases/download/v0.20.0/SHA256SUMS
FLYWAY_VERSION=13.13.0                                                             # Flyway Community (Apache-2.0); the Linux x64 archive bundles its own Java runtime
FLYWAY_URL=https://github.com/flyway/flyway/releases/download/flyway-$FLYWAY_VERSION/flyway-commandline-$FLYWAY_VERSION-linux-x64.tar.gz
FLYWAY_SHA256=f803cf630f721446877b0b8ad5cd15742cbc856560f8ec96e415abc3be53d97e     # the digest GitHub shows for the asset flyway-commandline-13.13.0-linux-x64.tar.gz of the release flyway-13.13.0
# psql (the role svc): PostgreSQL 16's client, the warehouse's major, and libpq of the same build. The PostgreSQL project publishes no
# relocatable Linux tarball of psql 16, so these are its own apt builds (PGDG) for ESI's Ubuntu 22.04 (jammy), from apt-archive, which keeps
# every version; each sha256 is that file's line in the archive's Packages index (the live jammy-pgdg indexes state the same digests).
PSQL_VERSION=16.16-1.pgdg22.04+1                                                   # the Debian version of both .deb files: psql 16.16
PSQL_URL=https://apt-archive.postgresql.org/pub/repos/apt/pool/main/p/postgresql-16/postgresql-client-16_${PSQL_VERSION}_amd64.deb
PSQL_SHA256=e6693dd6e7542ed98e36989081d97d32d3e791f66c8c0ca8a8801c0d4047afe2       # postgresql-client-16_16.16-1.pgdg22.04+1_amd64.deb in https://apt-archive.postgresql.org/pub/repos/apt/dists/jammy-pgdg-archive/main/binary-amd64/Packages
LIBPQ_URL=https://apt-archive.postgresql.org/pub/repos/apt/pool/16/p/postgresql-16/libpq5_${PSQL_VERSION}_amd64.deb
LIBPQ_SHA256=b8e95acfb52edc7cdd8c6e8738f4cb15ba5a6b6af2fd4e485af8ca5c6671c27e      # libpq5_16.16-1.pgdg22.04+1_amd64.deb in https://apt-archive.postgresql.org/pub/repos/apt/dists/jammy-pgdg-archive/main/binary-amd64/Packages
# Prometheus, otelcol-contrib and Grafana OSS (the role svc, decision 0058): each pin is the newest stable release on the day it is set, its sha256
# copied from that release's own published checksums file. Grafana's asset name carries the release's build number.
PROMETHEUS_VERSION=3.16.0                                                                # prometheus/prometheus, a v3 release
PROMETHEUS_URL=https://github.com/prometheus/prometheus/releases/download/v$PROMETHEUS_VERSION/prometheus-$PROMETHEUS_VERSION.linux-amd64.tar.gz
PROMETHEUS_SHA256=68727009472a2c02e1ff7f062fd5b3e637285bffc8fc2d340c76fb449d6e0f34  # prometheus-3.16.0.linux-amd64.tar.gz in https://github.com/prometheus/prometheus/releases/download/v3.16.0/sha256sums.txt
OTELCOL_VERSION=0.166.0                                                                   # open-telemetry/opentelemetry-collector-releases, the contrib distribution
OTELCOL_URL=https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v$OTELCOL_VERSION/otelcol-contrib_${OTELCOL_VERSION}_linux_amd64.tar.gz
OTELCOL_SHA256=928cb39c115d428c53211818b7e33cd8b26810b8896dc74e0bd13b8d1457c391  # otelcol-contrib_0.166.0_linux_amd64.tar.gz in https://github.com/open-telemetry/opentelemetry-collector-releases/releases/download/v0.166.0/otelcol-contrib_0.166.0_linux_amd64.tar.gz.sha256
GRAFANA_VERSION=13.4.0                                                                   # grafana/grafana, the OSS edition (AGPL-3.0)
GRAFANA_URL=https://dl.grafana.com/grafana/release/$GRAFANA_VERSION/grafana_${GRAFANA_VERSION}_47910217634_linux_amd64.tar.gz
GRAFANA_SHA256=536489fe267a1679697abd4b389223e0ed3a58a94837590ca4cf422ffe8c8d23  # https://dl.grafana.com/grafana/release/13.4.0/grafana_13.4.0_47910217634_linux_amd64.tar.gz.sha256

BUDGET_GB=500                     # the disk budget's default; the unit pgdt-disk-budget.service sets the same (a test holds them equal)
SETUP_AGE=14d                     # ~/pgdt/setup, a scratch area
LOGS_AGE=30d                      # ~/pgdt/logs
AIRFLOW_LOGS_AGE=30d              # ~/airflow-pgdt/logs, the role svc's: Airflow's task logs
LANDING_AGE=35d                   # ~/pgdt/landing/check_results, the role svc's: the check-result rows pgdt-prd loads (PGDT_CHECK_LANDING_DIR)
# Each role's units in host_tasks.yaml's order (host_tasks.py user_host_units), and the timers of them it enables (enabled_host_timers);
# a test holds both to the file.
declare -A ROLE_UNITS=(
  [user]="pgdt-docker-hygiene.service pgdt-docker-hygiene.timer pgdt-disk-budget.service pgdt-disk-budget.timer pgdt-runner-scaler.service pgdt-stg-pubdb.service pgdt-stg-api.service pgdt-stg-web.service pgdt-stg-otelcol.service pgdt-dev-db.service"
  [svc]="pgdt-docker-hygiene.service pgdt-docker-hygiene.timer pgdt-disk-budget.service pgdt-disk-budget.timer pgdt-warehouse-backup.service pgdt-warehouse-backup.timer pgdt-airflow-db-backup.service pgdt-airflow-db-backup.timer pgdt-offsite-backup.service pgdt-offsite-backup.timer pgdt-warehouse-pitr-full.service pgdt-warehouse-pitr-full.timer pgdt-warehouse-pitr-diff.service pgdt-warehouse-pitr-diff.timer pgdt-warehouse-pitr-incr.service pgdt-warehouse-pitr-incr.timer pgdt-warehouse-pitr-check.service pgdt-warehouse-pitr-check.timer pgdt-restore-drill.service pgdt-restore-drill.timer pgdt-airflow-db-restic.service pgdt-airflow-db-restic.timer pgdt-restic-check.service pgdt-restic-check.timer pgdt-airflow-restic-drill.service pgdt-airflow-restic-drill.timer pgdt-offsite-check.service pgdt-offsite-check.timer pgdt-alerting-deadman.service pgdt-alerting-deadman.timer pgdt-db.service pgdt-airflow-db.service pgdt-airflow.service pgdt-mlflow-db.service pgdt-mlflow.service pgdt-mlflow-proxy.service pgdt-prometheus.service pgdt-otelcol.service pgdt-grafana.service pgdt-alert-github.service pgdt-alertmanager.service pgdt-blackbox.service pgdt-svc-runner.service"
  [prd]="pgdt-docker-hygiene.service pgdt-docker-hygiene.timer pgdt-disk-budget.service pgdt-disk-budget.timer pgdt-prd-keycloak-backup.service pgdt-prd-keycloak-backup.timer pgdt-prd-pub-backup.service pgdt-prd-pub-backup.timer pgdt-prd-offsite-backup.service pgdt-prd-offsite-backup.timer pgdt-prd-check-results.service pgdt-prd-check-results.timer pgdt-prd-restore-drill.service pgdt-prd-restore-drill.timer pgdt-prd-offsite-drill.service pgdt-prd-offsite-drill.timer pgdt-prd-quarantine-expiry.service pgdt-prd-quarantine-expiry.timer pgdt-prd-keycloak-restic.service pgdt-prd-keycloak-restic.timer pgdt-prd-pub-restic.service pgdt-prd-pub-restic.timer pgdt-prd-restic-check.service pgdt-prd-restic-check.timer pgdt-prd-pubdb.service pgdt-prd-api.service pgdt-prd-web.service pgdt-prd-otelcol.service pgdt-prd-kcdb.service pgdt-prd-keycloak.service"
)
declare -A ROLE_TIMERS=(
  [user]="pgdt-docker-hygiene.timer pgdt-disk-budget.timer"
  [svc]="pgdt-docker-hygiene.timer pgdt-disk-budget.timer pgdt-warehouse-backup.timer pgdt-airflow-db-backup.timer pgdt-offsite-backup.timer"
  [prd]="pgdt-docker-hygiene.timer pgdt-disk-budget.timer pgdt-prd-keycloak-backup.timer pgdt-prd-pub-backup.timer pgdt-prd-offsite-backup.timer pgdt-prd-check-results.timer"
)
CLONE_ORIGIN=Zetrach-Solution/power-demand-digital-twin     # the one origin a clone of an ESI account has (host_tasks.py CLONE_ORIGIN_NAME; a test holds them equal)
MODULES="ip_set xt_set"          # .devcontainer/egress-allowlist.sh makes an ipset and matches it in iptables (the role user)

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$here/../.." && pwd)"
PGDT="$HOME/pgdt"
BIN="$HOME/bin"
LOCAL_BIN="$HOME/.local/bin"
DOCKER="$BIN/docker"
PLUGIN="$HOME/.docker/cli-plugins/docker-buildx"
CLI_DIR="$HOME/.local/lib/pgdt/devcontainers-cli"
CLI_WRAPPER="$LOCAL_BIN/devcontainer"
SOPS_BIN="$LOCAL_BIN/sops"
AGE_BIN="$LOCAL_BIN/age"
SEVEN_ZIP_BIN="$LOCAL_BIN/7zz"                    # db/archive_warehouse.py finds 7zz on PATH (the roles svc and prd)
RCLONE_BIN="$LOCAL_BIN/rclone"                    # db/archive_offsite.py runs the rclone on PATH (the roles svc and prd)
RESTIC_BIN="$LOCAL_BIN/restic"                    # conf/deploy/restic/profiles.yaml runs this one, by its path (the roles svc and prd)
FLYWAY_DIR="$HOME/.local/opt/flyway-$FLYWAY_VERSION"   # the unpacked archive (the role svc): one folder per version, this script's own
FLYWAY_BIN="$LOCAL_BIN/flyway"                    # its wrapper: db/flyway/migrate.py runs the flyway on PATH (host_tasks.py migrate)
PSQL_DIR="$HOME/.local/opt/psql-$PSQL_VERSION"    # the two unpacked .deb files (the role svc): one folder per version, this script's own
PSQL_BIN="$LOCAL_BIN/psql"                        # its wrapper: dt/db/client.py runs the psql on PATH when DT_DSN is set
AGE_KEY="$HOME/.config/sops/age/keys.txt"         # the account's age key: made by the Lead on the host (RUNBOOK, "Staging on ESI"), never here
SOPS_CONFIG="$HOME/.config/pgdt/.sops.yaml"       # the creation rule of ~/.config/pgdt/*.sops.env: this account's own recipient
UNIT_DIR="$HOME/.config/systemd/user"
ENV_FILE="$HOME/.config/environment.d/50-pgdt-path.conf"
TMPFILES="$HOME/.config/user-tmpfiles.d/pgdt.conf"
BASHRC="$HOME/.bashrc"
MARK="orchestration/host/install_user_env.sh"    # in every file this script writes, so it knows its own
BEGIN="# >>> pgdt PATH ($MARK): above the return for a shell that is not interactive, so \`ssh host command\` has it too"
END="# <<< pgdt PATH"
# The block's own lines are literal: $PATH and $HOME are the shell's when ~/.bashrc runs. Each directory is added only when absent.
BLOCK="$BEGIN
case \":\$PATH:\" in *\":\$HOME/.local/bin:\"*) ;; *) PATH=\"\$HOME/.local/bin:\$PATH\" ;; esac
case \":\$PATH:\" in *\":\$HOME/bin:\"*) ;; *) PATH=\"\$HOME/bin:\$PATH\" ;; esac
export PATH
$END"

mode=install
role=user                         # --role: user, svc or prd (ROLE_UNITS)
host=""
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
pending=0                         # the changes a --check run found to make
changed=no                        # whether put_file changed (or, under --check, would change) its file
work=""
uv_bin=""
admin=()                          # the commands to forward to an administrator
failed=()                         # what this run could not do in user space, and how to fix it
summary=()

run() {            # run <command...>: print it, then run it; under --check, count it instead
  echo "+ $*"
  if [ "$mode" = check ]; then pending=$((pending + 1)); else "$@"; fi
}

put_file() {       # put_file <file> <mode> <text>: the file holds exactly the text and a line end; the old file is kept beside it
  local want
  changed=no
  want="$(mktemp)"
  printf '%s\n' "$3" > "$want"
  if [ -f "$1" ] && cmp -s "$want" "$1"; then
    rm -f "$want"
    echo "ok: $1"
    return 0
  fi
  changed=yes
  if [ -e "$1" ]; then run cp -p "$1" "$1.before_$stamp"; fi
  run install -D -m "$2" "$want" "$1"
  rm -f "$want"
}

fetch() {          # fetch <url> <file> <sha256|sha512> <hex>: download, and refuse the file unless it has that checksum
  echo "+ download $1, then check its $3 against the pin"
  if [ "$mode" = check ]; then pending=$((pending + 1)); return 0; fi
  curl -fsSL --proto '=https' --tlsv1.2 --retry 2 -o "$2" "$1"
  if ! echo "$4  $2" | "${3}sum" --check --quiet --strict -; then
    echo "$(basename "$2"): its $3 is not the pinned one; nothing was installed" >&2
    exit 1
  fi
}

# ---- 1. what needs an administrator: verified, never installed

verify_admin() {
  local user missing="" m info modules
  user="$(id -un)"
  for m in subuid subgid; do
    if grep -q "^$user:" "$host/etc/$m" 2> /dev/null; then echo "ok: /etc/$m has a range for $user"; else missing="$missing $m"; fi
  done
  if [ -n "$missing" ]; then
    admin+=("sudo usermod --add-subuids <first>-<first+65535> --add-subgids <first>-<first+65535> $user   # a free range of 65536 ids, for rootless Docker (missing:$missing)")
  fi
  if [ -e "$host/var/lib/systemd/linger/$user" ]; then
    echo "ok: linger is on for $user"
  else
    admin+=("sudo loginctl enable-linger $user   # the account's systemd, and its timers, run with no one logged in")
  fi
  missing=""
  modules=""                                        # the agent sandbox's modules: the role user's only
  if [ "$role" = user ]; then modules="$MODULES"; fi
  for m in $modules; do
    if [ -d "$host/sys/module/$m" ]; then echo "ok: the kernel module $m is loaded"; else missing="$missing $m"; fi
  done
  if [ -n "$missing" ]; then
    admin+=("sudo modprobe -a$missing   # the agent sandbox's egress allowlist makes an ipset; then keep them across a restart:")
    admin+=("printf '%s\\n'$missing | sudo tee /etc/modules-load.d/pgdt-egress-allowlist.conf")
  fi
  # Rootless Docker itself is the account's own: a fault here is the account's to fix, not an administrator's.
  if [ ! -x "$DOCKER" ]; then
    failed+=("rootless Docker: no $DOCKER; dockerd-rootless-setuptool.sh install puts its binaries in ~/bin")
  elif info="$("$DOCKER" info --format '{{json .SecurityOptions}}' 2> /dev/null)"; then
    case "$info" in
      *name=rootless*) echo "ok: Docker answers as rootless Docker"; summary+=("docker:   rootless, $DOCKER") ;;
      *) failed+=("Docker answers, but not as rootless Docker ($DOCKER info names no rootless security option)") ;;
    esac
  else
    failed+=("rootless Docker does not answer: systemctl --user start docker.service, then systemctl --user status docker.service")
  fi
}

# ---- 2. the user-space tools

nvm_node() {       # the newest node of nvm (NVM_DIR, else ~/.nvm) when its major is NODE_MIN_MAJOR or later; nothing otherwise
  local dir="${NVM_DIR:-$HOME/.nvm}/versions/node" newest major
  [ -d "$dir" ] || return 0
  newest="$(ls -1 "$dir" | grep -E '^v[0-9]+\.[0-9]+\.[0-9]+$' | sort -V | tail -n 1 || true)"
  [ -n "$newest" ] && [ -x "$dir/$newest/bin/node" ] || return 0
  major="${newest#v}"
  major="${major%%.*}"
  if [ "$major" -ge "$NODE_MIN_MAJOR" ]; then echo "$dir/$newest/bin/node"; fi
}

install_tools() {
  local have node wrapper tool
  # buildx: the plugin is the pinned release file itself
  if [ -f "$PLUGIN" ] && [ "$(sha256sum "$PLUGIN" | cut -d' ' -f1)" = "$BUILDX_SHA256" ]; then
    echo "ok: buildx v$BUILDX_VERSION ($PLUGIN)"
  else
    if [ -e "$PLUGIN" ]; then echo "buildx: $PLUGIN is not the pinned v$BUILDX_VERSION; it is replaced"; fi
    fetch "$BUILDX_URL" "$work/docker-buildx" sha256 "$BUILDX_SHA256"
    if [ -e "$PLUGIN" ]; then run cp -p "$PLUGIN" "$PLUGIN.before_$stamp"; fi
    run install -D -m 755 "$work/docker-buildx" "$PLUGIN"
  fi
  summary+=("buildx:   v$BUILDX_VERSION, sha256 from the release's checksums.txt")

  # uv: installed only when there is none
  if [ -x "$LOCAL_BIN/uv" ]; then uv_bin="$LOCAL_BIN/uv"; else uv_bin="$(command -v uv || true)"; fi
  if [ -n "$uv_bin" ]; then
    have="$("$uv_bin" --version | cut -d' ' -f2)"
    if [ "$have" = "$UV_VERSION" ]; then
      echo "ok: uv $UV_VERSION ($uv_bin)"
      summary+=("uv:       $UV_VERSION, $uv_bin")
    else
      echo "uv: $uv_bin is $have, not $UV_VERSION; left as it is (this script installs uv only when there is none)"
      summary+=("uv:       $have at $uv_bin, left as it is; the pin is $UV_VERSION")
    fi
  else
    fetch "$UV_URL" "$work/uv.tar.gz" sha256 "$UV_SHA256"
    if [ "$mode" = install ]; then tar -xzf "$work/uv.tar.gz" -C "$work"; fi
    run install -D -m 755 "$work/uv-x86_64-unknown-linux-gnu/uv" "$LOCAL_BIN/uv"
    run install -D -m 755 "$work/uv-x86_64-unknown-linux-gnu/uvx" "$LOCAL_BIN/uvx"
    uv_bin="$LOCAL_BIN/uv"
    summary+=("uv:       $UV_VERSION, sha256 from the release's .sha256 file, $uv_bin")
  fi

  # sops: the release file itself, as buildx
  if [ -f "$SOPS_BIN" ] && [ "$(sha256sum "$SOPS_BIN" | cut -d' ' -f1)" = "$SOPS_SHA256" ]; then
    echo "ok: sops $SOPS_VERSION ($SOPS_BIN)"
  else
    if [ -e "$SOPS_BIN" ]; then echo "sops: $SOPS_BIN is not the pinned $SOPS_VERSION; it is replaced"; fi
    fetch "$SOPS_URL" "$work/sops" sha256 "$SOPS_SHA256"
    if [ -e "$SOPS_BIN" ]; then run cp -p "$SOPS_BIN" "$SOPS_BIN.before_$stamp"; fi
    run install -D -m 755 "$work/sops" "$SOPS_BIN"
  fi
  summary+=("sops:     $SOPS_VERSION, sha256 from the release's checksums.txt, $SOPS_BIN")

  # age: the archive is checked against the pin, then age and age-keygen are taken out of it
  have="$("$AGE_BIN" --version 2> /dev/null || true)"
  if [ "$have" = "v$AGE_VERSION" ] && [ -x "$LOCAL_BIN/age-keygen" ]; then
    echo "ok: age $AGE_VERSION ($AGE_BIN)"
  else
    fetch "$AGE_URL" "$work/age.tar.gz" sha256 "$AGE_SHA256"
    if [ "$mode" = install ]; then tar -xzf "$work/age.tar.gz" -C "$work"; fi
    for tool in age age-keygen; do
      if [ -e "$LOCAL_BIN/$tool" ]; then run cp -p "$LOCAL_BIN/$tool" "$LOCAL_BIN/$tool.before_$stamp"; fi
      run install -D -m 755 "$work/age/$tool" "$LOCAL_BIN/$tool"
    done
  fi
  summary+=("age:      $AGE_VERSION, sha256 of the release asset, $AGE_BIN and age-keygen")

  if [ "$role" = svc ]; then flyway_tool; fi                       # the account whose release migrates the warehouse it owns
  if [ "$role" = svc ]; then psql_tool; fi                         # the account that runs the production estimate over a DSN (DT_DSN)
  if [ "$role" = svc ]; then observability_tools; fi               # the account of the one metrics store (decision 0058)
  case "$role" in svc|prd) backup_tools; return 0 ;; esac         # the accounts that take backups; the devcontainer CLI is the role user's

  # the devcontainer CLI: the npm package unpacked (it has no dependencies), started by a wrapper that names nvm's Node
  node="$(nvm_node)"
  if [ -z "$node" ]; then
    failed+=("devcontainer CLI: nvm has no Node $NODE_MIN_MAJOR or later; in a login shell: nvm install 24, then run this again")
    return 0
  fi
  have="$(grep -m 1 -o '"version": *"[^"]*"' "$CLI_DIR/package.json" 2> /dev/null | sed 's/.*"\([^"]*\)"$/\1/' || true)"
  if [ "$have" = "$DEVCONTAINER_CLI_VERSION" ]; then
    echo "ok: @devcontainers/cli $DEVCONTAINER_CLI_VERSION ($CLI_DIR)"
  else
    fetch "$DEVCONTAINER_CLI_URL" "$work/devcontainers-cli.tgz" sha512 "$DEVCONTAINER_CLI_SHA512"
    if [ "$mode" = install ]; then mkdir -p "$work/cli" && tar -xzf "$work/devcontainers-cli.tgz" -C "$work/cli"; fi
    if [ -e "$CLI_DIR" ]; then run rm -rf "$CLI_DIR"; fi      # this script's own unpacked copy of another version, fetched again at will
    run mkdir -p "$(dirname "$CLI_DIR")"
    run mv "$work/cli/package" "$CLI_DIR"
  fi
  wrapper="#!/bin/sh
# Written by $MARK: @devcontainers/cli $DEVCONTAINER_CLI_VERSION on nvm's Node, which a non-interactive shell has not on PATH.
exec '$node' '$CLI_DIR/devcontainer.js' \"\$@\""
  if [ -e "$CLI_WRAPPER" ] && ! grep -qF "$MARK" "$CLI_WRAPPER"; then
    failed+=("devcontainer CLI: $CLI_WRAPPER is not this script's; move it aside, then run this again")
  else
    put_file "$CLI_WRAPPER" 755 "$wrapper"
  fi
  summary+=("devcontainer: @devcontainers/cli $DEVCONTAINER_CLI_VERSION, sha512 from npm's dist.integrity, on $node")
}

backup_tools() {  # the roles svc and prd: 7zz and rclone into ~/.local/bin, each checked against its pin before it is put in place
  local have
  # 7zz: 7-Zip's own Linux build; the archive is checked against the pin, then 7zz is taken out of it
  have="$("$SEVEN_ZIP_BIN" 2> /dev/null | grep -m 1 -o '7-Zip (z) [0-9.]*' || true)"
  if [ "$have" = "7-Zip (z) $SEVEN_ZIP_VERSION" ]; then
    echo "ok: 7zz $SEVEN_ZIP_VERSION ($SEVEN_ZIP_BIN)"
  else
    fetch "$SEVEN_ZIP_URL" "$work/7z.tar.xz" sha256 "$SEVEN_ZIP_SHA256"
    if [ "$mode" = install ]; then mkdir -p "$work/7z" && tar -xJf "$work/7z.tar.xz" -C "$work/7z"; fi
    if [ -e "$SEVEN_ZIP_BIN" ]; then run cp -p "$SEVEN_ZIP_BIN" "$SEVEN_ZIP_BIN.before_$stamp"; fi
    run install -D -m 755 "$work/7z/7zz" "$SEVEN_ZIP_BIN"
  fi
  summary+=("7zz:      $SEVEN_ZIP_VERSION, sha256 of the release asset, $SEVEN_ZIP_BIN")

  # rclone: the release's .deb checked against the pin, then unpacked as a user (dpkg-deb -x: no root, no package database)
  have="$("$RCLONE_BIN" version 2> /dev/null | head -n 1 || true)"
  if [ "$have" = "rclone v$RCLONE_VERSION" ]; then
    echo "ok: rclone $RCLONE_VERSION ($RCLONE_BIN)"
  else
    fetch "$RCLONE_URL" "$work/rclone.deb" sha256 "$RCLONE_SHA256"
    if ! command -v dpkg-deb > /dev/null; then
      failed+=("rclone: no dpkg-deb to unpack $(basename "$RCLONE_URL") with (it is Debian's and Ubuntu's own); nothing was installed")
    else
      if [ "$mode" = install ]; then dpkg-deb -x "$work/rclone.deb" "$work/rclone"; fi
      if [ -e "$RCLONE_BIN" ]; then run cp -p "$RCLONE_BIN" "$RCLONE_BIN.before_$stamp"; fi
      run install -D -m 755 "$work/rclone/usr/bin/rclone" "$RCLONE_BIN"
    fi
  fi
  summary+=("rclone:   $RCLONE_VERSION, sha256 from the release's SHA256SUMS, $RCLONE_BIN")

  # restic: the release's .bz2 checked against the pin, then decompressed into place; no pin, no restic
  if [ -z "$RESTIC_VERSION" ] || [ -z "$RESTIC_SHA256" ]; then
    failed+=("restic: no pin (RESTIC_VERSION and RESTIC_SHA256 are empty: the release's SHA256SUMS fills them in); nothing was installed")
    return 0
  fi
  have="$("$RESTIC_BIN" version 2> /dev/null | grep -m 1 -o '^restic [0-9.]*' || true)"
  if [ "$have" = "restic $RESTIC_VERSION" ]; then
    echo "ok: restic $RESTIC_VERSION ($RESTIC_BIN)"
  else
    fetch "$RESTIC_URL" "$work/restic.bz2" sha256 "$RESTIC_SHA256"
    if [ "$mode" = install ]; then bzip2 -dc "$work/restic.bz2" > "$work/restic"; fi
    if [ -e "$RESTIC_BIN" ]; then run cp -p "$RESTIC_BIN" "$RESTIC_BIN.before_$stamp"; fi
    run install -D -m 755 "$work/restic" "$RESTIC_BIN"
  fi
  summary+=("restic:   $RESTIC_VERSION, sha256 from the release's SHA256SUMS, $RESTIC_BIN")
}

flyway_tool() {   # the role svc: Flyway's archive, checked against its pin, unpacked into ~/.local/opt, started by a wrapper in ~/.local/bin
  local wrapper
  unpack_tool flyway "$FLYWAY_VERSION" "$FLYWAY_URL" "$FLYWAY_SHA256" "$FLYWAY_DIR" 1 flyway   # the archive's one top folder
  wrapper="#!/bin/sh
# Written by $MARK: Flyway $FLYWAY_VERSION Community, with Redgate's telemetry off.
REDGATE_DISABLE_TELEMETRY=true exec '$FLYWAY_DIR/flyway' \"\$@\""
  if [ -e "$FLYWAY_BIN" ] && ! grep -qF "$MARK" "$FLYWAY_BIN"; then
    failed+=("flyway: $FLYWAY_BIN is not this script's; move it aside, then run this again")
  else
    put_file "$FLYWAY_BIN" 755 "$wrapper"
  fi
}

psql_tool() {     # the role svc: psql and its libpq, two .deb files checked against their pins, unpacked into ~/.local/opt, started by a wrapper in ~/.local/bin
  local wrapper have major="${PSQL_VERSION%%.*}" release="${PSQL_VERSION%%-*}"
  local exe="$PSQL_DIR/usr/lib/postgresql/$major/bin/psql" libs="$PSQL_DIR/usr/lib/x86_64-linux-gnu"
  if [ -x "$exe" ] && [ "$(cat "$PSQL_DIR/.pgdt-sha256" 2> /dev/null)" = "$PSQL_SHA256 $LIBPQ_SHA256" ]; then
    echo "ok: psql $PSQL_VERSION ($PSQL_DIR)"
  elif ! command -v dpkg-deb > /dev/null; then
    failed+=("psql: no dpkg-deb to unpack $(basename "$PSQL_URL") with (it is Debian's and Ubuntu's own); nothing was installed")
    return 0
  else
    fetch "$PSQL_URL" "$work/psql.deb" sha256 "$PSQL_SHA256"
    fetch "$LIBPQ_URL" "$work/libpq.deb" sha256 "$LIBPQ_SHA256"
    if [ "$mode" = install ]; then                                     # dpkg-deb -x: the files only, no root, no package database
      dpkg-deb -x "$work/psql.deb" "$work/psql"
      dpkg-deb -x "$work/libpq.deb" "$work/psql"
      printf '%s\n' "$PSQL_SHA256 $LIBPQ_SHA256" > "$work/psql/.pgdt-sha256"   # the pins it was unpacked from: a second run with them changes nothing
    fi
    if [ -e "$PSQL_DIR" ]; then run rm -rf "$PSQL_DIR"; fi              # this script's own unpacked copy, left unfinished: fetched again
    run mkdir -p "$(dirname "$PSQL_DIR")"
    run mv "$work/psql" "$PSQL_DIR"
  fi
  # The build looks for libpq in the system's folder; the wrapper names its own, so the host's libpq (if any) is never the one loaded.
  wrapper="#!/bin/sh
# Written by $MARK: psql $PSQL_VERSION (the PostgreSQL project's build) with the libpq unpacked beside it.
LD_LIBRARY_PATH='$libs'\${LD_LIBRARY_PATH:+\":\$LD_LIBRARY_PATH\"}
export LD_LIBRARY_PATH
exec '$exe' \"\$@\""
  if [ -e "$PSQL_BIN" ] && ! grep -qF "$MARK" "$PSQL_BIN"; then
    failed+=("psql: $PSQL_BIN is not this script's; move it aside, then run this again")
    return 0
  fi
  put_file "$PSQL_BIN" 755 "$wrapper"
  if [ -x "$exe" ] && [ -x "$PSQL_BIN" ]; then                         # in place: it must start, with the host's own libraries
    have="$("$PSQL_BIN" --version 2> /dev/null || true)"
    case "$have" in
      "psql (PostgreSQL) $release"|"psql (PostgreSQL) $release "*) echo "ok: $PSQL_BIN says $have" ;;
      *) failed+=("psql: $PSQL_BIN does not start as psql $release (a library it needs is missing on this host? ldd $exe names it); the pin is built for Ubuntu 22.04") ;;
    esac
  fi
  summary+=("psql:     $PSQL_VERSION, sha256 from PGDG's Packages index, $PSQL_DIR with its libpq, started by $PSQL_BIN")
}

unpack_tool() {   # unpack_tool <name> <version> <url> <sha256> <folder> <strip> <binary>: a release archive checked against its pin, unpacked into <folder>
  local name="$1" version="$2" url="$3" sha="$4" dir="$5" strip="$6" binary="$7"
  if [ -z "$version" ] || [ -z "$sha" ]; then
    failed+=("$name: this script's table has no pinned version and sha256 for it yet, so nothing was installed (the pin is copied from the release's published checksums file)")
    return 0
  fi
  if [ -x "$dir/$binary" ] && [ "$(cat "$dir/.pgdt-sha256" 2> /dev/null)" = "$sha" ]; then
    echo "ok: $name $version ($dir)"
  else
    fetch "$url" "$work/$name.tar.gz" sha256 "$sha"
    if [ "$mode" = install ]; then
      mkdir -p "$work/$name" && tar -xzf "$work/$name.tar.gz" -C "$work/$name" --strip-components="$strip" --no-same-owner
      printf '%s\n' "$sha" > "$work/$name/.pgdt-sha256"                # the pin it was unpacked from: a second run with it changes nothing
    fi
    if [ -e "$dir" ]; then run rm -rf "$dir"; fi                         # this script's own unpacked copy of another pin: fetched again
    run mkdir -p "$(dirname "$dir")"
    run mv "$work/$name" "$dir"
  fi
  summary+=("$name: $version, its pinned sha256 (the table's source), $dir")
}

observability_tools() {   # the role svc (decision 0058): the native binaries the units pgdt-prometheus, pgdt-otelcol and pgdt-grafana run
  unpack_tool prometheus "$PROMETHEUS_VERSION" "$PROMETHEUS_URL" "$PROMETHEUS_SHA256" "$HOME/.local/lib/pgdt/prometheus" 1 prometheus    # one top folder
  unpack_tool otelcol-contrib "$OTELCOL_VERSION" "$OTELCOL_URL" "$OTELCOL_SHA256" "$HOME/.local/lib/pgdt/otelcol-contrib" 0 otelcol-contrib   # files at the top
  unpack_tool grafana "$GRAFANA_VERSION" "$GRAFANA_URL" "$GRAFANA_SHA256" "$HOME/.local/lib/pgdt/grafana" 1 bin/grafana    # one top folder
}

sops_rule() {     # the sops creation rule of ~/.config/pgdt/*.sops.env, to this account's own age recipient, once the account has a key
  local bits recipient
  if [ ! -f "$AGE_KEY" ]; then
    echo "note: no age key at $AGE_KEY; an account that serves staging gets one from the Lead (RUNBOOK, \"Staging on ESI\"), then this runs again"
    summary+=("secrets:  no age key at $AGE_KEY, so no sops rule; an account that serves no staging needs none")
    return 0
  fi
  bits="$(stat -c %a "$AGE_KEY")"
  if [ "$bits" != 600 ]; then
    failed+=("the age key $AGE_KEY has mode $bits; only this account may read it: chmod 600 $AGE_KEY")
    return 0
  fi
  if [ ! -x "$LOCAL_BIN/age-keygen" ]; then
    failed+=("the sops rule: no age-keygen to read the key's public recipient yet (a run without --check installs it)")
    return 0
  fi
  recipient="$("$LOCAL_BIN/age-keygen" -y "$AGE_KEY" | head -n 1)"         # the public recipient; the key itself is never read into this script
  case "$recipient" in
    age1*) ;;
    *) failed+=("age-keygen -y gave no age recipient for $AGE_KEY"); return 0 ;;
  esac
  put_file "$SOPS_CONFIG" 644 "# Written by $MARK from this account's age key: its public recipient (age-keygen -y), never the key.
# sops reads it when SOPS_CONFIG names it (RUNBOOK, \"Staging on ESI\"): a file named *.sops.env is encrypted to this account alone.
creation_rules:
  - path_regex: '(^|/)[^/]+\\.sops\\.env\$'
    age: $recipient"
  summary+=("secrets:  sops rule $SOPS_CONFIG: *.sops.env to this account's age key")
}

# ---- 3. PATH for non-interactive shells

fix_path() {
  local new
  put_file "$ENV_FILE" 644 "# Written by $MARK: ~/bin (rootless Docker) and ~/.local/bin (uv, devcontainer, claude) for this account's systemd and its units
PATH=$BIN:$LOCAL_BIN:\${PATH}"
  new="$(mktemp)"
  if [ -f "$BASHRC" ] && grep -qxF "$BEGIN" "$BASHRC"; then
    # the block is there: replaced in place, wherever it stands
    PGDT_BEGIN="$BEGIN" PGDT_END="$END" PGDT_BLOCK="$BLOCK" awk '
      $0 == ENVIRON["PGDT_BEGIN"] { print ENVIRON["PGDT_BLOCK"]; skip = 1; next }
      skip && $0 == ENVIRON["PGDT_END"] { skip = 0; next }
      !skip { print }
    ' "$BASHRC" > "$new"
  else
    { printf '%s\n' "$BLOCK"; if [ -f "$BASHRC" ]; then cat "$BASHRC"; fi; } > "$new"
  fi
  if [ -f "$BASHRC" ] && cmp -s "$new" "$BASHRC"; then
    echo "ok: $BASHRC sets PATH for non-interactive shells"
  elif [ -f "$BASHRC" ]; then
    run cp -p "$BASHRC" "$BASHRC.before_$stamp"
    run cp "$new" "$BASHRC"                                    # cp onto the file keeps its mode
  else
    run install -m 644 "$new" "$BASHRC"
  fi
  rm -f "$new"
  summary+=("PATH:     ~/bin and ~/.local/bin, in $ENV_FILE and at the top of $BASHRC")
}

# ---- 4. the home layout and its retention

fix_layout() {
  local d origin tmpfiles
  for d in "$PGDT" "$PGDT/setup" "$PGDT/logs"; do
    if [ -d "$d" ]; then echo "ok: $d"; else run mkdir -p "$d"; fi
  done
  if [ -d "$PGDT/repo/.git" ]; then
    echo "ok: $PGDT/repo is a git clone at $(git -C "$PGDT/repo" log -1 --format=%h 2> /dev/null || echo '?')"
    origin="$(git -C "$PGDT/repo" remote get-url origin 2> /dev/null || true)"
    echo "clone origin: ${origin:-none}; pinned tag: $(git -C "$PGDT/repo" describe --tags --exact-match HEAD 2> /dev/null || echo none)"
    if ! [[ "$origin" =~ github\.com[:/]$CLONE_ORIGIN(\.git)?/?$ ]]; then
      failed+=("$PGDT/repo's origin is not GitHub's, so no release tag can be fetched into it (RUNBOOK, \"The clone of an ESI account\"): git -C $PGDT/repo remote set-url origin git@github.com:$CLONE_ORIGIN.git")
    fi
  else
    origin="$(git -C "$REPO" remote get-url origin 2> /dev/null || echo '<origin>')"
    failed+=("$PGDT/repo is not a git clone; the timers run its copy of this script: git clone $origin $PGDT/repo")
  fi
  if [ "$REPO" != "$PGDT/repo" ]; then echo "note: this script runs from $REPO; the timers run the copy in $PGDT/repo"; fi
  tmpfiles="# Written by $MARK: the retention of ~/pgdt by age (tmpfiles.d(5)); systemd's user timer
# systemd-tmpfiles-clean.timer applies it daily. ~/pgdt/repo, a git clone, has no age; Docker's data root has pgdt-docker-hygiene.timer.
d %h/pgdt/setup - - - $SETUP_AGE
d %h/pgdt/logs - - - $LOGS_AGE"
  if [ "$role" = svc ]; then       # the account whose pgdt-airflow.service starts start_airflow.sh: Airflow writes one file per task try and removes none
    tmpfiles="$tmpfiles
e %h/airflow-pgdt/logs - - - $AIRFLOW_LOGS_AGE
e %h/pgdt/landing/check_results - - - $LANDING_AGE"   # the landing folder: files by age, the folder (made by hand, with its ACLs) kept
  fi
  put_file "$TMPFILES" 644 "$tmpfiles"
  # systemd ships it with WantedBy=timers.target and no link, so a user manager runs it only once it is enabled
  if systemctl --user is-enabled --quiet systemd-tmpfiles-clean.timer 2> /dev/null \
    && systemctl --user is-active --quiet systemd-tmpfiles-clean.timer 2> /dev/null; then
    echo "ok: systemd-tmpfiles-clean.timer is enabled and active"
  else
    run systemctl --user enable --now systemd-tmpfiles-clean.timer
  fi
  summary+=("layout:   $PGDT/{repo,setup,logs}; setup kept $SETUP_AGE, logs $LOGS_AGE (systemd-tmpfiles-clean.timer)")
}

# ---- 5. the user timers of conf/deploy/host_tasks.yaml user_host_timers, and the services of user_host_services (written, not enabled)

install_units() {
  local -a py=()
  local unit text reload=no pyyaml
  if [ -n "${PGDT_PYTHON:-}" ]; then
    py=("$PGDT_PYTHON")
  elif [ -x "$REPO/.venv/bin/python" ]; then
    py=("$REPO/.venv/bin/python")
  elif [ -n "$uv_bin" ] && [ -x "$uv_bin" ]; then
    pyyaml="$(sed -n 's/^pyyaml==\([0-9.]*\).*/\1/p' "$REPO/requirements_lock.txt")"
    py=("$uv_bin" run --no-project --quiet --python 3.12 --with "pyyaml==$pyyaml" -- python)
  else
    failed+=("the timers: no Python to read conf/deploy/host_tasks.yaml with yet (uv is installed by a run without --check)")
    return 0
  fi
  for unit in ${ROLE_UNITS[$role]}; do
    if ! text="$("${py[@]}" -I "$REPO/governance/host_tasks.py" render "$unit" | tr -d '\r')"; then
      echo "cannot render $unit from conf/deploy/host_tasks.yaml" >&2
      exit 1
    fi
    put_file "$UNIT_DIR/$unit" 644 "$text"
    if [ "$changed" = yes ]; then reload=yes; fi
  done
  if [ "$reload" = yes ]; then run systemctl --user daemon-reload; fi
  for unit in ${ROLE_TIMERS[$role]}; do                # the timers declared enabled; a timer declared disabled is written and left alone
    if systemctl --user is-enabled --quiet "$unit" 2> /dev/null && systemctl --user is-active --quiet "$unit" 2> /dev/null; then
      echo "ok: $unit is enabled and active"
    else
      run systemctl --user enable --now "$unit"
    fi
  done
  summary+=("timers:   pgdt-docker-hygiene.timer (unused images after 24 h, build cache 20 GB), pgdt-disk-budget.timer (${PGDT_DISK_BUDGET_GB:-$BUDGET_GB} GB by default)")
  if [ "$role" = svc ]; then
    summary+=("timers:   pgdt-warehouse-backup (02:00), pgdt-airflow-db-backup (03:15) and pgdt-offsite-backup (04:00) enabled; the four pgdt-warehouse-pitr timers and pgdt-restore-drill written, disabled until the Lead enables them (RUNBOOK, Point-in-time recovery of the warehouse); pgdt-airflow-db-restic (03:45), pgdt-restic-check (Sunday 05:00) and pgdt-airflow-restic-drill (the first Saturday 06:00) written, disabled until the Lead's first run by hand (RUNBOOK, restic for the small stores); pgdt-offsite-check (the second Saturday 06:00) written, disabled until the Lead's first run by hand (RUNBOOK, The off-site copy check of pgdt-svc); pgdt-alerting-deadman (every 5 minutes) written, disabled until its check's URL file is in place")
    summary+=("services: pgdt-db.service written, enabled by hand once record restore has made its container (RUNBOOK, Warehouse of record on ESI)")
    summary+=("services: pgdt-airflow-db and pgdt-airflow written, enabled by hand (RUNBOOK, The data platform on ESI); pgdt-mlflow-db, pgdt-mlflow and pgdt-mlflow-proxy written, enabled by hand (RUNBOOK, MLflow on ESI)")
    summary+=("services: pgdt-prometheus, pgdt-otelcol, pgdt-grafana and pgdt-blackbox written, enabled by hand (RUNBOOK, Observability on ESI (decision 0058))")
    return 0
  fi
  if [ "$role" = prd ]; then
    summary+=("timers:   pgdt-prd-keycloak-backup (01:45), pgdt-prd-pub-backup (02:50) and pgdt-prd-offsite-backup (04:00) enabled; pgdt-prd-restore-drill and pgdt-prd-offsite-drill written, disabled until the Lead's first run by hand; pgdt-prd-quarantine-expiry written, disabled until the Lead's first dry run; pgdt-prd-keycloak-restic (02:05), pgdt-prd-pub-restic (02:30) and pgdt-prd-restic-check (Sunday 05:00) written, disabled until the Lead's first run by hand (RUNBOOK, restic for the small stores; host_tasks.yaml prd_host_timers)")
    summary+=("services: pgdt-prd-pubdb, pgdt-prd-api, pgdt-prd-web, pgdt-prd-kcdb and pgdt-prd-keycloak written, enabled by hand (RUNBOOK, Production on ESI); pgdt-prd-otelcol too (RUNBOOK, Observability on ESI (decision 0058))")
    return 0
  fi
  summary+=("services: pgdt-runner-scaler.service written, enabled by hand (RUNBOOK, Runner pool on ESI)")
  summary+=("services: pgdt-stg-pubdb, pgdt-stg-api and pgdt-stg-web written, enabled by hand (RUNBOOK, Staging on ESI); pgdt-stg-otelcol too, on pgdt-stg alone (RUNBOOK, Observability on ESI (decision 0058))")
  summary+=("services: pgdt-dev-db.service written, enabled by hand (RUNBOOK, Development database on ESI)")
}

# ---- --disk-budget

du_bytes() {       # du_bytes <folder> [<command and arguments du runs under>...]: "<bytes> whole|partial", "- partial" when du gave no total
  local dir="$1" out rc=0
  shift
  if [ ! -e "$dir" ]; then echo "0 whole"; return 0; fi
  out="$("$@" du -sxB1 -- "$dir" 2> /dev/null)" || rc=$?
  out="${out%%[[:space:]]*}"
  echo "${out:--} $([ "$rc" = 0 ] && echo whole || echo partial)"
}

disk_budget() {
  local gb="${PGDT_DISK_BUDGET_GB:-$BUDGET_GB}" root pidfile pgdt_b pgdt_how docker_b docker_how total
  if ! [[ "$gb" =~ ^[0-9]+$ ]]; then echo "PGDT_DISK_BUDGET_GB is '$gb', not a whole number of GB" >&2; exit 2; fi
  root="$("$DOCKER" info --format '{{.DockerRootDir}}' 2> /dev/null || true)"
  root="${root:-$HOME/.local/share/docker}"
  read -r pgdt_b pgdt_how < <(du_bytes "$PGDT")
  docker_b=-
  pidfile="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}/docker.pid"
  if [ -r "$pidfile" ] && command -v nsenter > /dev/null; then
    # rootless Docker's user namespace, where this account is root and reads the files its containers own under subordinate ids
    read -r docker_b docker_how < <(du_bytes "$root" nsenter -U --preserve-credentials -t "$(cat "$pidfile")" --)
  fi
  if [ "$docker_b" = - ]; then read -r docker_b docker_how < <(du_bytes "$root"); fi
  if [ "$pgdt_b" = - ] || [ "$docker_b" = - ]; then echo "disk budget: du gave no total for $PGDT or $root" >&2; exit 1; fi
  total=$((pgdt_b + docker_b))
  gbs() { awk -v b="$1" 'BEGIN { printf "%.1f GB", b / 1e9 }'; }
  echo "disk budget: $PGDT $(gbs "$pgdt_b") ($pgdt_how), Docker data root $root $(gbs "$docker_b") ($docker_how), total $(gbs "$total") of $gb GB"
  if [ "$pgdt_how" = partial ] || [ "$docker_how" = partial ]; then
    echo "disk budget: du could not read every folder, so the total is at least the above"
  fi
  if [ "$total" -gt $((gb * 1000000000)) ]; then
    echo "OVER BUDGET: $(gbs "$total") is more than $gb GB; docker system df and du -sh ~/pgdt/* say where" >&2
    exit 1
  fi
}

main() {
  local usage="usage: install_user_env.sh [--role user|svc|prd] [--check | --disk-budget]" picked=""
  while [ "$#" -gt 0 ]; do
    case "$1" in
      --check|--disk-budget)
        if [ -n "$picked" ]; then echo "$usage" >&2; exit 2; fi
        picked="$1"
        if [ "$1" = --check ]; then mode=check; else mode=budget; fi ;;
      --role)
        case "${2:-}" in user|svc|prd) role="$2"; shift ;; *) echo "$usage" >&2; exit 2 ;; esac ;;
      *) echo "$usage" >&2; exit 2 ;;
    esac
    shift
  done
  host="${PGDT_HOST_ROOT:-}"
  if [ -n "$host" ] && [ "$mode" != check ]; then echo "PGDT_HOST_ROOT is for --check only" >&2; exit 2; fi
  if [ "$(id -u)" = 0 ]; then echo "run this as the account itself, not as root: it needs no sudo" >&2; exit 1; fi
  export XDG_RUNTIME_DIR="${XDG_RUNTIME_DIR:-/run/user/$(id -u)}"     # systemctl --user reaches the account's manager through it
  if [ "$mode" = budget ]; then disk_budget; exit 0; fi
  if [ "$(uname -m)" != x86_64 ]; then echo "this host is $(uname -m); the pinned files are for x86_64 (amd64)" >&2; exit 1; fi

  work="$(mktemp -d)"
  trap 'rm -rf "$work"' EXIT
  echo "== 1. what needs an administrator"
  verify_admin
  echo "== 2. tools"
  install_tools
  sops_rule
  echo "== 3. PATH"
  fix_path
  echo "== 4. layout and retention"
  fix_layout
  echo "== 5. units (role $role)"
  install_units

  echo
  echo "summary ($mode, role $role):"
  printf '  %s\n' "${summary[@]}"
  local status=0
  if [ "${#admin[@]}" -gt 0 ]; then
    echo "an administrator must run, once (this account has no sudo):"
    printf '    %s\n' "${admin[@]}"
    status=1
  fi
  if [ "${#failed[@]}" -gt 0 ]; then
    echo "not done:"
    printf '  - %s\n' "${failed[@]}"
    status=1
  fi
  if [ "$mode" = check ]; then
    if [ "$pending" -gt 0 ]; then echo "--check: $pending change(s) to make; run without --check to make them"; status=1; else echo "--check: nothing to change"; fi
  fi
  exit "$status"
}

# Sourced (the tests), it only defines; run, it runs.
if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
