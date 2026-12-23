# Source this file; do not run it.  . orchestration/wsl/airflow_env.sh
#
# The environment every PGDT Airflow command uses on this host (IWA-120, decision 0009).
# Each value can be overridden by setting it before sourcing.
#
#   AIRFLOW_HOME   Airflow's own files: its logs, config, and the generated admin password
#                  file. In the Linux user's home, never on a Windows drive (under /mnt/). Its
#                  metadata database is not here: it is PostgreSQL, in a container (below).
#   PGDT_REPO      the checkout whose scripts the DAGs run: by default the checkout this
#                  file is in (two levels up). The scripts are run from the Linux clone
#                  that install_linux_env.sh makes, so that is ~/pgdt/repo.
#   PGDT_PYTHON    the Linux project environment in that checkout, .venv/bin/python,
#                  built by install_linux_env.sh from requirements_lock.txt. There is no
#                  fallback to the Windows .venv: tasks run in Ubuntu, never through WSL
#                  interop (decision 0009). Without it, Airflow refuses to start and each
#                  task fails.
#   AIRFLOW__DAG_PROCESSOR__DAG_BUNDLE_CONFIG_LIST   where Airflow reads DAGs: one Airflow DAG bundle, a
#                  LocalDagBundle over orchestration/dags in PGDT_REPO. The deploy alone moves that
#                  clone, to an approved release tag (RUNBOOK, "Deploying to an ESI account"), and
#                  restarts Airflow; nothing pulls a ref on the host. The bundle keeps Airflow's
#                  default name, dags-folder, so every DAG stays in the bundle it was registered in.
#
# Four host settings (conf/deploy/host.env.template), read through conf/deploy/host_env.sh from the environment or the host env file:
#   PGDT_AIRFLOW_API_PORT  the UI's and API's port on 127.0.0.1 (AIRFLOW__API__PORT, when set, wins); 8080 when unset. The data
#                  platform account pgdt-svc of the ESI server sets 18080: a port on a shared server's loopback is every account's.
#   PGDT_DBT_PORT  dbt's port on 127.0.0.1, exported as DBT_PORT (a DBT_PORT already set wins), which the DAG pgdt_dbt passes to dbt;
#                  unset, DBT_PORT stays unset and the DAG's own 15432 holds, the port of the warehouse of record on the data
#                  platform account (db/dev_database.py, the profile record; dbt's pinned_port).
#   PGDT_LINEAGE   `off`: no OpenLineage event leaves Airflow (AIRFLOW__OPENLINEAGE__DISABLED), for a host with no Marquez, such as
#                  that account; unset or `on`: the lineage below. Any other value stops the caller, rather than guess.
#   MLFLOW_TRACKING_URI  the platform's MLflow server (RUNBOOK, "MLflow on ESI"), exported for Airflow and its tasks when set; unset, MLflow's own.

_pgdt_here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
. "$_pgdt_here/../../conf/deploy/host_env.sh"
export AIRFLOW_HOME="${AIRFLOW_HOME:-$HOME/airflow-pgdt}"
export PGDT_REPO="${PGDT_REPO:-$(cd "$_pgdt_here/../.." && pwd)}"
unset _pgdt_here
export PGDT_PYTHON="${PGDT_PYTHON:-$PGDT_REPO/.venv/bin/python}"
_pgdt_bundles='[{"name": "dags-folder", "classpath": "airflow.dag_processing.bundles.local.LocalDagBundle", "kwargs": {"path": "'"$PGDT_REPO"'/orchestration/dags"}}]'
export AIRFLOW__DAG_PROCESSOR__DAG_BUNDLE_CONFIG_LIST="${AIRFLOW__DAG_PROCESSOR__DAG_BUNDLE_CONFIG_LIST:-$_pgdt_bundles}"
unset _pgdt_bundles

# Local only: every Airflow listener is on 127.0.0.1. Windows reaches the UI at
# http://localhost:8080 through WSL's localhost forwarding; on the ESI server it is reached with
# `ssh -L` to 127.0.0.1:<PGDT_AIRFLOW_API_PORT>. start_airflow.sh checks the sockets themselves,
# whatever these settings say.
export AIRFLOW__API__HOST=127.0.0.1
_pgdt_api_port="$(pgdt_setting PGDT_AIRFLOW_API_PORT)"
export AIRFLOW__API__PORT="${AIRFLOW__API__PORT:-${_pgdt_api_port:-8080}}"
unset _pgdt_api_port
export AIRFLOW__CORE__EXECUTION_API_SERVER_URL="http://127.0.0.1:${AIRFLOW__API__PORT}/execution/"
# dbt's port: the DAG pgdt_dbt reads DBT_PORT from the scheduler's environment (orchestration/dags/pgdt_dbt.py), 15432 when it is unset.
_pgdt_dbt_port="$(pgdt_setting PGDT_DBT_PORT)"
if [ -n "${DBT_PORT:-$_pgdt_dbt_port}" ]; then export DBT_PORT="${DBT_PORT:-$_pgdt_dbt_port}"; fi
unset _pgdt_dbt_port
_pgdt_mlflow="$(pgdt_setting MLFLOW_TRACKING_URI)"
if [ -n "$_pgdt_mlflow" ]; then export MLFLOW_TRACKING_URI="$_pgdt_mlflow"; fi
unset _pgdt_mlflow
# The Docker daemon estimate_run's DockerOperator runs the model images on: the account's rootless socket (RUNBOOK, "A user-space host").
export DOCKER_HOST="${DOCKER_HOST:-unix:///run/user/$(id -u)/docker.sock}"
# The scheduler's health-check server stays off. Were it switched on, it would listen on
# loopback, not on its default of every address.
export AIRFLOW__SCHEDULER__ENABLE_HEALTH_CHECK=False
export AIRFLOW__SCHEDULER__SCHEDULER_HEALTH_CHECK_SERVER_HOST=127.0.0.1

# Only PGDT's DAGs, not Airflow's examples.
export AIRFLOW__CORE__LOAD_EXAMPLES=False
# Every DAG a new Airflow first sees starts paused (Airflow's default, written here so no airflow.cfg can turn it off): on a new host,
# such as the data platform account's, nothing runs until a person unpauses it. No DAG file sets is_paused_upon_creation (a test holds it).
export AIRFLOW__CORE__DAGS_ARE_PAUSED_AT_CREATION=True

# Metrics (#1349): Airflow's StatsD client (the statsd extra, install_airflow.sh) sends to the exporter pgdt-statsd-exporter on the loopback,
# whose mapping (conf/observability/statsd-mapping.yml) keeps only a DAG run's duration by outcome and the scheduler's heartbeat for the
# metrics store; the store's pgdt-airflow rules open an issue for a failed or stale DAG. UDP, fire and forget: a missing exporter fails no task.
export AIRFLOW__METRICS__STATSD_ON="${AIRFLOW__METRICS__STATSD_ON:-True}"
export AIRFLOW__METRICS__STATSD_HOST="${AIRFLOW__METRICS__STATSD_HOST:-127.0.0.1}"
export AIRFLOW__METRICS__STATSD_PORT="${AIRFLOW__METRICS__STATSD_PORT:-19125}"
export AIRFLOW__METRICS__STATSD_PREFIX="${AIRFLOW__METRICS__STATSD_PREFIX:-airflow}"

# The metadata database is PostgreSQL: the container pgdt_airflow_db of docker-compose.yml (profile airflow) on 127.0.0.1:55434,
# database and role airflow. Airflow runs the command below whenever it reads [database] sql_alchemy_conn; it prints the URL with the
# password read from the file the host setting PGDT_AIRFLOW_DB_PASSWORD_FILE names (orchestration/airflow_conf/pgdt_airflow_db.py), so the
# password is in no environment variable and no airflow.cfg. AIRFLOW__DATABASE__SQL_ALCHEMY_CONN, when set, wins over the command.
export AIRFLOW__DATABASE__SQL_ALCHEMY_CONN_CMD="${AIRFLOW__DATABASE__SQL_ALCHEMY_CONN_CMD:-'$AIRFLOW_HOME/venv/bin/python' -I '$PGDT_REPO/orchestration/airflow_conf/pgdt_airflow_db.py'}"

# Lineage (the OpenLineage provider, installed from airflow_lineage_requirements.txt): every task's run and job events go to Marquez on this host, loopback only
# (RUNBOOK, "Lineage on ESI (Marquez)"). No source code (a Bash task's command line) and no full task info (its parameters and environment) is sent:
# what leaves a task is its name, its state, its times, its code version and the warehouse tables it declares as Airflow assets (inlets and outlets).
# The client's configuration, its transport and the warehouse's one dataset namespace, is orchestration/lineage/openlineage.yml, for the provider and,
# as OPENLINEAGE_CONFIG in every task's environment, for dbt-ol.
export AIRFLOW__OPENLINEAGE__CONFIG_PATH="${AIRFLOW__OPENLINEAGE__CONFIG_PATH:-$PGDT_REPO/orchestration/lineage/openlineage.yml}"
export OPENLINEAGE_CONFIG="${OPENLINEAGE_CONFIG:-$AIRFLOW__OPENLINEAGE__CONFIG_PATH}"
export AIRFLOW__OPENLINEAGE__NAMESPACE="${AIRFLOW__OPENLINEAGE__NAMESPACE:-pgdt}"
# dbt-ol's job namespace (its default is "dbt"): the provider's, so a dbt model's job sits beside the task run that started it.
export OPENLINEAGE_NAMESPACE="${OPENLINEAGE_NAMESPACE:-$AIRFLOW__OPENLINEAGE__NAMESPACE}"
# The code version on every task run: the clone's commit and the repository (orchestration/pgdt_pins.py code_version_facet).
export AIRFLOW__OPENLINEAGE__CUSTOM_RUN_FACETS="pgdt_pins.code_version_facet"
# Selective: only a DAG that calls pgdt_pins.enable(dag) emits, so a DAG's docstring and description (which do leave, as its documentation facet) are
# reviewed one DAG at a time: the loaders, pgdt_dbt, pgdt_pipeline, estimate_run, scenario_run, pgdt_check_results and pgdt_verify.
export AIRFLOW__OPENLINEAGE__SELECTIVE_ENABLE=True
export AIRFLOW__OPENLINEAGE__DISABLE_SOURCE_CODE=True
export AIRFLOW__OPENLINEAGE__INCLUDE_FULL_TASK_INFO=False
# The host setting PGDT_LINEAGE=off turns the provider off whole ([openlineage] disabled), and dbt-ol's client with it: no event is built or sent.
case "$(pgdt_setting PGDT_LINEAGE)" in
  off) export AIRFLOW__OPENLINEAGE__DISABLED=True OPENLINEAGE_DISABLED=true ;;
  ""|on) ;;                                    # the provider's own default: on, as configured above
  *) echo "airflow_env.sh: the host setting PGDT_LINEAGE is '$(pgdt_setting PGDT_LINEAGE)'; it is off, on or unset" >&2; return 1 ;;
esac

export PATH="$AIRFLOW_HOME/venv/bin:$PATH"
