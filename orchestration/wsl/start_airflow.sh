#!/usr/bin/env bash
# Start Airflow for PGDT in the foreground (IWA-120, decision 0009). Stop it with Ctrl+C,
# or with stop_airflow.sh from another window.
#
#   wsl -d Ubuntu-24.04 --cd ~ -- bash ~/pgdt/repo/orchestration/wsl/start_airflow.sh
#
# It runs Airflow's four components itself (api-server, scheduler, dag-processor,
# triggerer) instead of `airflow standalone`, for one reason: every local server here
# listens on 127.0.0.1, with no exception. The scheduler and the triggerer each start a
# log server by default, and Airflow 3.3.1 binds it to every address (host="" in
# airflow/utils/serve_logs/core.py), with no setting to change that. Started with
# --skip-serve-logs they start none. The log servers exist so that machines can fetch
# each other's task logs; here all four components share one log folder, and the API
# server reads a task's log from that local file first.
#
# The settings are not trusted to keep that rule; the sockets are checked. airflow.cfg's
# own defaults of 0.0.0.0 are rewritten to 127.0.0.1 before anything starts. Then, once
# the API is up and every 30 seconds after, check_listeners.sh looks at every socket the
# components and their children listen on. One that is not on loopback stops Airflow,
# and the script fails. check_exposure.py runs on Windows and cannot see inside the VM,
# so inside Ubuntu this check is the only guard.
#
# Otherwise it does what standalone does: migrate Airflow's own database (PostgreSQL, in the
# container pgdt_airflow_db; it is checked first and the start is refused if it does not answer), then run the
# components with the LocalExecutor and the SimpleAuthManager (both set in airflow.cfg).
# Each component's output goes to $AIRFLOW_HOME/logs/components/<name>.log. It is not a
# service: Ctrl+C, stop_airflow.sh or closing the window stops all four, and nothing
# starts again on its own. If one component exits by itself, the others are stopped too
# and the script fails.
set -euo pipefail

here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$here/airflow_env.sh"

if [ ! -x "$AIRFLOW_HOME/venv/bin/airflow" ]; then
  echo "Airflow is not installed in $AIRFLOW_HOME; run install_airflow.sh first" >&2
  exit 1
fi
# Decision 0009 §1: tasks run in Ubuntu, never Windows code through interop. An override
# of either into a Windows drive or a Windows program is refused, not only a missing one.
for v in PGDT_REPO PGDT_PYTHON; do
  case "${!v}" in
    /mnt/*|*.exe|*.EXE)
      echo "refusing to start: $v=${!v} would run Windows code through interop;" >&2
      echo "tasks run in the Linux clone (~/pgdt/repo) and its .venv (decision 0009)" >&2
      exit 1 ;;
  esac
done
if [ ! -x "$PGDT_PYTHON" ]; then
  echo "no Linux project environment at $PGDT_PYTHON; run install_linux_env.sh first," >&2
  echo "and start Airflow from the Linux clone (~/pgdt/repo), not from a Windows drive (under /mnt/)" >&2
  exit 1
fi
pidfile="$AIRFLOW_HOME/start_airflow.pid"
if [ -f "$pidfile" ] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
  echo "Airflow is already running (pid $(cat "$pidfile")); stop it first: stop_airflow.sh" >&2
  exit 1
fi

logs="$AIRFLOW_HOME/logs/components"
mkdir -p "$logs"
echo "AIRFLOW_HOME=$AIRFLOW_HOME"
echo "DAG bundles: $AIRFLOW__DAG_PROCESSOR__DAG_BUNDLE_CONFIG_LIST"
echo "tasks run $PGDT_PYTHON in $PGDT_REPO ($(git -C "$PGDT_REPO" rev-parse --abbrev-ref HEAD 2>/dev/null || echo '?'))"
echo "component logs in $logs"

# The metadata database (PostgreSQL, the container pgdt_airflow_db) before anything starts: the connection can be made (the
# password file the host setting PGDT_AIRFLOW_DB_PASSWORD_FILE names is there; the URL itself is never printed), and the
# database answers, for up to a minute after a logon while Docker Desktop brings the container up.
if ! "$AIRFLOW_HOME/venv/bin/python" -I "$PGDT_REPO/orchestration/airflow_conf/pgdt_airflow_db.py" > /dev/null; then
  echo "refusing to start: the metadata database's connection cannot be made (the line above says why)" >&2
  exit 1
fi
if ! airflow db check --retry 12 --retry-delay 5 > "$logs/db-check.log" 2>&1; then
  db_port="$(pgdt_setting PGDT_AIRFLOW_DB_PORT)"     # the port pgdt_airflow_db.py connects to (host_env.sh, sourced by airflow_env.sh)
  echo "refusing to start: the metadata database does not answer on 127.0.0.1:${db_port:-55434} (is the container pgdt_airflow_db running?); see $logs/db-check.log" >&2
  exit 1
fi
# airflow.cfg still carries Airflow's SQLite default. Had Airflow not taken the command above, the check would have made a new,
# empty SQLite file instead of reaching PostgreSQL: a SQLite file in AIRFLOW_HOME means that, or an old file that was not archived.
if [ -e "$AIRFLOW_HOME/airflow.db" ]; then
  echo "refusing to start: $AIRFLOW_HOME/airflow.db exists, so Airflow may be on SQLite, not on pgdt_airflow_db;" >&2
  echo "archive the file (docs/runbook/airflow_wsl.md, \"The metadata database\") and check AIRFLOW__DATABASE__SQL_ALCHEMY_CONN_CMD" >&2
  exit 1
fi
airflow db migrate > "$logs/db-migrate.log" 2>&1
# The pool every writer of the warehouse runs in, one slot (orchestration/pgdt_loaders.py POOL and POOL_SLOTS): the loader DAGs' tasks and pgdt_dbt's
# build queue there instead of meeting at the database lock. Set on every start, so a pool removed by hand comes back; a task whose pool does not
# exist is never scheduled. Between starts, pgdt_verify's task dag_states reports a pool that drifted from git (PgdtAirflowPoolDrift) and sets nothing.
airflow pools set pgdt_warehouse_write 1 "the warehouse writers, one at a time (orchestration/pgdt_loaders.py)" > "$logs/pools.log" 2>&1

# airflow.cfg carries Airflow's defaults, and three name every address: [api] host, the
# scheduler's health-check server and Celery's flower. The environment overrides the
# first two at run time (airflow_env.sh), but the file must not say otherwise either.
cfg="$AIRFLOW_HOME/airflow.cfg"
sed -i -E 's/^([a-z_]*host) = 0\.0\.0\.0$/\1 = 127.0.0.1/' "$cfg"
if grep -nE '^[a-z_]*host *= *(0\.0\.0\.0|::|\[::\])$' "$cfg" >&2; then
  echo "refusing to start: airflow.cfg still names an address beyond loopback" >&2
  exit 1
fi
# The generated admin password is readable by this Linux user only. standalone.log is
# left from before this script replaced `airflow standalone`, and repeats the password.
for f in simple_auth_manager_passwords.json.generated standalone.log; do
  if [ -f "$AIRFLOW_HOME/$f" ]; then chmod 600 "$AIRFLOW_HOME/$f"; fi
done

pids=()
start() {
  local name="$1"; shift
  "$@" > "$logs/$name.log" 2>&1 &
  pids+=("$!")
  echo "  started $name (pid $!)"
}
alive() {
  local s
  s="$(ps -o stat= -p "$1" 2>/dev/null)" || return 1
  [ -n "$s" ] && [ "${s#Z}" = "$s" ]
}
# TERM, not INT: a job started with & from a script starts with SIGINT ignored. Anything
# still alive after 30 seconds is killed.
stop() {
  trap - INT TERM HUP
  echo "stopping Airflow"
  kill -TERM "${pids[@]}" 2>/dev/null || true
  local left p
  for _ in $(seq 1 30); do
    left=0
    for p in "${pids[@]}"; do if alive "$p"; then left=1; fi; done
    [ "$left" = 0 ] && break
    sleep 1
  done
  for p in "${pids[@]}"; do
    if alive "$p"; then echo "  pid $p did not stop in 30 s; killing it" >&2; kill -KILL "$p" 2>/dev/null || true; fi
  done
  wait "${pids[@]}" 2>/dev/null || true
  rm -f "$pidfile"
}
trap 'stop; exit 0' INT TERM HUP
echo "$$" > "$pidfile"

start api-server    airflow api-server
start scheduler     airflow scheduler --skip-serve-logs
start dag-processor airflow dag-processor
start triggerer     airflow triggerer --skip-serve-logs

# Until the API is up, every 2 seconds for at most 3 minutes; then every 30 seconds.
ready=0
deadline=$((SECONDS + 180))
while :; do
  for p in "${pids[@]}"; do
    if ! alive "$p"; then
      echo "a component (pid $p) exited; stopping the rest. See $logs" >&2
      stop
      exit 1
    fi
  done
  rc=0
  bash "$here/check_listeners.sh" "${pids[@]}" > "$logs/listeners.log" 2>&1 || rc=$?
  if [ "$rc" = 0 ] && [ "$ready" = 0 ]; then
    ready=1
    cat "$logs/listeners.log"
    echo "UI: http://localhost:${AIRFLOW__API__PORT}  (user admin; the password is in"
    echo "    $AIRFLOW_HOME/simple_auth_manager_passwords.json.generated; never paste it anywhere)"
    echo "listeners are checked every 30 s; Ctrl+C stops Airflow"
  elif [ "$rc" = 3 ] && [ "$ready" = 0 ] && [ "$SECONDS" -lt "$deadline" ]; then
    :   # the API is still starting
  elif [ "$rc" != 0 ]; then
    cat "$logs/listeners.log" >&2
    echo "the listener check failed (status $rc); stopping Airflow" >&2
    stop
    exit 1
  fi
  if [ "$ready" = 1 ]; then sleep 30 & else sleep 2 & fi
  wait $! || true
done
