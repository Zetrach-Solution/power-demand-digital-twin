#!/usr/bin/env bash
# Install Airflow for PGDT into a venv in the Linux user's home (IWA-120).
#
#   wsl -d Ubuntu-24.04 --cd ~ -- bash <a checkout>/orchestration/wsl/install_airflow.sh
#
# No sudo, no service, nothing outside $AIRFLOW_HOME. The version is pinned by the
# official constraints file for this Python, so a reinstall gets the same packages.
# The exact versions installed are written to $AIRFLOW_HOME/installed-versions.txt.
# Safe to run again: it reuses the venv and reinstalls the pinned set.
#
# The venv is python3's own (python3 -m venv) when python3 is 3.12 and has its venv module. Otherwise, as on the data platform account
# pgdt-svc of the ESI server (python3 3.10, no sudo to add python3.12-venv), it is uv's: the uv on PATH (install_user_env.sh puts it in
# ~/.local/bin) makes it with `uv venv --seed --python 3.12`, on a Python 3.12 it finds or fetches, with pip seeded for the steps below.
# With neither, the run stops and says what is missing.
set -euo pipefail

AIRFLOW_VERSION=3.3.1
PYTHON_VERSION=3.12

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/airflow_env.sh"

if [ "$(id -u)" = 0 ]; then
  echo "run this as the Linux user, not as root: Airflow belongs in the user's home" >&2
  exit 1
fi
case "$AIRFLOW_HOME" in
  /mnt/*) echo "AIRFLOW_HOME=$AIRFLOW_HOME is on a Windows drive; keep it in the Linux home" >&2; exit 1 ;;
esac
# Who makes the venv: python3 itself when it is 3.12 with its venv module, else the uv on PATH (never a Windows one under /mnt/).
have="$(python3 -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")' 2>/dev/null || echo none)"
maker=python3
if [ "$have" != "$PYTHON_VERSION" ] || ! python3 -c 'import ensurepip' 2>/dev/null; then
  uv_bin="$(command -v uv || true)"
  case "$uv_bin" in /mnt/*) uv_bin="" ;; esac
  if [ -z "$uv_bin" ]; then
    echo "python3 is $have, or cannot make a venv (Ubuntu's python${PYTHON_VERSION}-venv package is missing), and no uv is on PATH." >&2
    echo "The constraints file pinned here is for $PYTHON_VERSION. Put uv on PATH (install_user_env.sh does, with no sudo), or ask the" >&2
    echo "project lead for python${PYTHON_VERSION}-venv, which needs sudo." >&2
    exit 1
  fi
  maker=uv
fi

mkdir -p "$AIRFLOW_HOME"
if [ ! -x "$AIRFLOW_HOME/venv/bin/python" ]; then
  if [ "$maker" = python3 ]; then
    python3 -m venv "$AIRFLOW_HOME/venv"
  else
    echo "python3 is $have or has no venv module; $uv_bin makes the venv on Python $PYTHON_VERSION, with pip"
    "$uv_bin" venv --seed --python "$PYTHON_VERSION" "$AIRFLOW_HOME/venv"
  fi
fi
venv_version="$("$AIRFLOW_HOME/venv/bin/python" -c 'import sys; print(f"{sys.version_info[0]}.{sys.version_info[1]}")')"
if [ "$venv_version" != "$PYTHON_VERSION" ]; then
  echo "$AIRFLOW_HOME/venv is Python $venv_version; the constraints file pinned here is for $PYTHON_VERSION. Move it aside and run this again" >&2
  exit 1
fi
pip="$AIRFLOW_HOME/venv/bin/pip"
"$pip" install --upgrade pip
constraints="https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-${PYTHON_VERSION}.txt"
# The postgres extra: the drivers of the metadata database (PostgreSQL, the container pgdt_airflow_db), psycopg2 for the sync
# engine and asyncpg for the async one the API server uses, at the versions the same constraints pin. The statsd extra: the client of
# [metrics] statsd_on (airflow_env.sh), without which Airflow sends no metric and the store's pgdt-airflow rules see nothing.
"$pip" install "apache-airflow[postgres,statsd]==${AIRFLOW_VERSION}" --constraint "$constraints"
"$AIRFLOW_HOME/venv/bin/python" -c 'import psycopg2, asyncpg' || {
  echo "the PostgreSQL drivers (psycopg2, asyncpg) are not importable; the metadata database cannot be reached" >&2
  exit 1
}
"$AIRFLOW_HOME/venv/bin/python" -c 'import statsd' || {
  echo "the StatsD client (statsd) is not importable; Airflow would send no metric to pgdt-statsd-exporter" >&2
  exit 1
}
# The providers (the OpenLineage emitter, Docker for the model images), pinned exactly in airflow_lineage_requirements.txt and held to the
# same constraints.
"$pip" install -r "$here/airflow_lineage_requirements.txt" --constraint "$constraints"

"$AIRFLOW_HOME/venv/bin/airflow" version
"$pip" freeze > "$AIRFLOW_HOME/installed-versions.txt"
echo "installed apache-airflow ${AIRFLOW_VERSION} in $AIRFLOW_HOME/venv"
echo "exact versions: $AIRFLOW_HOME/installed-versions.txt"
