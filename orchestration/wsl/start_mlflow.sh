#!/usr/bin/env bash
# Start the PGDT MLflow tracking server in the foreground (IWA-147, decision 0019
# phase 0). Stop it with Ctrl+C, or with stop_mlflow.sh from another window.
#
#   wsl -d Ubuntu-24.04 --cd ~ -- bash ~/pgdt/repo/orchestration/wsl/start_mlflow.sh
#
# `mlflow server` on Windows cannot bind more than one worker process to the same
# socket (uvicorn's multi-worker path needs SO_REUSEPORT, which Windows does not give
# it) — moot here, since decision 0009 already runs every research-lane script from
# the Linux clone, never through interop, but `--workers 1` is passed regardless: one
# worker is enough for a local, single-user tracking server, and it keeps the process
# tree simple for the loopback check below.
#
# Once the server is up, and every 30 seconds after, check_mlflow_listener.sh checks
# every socket it and its children (the huey job consumers) hold. One that is not on
# loopback stops the server, and the script fails — the same discipline
# start_airflow.sh uses, and for the same reason: a local-only rule not checked is not
# a rule.
#
# Retire condition: the research lane's WSL MLflow (this file, mlflow_env.sh, status_mlflow.sh, stop_mlflow.sh and
# check_mlflow_listener.sh) retires when the platform's MLflow on ESI (RUNBOOK, "MLflow on ESI") has served the research lane
# for a week: its runs are logged there and nothing reads 127.0.0.1:5500. Then the five scripts and scoring_service.py's
# fallback to that port go in one change.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/mlflow_env.sh"

if [ ! -x "$MLFLOW_PYTHON" ]; then
  echo "no Linux project environment at $MLFLOW_PYTHON; run install_linux_env.sh first," >&2
  echo "and start MLflow from the Linux clone (~/pgdt/repo), not from a Windows drive (under /mnt/)" >&2
  exit 1
fi
case "$MLFLOW_PYTHON$PGDT_REPO" in
  */mnt/*)
    echo "refusing to start: MLFLOW_PYTHON or PGDT_REPO points under /mnt/, which would run" >&2
    echo "Windows code through interop; the research lane runs the Linux clone's .venv" >&2
    echo "(decision 0009), the same as Airflow's tasks" >&2
    exit 1 ;;
esac

mkdir -p "$MLFLOW_HOME" "$MLFLOW_ARTIFACT_ROOT"
pidfile="$MLFLOW_HOME/start_mlflow.pid"
if [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
  echo "MLflow is already running (pid $(cat "$pidfile")); stop it first: stop_mlflow.sh" >&2
  exit 1
fi

logs="$MLFLOW_HOME/logs"
mkdir -p "$logs"
echo "MLFLOW_HOME=$MLFLOW_HOME"
echo "backend store $MLFLOW_BACKEND_STORE_URI"
echo "artifact root $MLFLOW_ARTIFACT_ROOT"
echo "scoring runs $MLFLOW_PYTHON in $PGDT_REPO ($(git -C "$PGDT_REPO" rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?'))"

alive() {
  local s
  s="$(ps -o stat= -p "$1" 2>/dev/null)" || return 1
  [ -n "$s" ] && [ "${s#Z}" = "$s" ]
}
stop() {
  trap - INT TERM HUP
  echo "stopping MLflow"
  kill -TERM "$server_pid" 2>/dev/null || true
  for _ in $(seq 1 30); do
    alive "$server_pid" || break
    sleep 1
  done
  if alive "$server_pid"; then
    echo "  pid $server_pid did not stop in 30 s; killing it" >&2
    kill -KILL "$server_pid" 2>/dev/null || true
  fi
  wait "$server_pid" 2>/dev/null || true
  rm -f "$pidfile"
}
trap 'stop; exit 0' INT TERM HUP

"$MLFLOW_PYTHON" -m mlflow server --host 127.0.0.1 --port "$MLFLOW_PORT" --workers 1 \
  --backend-store-uri "$MLFLOW_BACKEND_STORE_URI" \
  --default-artifact-root "$MLFLOW_ARTIFACT_ROOT" \
  > "$logs/server.log" 2>&1 &
server_pid=$!
# The pidfile names this wrapper script, not the server directly (Airflow's does the
# same): stop_mlflow.sh signals *this* process, whose trap stops the server and cleans
# up, rather than the server dying out from under a loop that then has to notice.
echo "$$" > "$pidfile"
echo "  started (pid $server_pid)"

ready=0
deadline=$((SECONDS + 60))
while :; do
  if ! alive "$server_pid"; then
    echo "MLflow exited; see $logs/server.log" >&2
    rm -f "$pidfile"
    exit 1
  fi
  rc=0
  bash "$here/check_mlflow_listener.sh" "$server_pid" > "$logs/listener.log" 2>&1 || rc=$?
  if [ "$rc" = 0 ] && [ "$ready" = 0 ]; then
    ready=1
    cat "$logs/listener.log"
    echo "UI: http://localhost:$MLFLOW_PORT"
    echo "listeners are checked every 30 s; Ctrl+C stops MLflow"
  elif [ "$rc" = 3 ] && [ "$ready" = 0 ] && [ "$SECONDS" -lt "$deadline" ]; then
    :   # still starting
  elif [ "$rc" != 0 ]; then
    cat "$logs/listener.log" >&2
    echo "the listener check failed (status $rc); stopping MLflow" >&2
    stop
    exit 1
  fi
  if [ "$ready" = 1 ]; then sleep 30 & else sleep 2 & fi
  wait $! || true
done
