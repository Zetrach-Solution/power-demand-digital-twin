# Source this file; do not run it.  . orchestration/wsl/mlflow_env.sh
#
# The environment every PGDT MLflow command uses on this host (IWA-147, decision 0019
# phase 0). Each value can be overridden by setting it before sourcing.
#
#   MLFLOW_HOME     the tracking server's own state: its sqlite database and its
#                    artifact store. In the Linux user's home, never on a Windows drive (under /mnt/), and
#                    never under this checkout — it must not become tracked clutter.
#   MLFLOW_PYTHON   the Linux project environment, .venv/bin/python, built by
#                    install_linux_env.sh from requirements_lock.txt (mlflow is pinned
#                    there). No fallback to the Windows .venv: the research lane's
#                    scoring runs alongside Airflow's tasks, in the same environment,
#                    never through WSL interop (decision 0009).
#   MLFLOW_PORT     127.0.0.1 only, like every other local server here (Airflow's UI,
#                    its API). Windows reaches it at http://localhost:5500 through
#                    WSL's localhost forwarding, the same way it reaches Airflow.
#
# Retire condition: the research lane's WSL MLflow (this file, start_mlflow.sh, status_mlflow.sh, stop_mlflow.sh and
# check_mlflow_listener.sh) retires when the platform's MLflow on ESI (RUNBOOK, "MLflow on ESI") has served the research lane
# for a week: its runs are logged there and nothing reads 127.0.0.1:5500. Then the five scripts and scoring_service.py's
# fallback to that port go in one change.

_pgdt_here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
export MLFLOW_HOME="${MLFLOW_HOME:-$HOME/pgdt-mlflow}"
export PGDT_REPO="${PGDT_REPO:-$(cd "$_pgdt_here/../.." && pwd)}"
unset _pgdt_here
export MLFLOW_PYTHON="${MLFLOW_PYTHON:-$PGDT_REPO/.venv/bin/python}"
export MLFLOW_PORT="${MLFLOW_PORT:-5500}"
export MLFLOW_BACKEND_STORE_URI="${MLFLOW_BACKEND_STORE_URI:-sqlite:///$MLFLOW_HOME/mlflow.db}"
export MLFLOW_ARTIFACT_ROOT="${MLFLOW_ARTIFACT_ROOT:-$MLFLOW_HOME/artifacts}"
export MLFLOW_TRACKING_URI="${MLFLOW_TRACKING_URI:-http://127.0.0.1:$MLFLOW_PORT}"
# The agent-facing "load this skill" banner on every command; noise in a server log.
export MLFLOW_DISABLE_AGENT_HINT=1
