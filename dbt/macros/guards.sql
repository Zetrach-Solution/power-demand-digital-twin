{#- Refusals that run before any model. A dbt run is a database writer, so it proves its target first.

    The frozen Windows warehouse (to-do E13) must never be written. A name match is not enough: it has the
    same database name as the warehouse of record, and differs in its port (5432) and in the server it is.
    So the guard asks for the positive, not the absence of "frozen":
      1. the host is local;
      2. the port is the warehouse of record's (var pinned_port, 15432), so 5432 is refused and so
         is anything unexpected;
      3. the server's own identity (pg_control_system().system_identifier, unique per initdb) equals the
         pinned value of pgdt-db, the warehouse of record (var pinned_system_identifier). A server that cannot
         say who it is, or says another name, is refused: unknown means refuse;
      4. the target is one of profiles.yml's two, and its schema is the one var target_schemas pins for it: dev writes dbt_dev, prod
         writes dbt_prod, and no model lands anywhere else but the views readers read under their own names, which prod alone builds in the
         schemas of var reader_schemas (generate_schema_name below);
      5. the prod target runs only inside the Airflow DAG pgdt_dbt (var prod_dag_id, read from AIRFLOW_CTX_DAG_ID, which Airflow sets
         for each of its tasks). It is a fence against a manual `--target prod` by mistake, not against someone who sets the variable:
         the role and the schema ownership are the database's line (dbt/README.md). The one other caller is the nightly check, the DAG
         pgdt_verify (var prod_test_dag_id), and only for `dbt test`, never storing failures, or `dbt source freshness` (flags.WHICH
         'freshness'), on a session the server makes read only (transaction_read_only on, which the task asks for in PGOPTIONS): it runs the
         contracts' tests and every source's freshness on production, daily (#1642), and writes nothing.
         A --full-refresh on prod, which drops the reader views with CASCADE (dbt/README.md, "Changing a model readers read"), runs only in a run of
         pgdt_dbt that Airflow starts itself (var prod_full_refresh_run_kinds, read from AIRFLOW_CTX_DAG_RUN_ID): never a manual__ run, so never by
         hand or from an agent job. That is the project lead's condition on migrate_202612181610's approval (#1247). The same fence, not a lock.
    The pins are in dbt_project.yml (not secrets). A deliberate change of server edits them in a pull
    request. The role dbt connects as logs in only on pgdt-db (dbt/README.md), the first line.

    The ci target (var ci_target) and the ci_read target (var ci_read_target) are the exceptions, and they build nothing: pgdt_assert_ci_target below.
    The verify_read target (var verify_read_target) builds nothing either: pgdt_assert_verify_read_target below.
    The lake target (var lake_target) is another exception, a DuckDB session that never touches the warehouse: pgdt_assert_lake_target below.
    The pub target (var pub_target) is a DuckDB session of the same kind, for the publication database's read models: pgdt_assert_pub_target below.
    The estimate target (var estimate_target) is the last, a DuckDB file of the state folder that reads one estimate run's files: pgdt_assert_estimate_target. -#}

{% macro pgdt_assert_safe_target() %}
  {% if target.name in ('ci', 'ci_read') %}
    {{ pgdt_assert_ci_target() }}
  {% elif target.name == 'verify_read' %}
    {{ pgdt_assert_verify_read_target() }}
  {% elif target.name == 'lake' %}
    {{ pgdt_assert_lake_target() }}
  {% elif target.name == 'pub' %}
    {{ pgdt_assert_pub_target() }}
  {% elif target.name == 'estimate' %}
    {{ pgdt_assert_estimate_target() }}
  {% else %}
  {% if target.host not in ('127.0.0.1', 'localhost', '::1') %}
    {{ exceptions.raise_compiler_error("refusing to run: host '" ~ target.host ~ "' is not local (127.0.0.1 only)") }}
  {% endif %}
  {% if (target.port | string) != (var('pinned_port') | string) %}
    {{ exceptions.raise_compiler_error("refusing to run: port " ~ target.port ~ " is not the warehouse of record's (" ~ var('pinned_port') ~ ")") }}
  {% endif %}
  {% set schemas = var('target_schemas') %}
  {% if target.name not in schemas %}
    {{ exceptions.raise_compiler_error("refusing to run: target '" ~ target.name ~ "' is not one of " ~ (schemas | list | join(', '))) }}
  {% endif %}
  {% if target.schema != schemas[target.name] %}
    {{ exceptions.raise_compiler_error("refusing to run: target schema is '" ~ target.schema ~ "', the target " ~ target.name ~ " writes only " ~ schemas[target.name]) }}
  {% endif %}
  {% set dag_id = env_var('AIRFLOW_CTX_DAG_ID', '') %}
  {% set test_only = target.name == 'prod' and dag_id == var('prod_test_dag_id') %}
  {% if target.name == 'prod' and dag_id != var('prod_dag_id') and not test_only %}
    {{ exceptions.raise_compiler_error("refusing to run: the prod target runs only in the Airflow DAG " ~ var('prod_dag_id') ~ "; a manual run uses the default target, dev") }}
  {% endif %}
  {% set run_id = env_var('AIRFLOW_CTX_DAG_RUN_ID', '') %}
  {% if target.name == 'prod' and flags.FULL_REFRESH and not ('__' in run_id and run_id.split('__')[0] in var('prod_full_refresh_run_kinds')) %}
    {{ exceptions.raise_compiler_error("refusing to run: in production --full-refresh runs only in a run of the Airflow DAG " ~ var('prod_dag_id') ~ " that Airflow starts itself (" ~ (var('prod_full_refresh_run_kinds') | join('__, ')) ~ "__), never by hand or from an agent job; this run is '" ~ run_id ~ "'") }}
  {% endif %}
  {% if test_only and (flags.WHICH not in ('test', 'freshness') or flags.STORE_FAILURES) %}
    {{ exceptions.raise_compiler_error("refusing to run: in the Airflow DAG " ~ var('prod_test_dag_id') ~ " the prod target runs `dbt test`, never storing failures, or `dbt source freshness` alone, not `dbt " ~ flags.WHICH ~ "`" ~ (" --store-failures" if flags.STORE_FAILURES else "")) }}
  {% endif %}
  {% if execute %}
    {% set who = run_query("select system_identifier::text from pg_control_system()") %}
    {% set got = who.columns[0].values()[0] if (who is not none and who.rows | length == 1) else none %}
    {% if got is none %}
      {{ exceptions.raise_compiler_error("refusing to run: the server did not say who it is (pg_control_system()); unknown means refuse") }}
    {% elif got != (var('pinned_system_identifier') | string) %}
      {{ exceptions.raise_compiler_error("refusing to run: the server's system_identifier " ~ got ~ " is not the warehouse of record's pinned value") }}
    {% endif %}
    {% if test_only %}
      {% set ro = run_query("select current_setting('transaction_read_only')") %}
      {% set ro_value = ro.columns[0].values()[0] if (ro is not none and ro.rows | length == 1) else none %}
      {% if ro_value != 'on' %}
        {{ exceptions.raise_compiler_error("refusing to run: in the Airflow DAG " ~ var('prod_test_dag_id') ~ " the prod target's session is not read only (transaction_read_only is " ~ ro_value ~ ")") }}
      {% endif %}
    {% endif %}
  {% endif %}
  {% endif %}
{% endmacro %}

{#- The ci target: the gates workflow's database job runs dbt's tests of the contracts on the development copy (db/dev_database.py), pgdt-dev-db:5432,
    as the read-only role pgdt_ci_ro. That server is neither local nor on the pinned port, and its identity changes with every restore, so the pins above
    cannot hold. The ci target trades them for what the session itself says, and for the one command that writes nothing:
      1. the command is `dbt test` (var ci_target.command), so run, build, seed, snapshot, run-operation, compile, show, docs and parse are refused;
      2. no failure is stored: neither --store-failures nor a test's store_failures or store_failures_as (that one in generate_schema_name below,
         which dbt calls for every node as it parses). A stored failure is a table, and this target writes nothing;
      3. the profile's user and the session's current_user are the read-only role (var ci_target.role);
      4. the transaction is read only (the role's own default_transaction_read_only, db/migrate_072_ci_ro_role.sql);
      5. the database carries the copy's mark (var ci_target.copy_setting = copy_value), which db/dev_database.py's check.sql sets on every restored
         copy and nowhere else: never the warehouse of record, never a frozen server. Unknown means refuse.
    Checks 1 to 3 and the schema run when dbt parses as well as when the hook runs, so a refused command stops before it connects (measured with
    dbt 1.12.5: every command above exits 2 with this message). A partial parse renders the hook again only when the project, the target or the vars
    changed, not the command, so CI passes --no-partial-parse; the hook itself runs, with checks 1 to 5, before the first test. The role adds its own
    line under all of it: USAGE and SELECT grants (db/migrate_072_ci_ro_role.sql) and a read-only session.
    The ci_read target (var ci_read_target, #1230) is held the same way, with its own pins: the same login (`login`), and a session whose
    current_user is the read layer pgdt_read (`role`), which the profile sets on every connection. It runs the tests that read labelled data. -#}
{% macro pgdt_assert_ci_target() %}
  {% set ci = var('ci_read_target') if target.name == 'ci_read' else var('ci_target') %}
  {% set login = ci.login if 'login' in ci else ci.role %}
  {% if flags.WHICH != ci.command %}
    {{ exceptions.raise_compiler_error("refusing to run: the " ~ target.name ~ " target runs `dbt " ~ ci.command ~ "` alone, not `dbt " ~ flags.WHICH ~ "`") }}
  {% endif %}
  {% if flags.STORE_FAILURES %}
    {{ exceptions.raise_compiler_error("refusing to run: the " ~ target.name ~ " target never stores failures (--store-failures); it writes nothing") }}
  {% endif %}
  {% if target.user != login %}
    {{ exceptions.raise_compiler_error("refusing to run: the " ~ target.name ~ " target connects as " ~ login ~ " alone, not " ~ target.user) }}
  {% endif %}
  {% if target.schema != ci.schema %}
    {{ exceptions.raise_compiler_error("refusing to run: target schema is '" ~ target.schema ~ "', the target " ~ target.name ~ " names only " ~ ci.schema) }}
  {% endif %}
  {% if execute %}
    {% set got = run_query("select current_user::text, current_setting('transaction_read_only'), coalesce(current_setting('" ~ ci.copy_setting ~ "', true), '')") %}
    {% set row = got.rows[0] if (got is not none and got.rows | length == 1) else none %}
    {% if row is none %}
      {{ exceptions.raise_compiler_error("refusing to run: the " ~ target.name ~ " session did not say who it is; unknown means refuse") }}
    {% elif row[0] != ci.role %}
      {{ exceptions.raise_compiler_error("refusing to run: the " ~ target.name ~ " session is " ~ row[0] ~ ", not " ~ ci.role) }}
    {% elif row[1] != 'on' %}
      {{ exceptions.raise_compiler_error("refusing to run: the " ~ target.name ~ " session is not read only (transaction_read_only is " ~ row[1] ~ ")") }}
    {% elif row[2] != ci.copy_value %}
      {{ exceptions.raise_compiler_error("refusing to run: the database does not carry the development copy's mark (" ~ ci.copy_setting ~ " = " ~ ci.copy_value ~ "); the " ~ target.name ~ " target reads the copy alone") }}
    {% endif %}
  {% endif %}
{% endmacro %}

{#- The verify_read target (#1482): ci_read's twin on the warehouse of record, the nightly run of the tests that read labelled data. It builds nothing:
      1. the command is `dbt test` (var verify_read_target.command), and no failure is stored (--store-failures here, a test's own in generate_schema_name);
      2. it runs only inside the Airflow DAG pgdt_verify (verify_read_target.dag_id, read from AIRFLOW_CTX_DAG_ID; the same fence as the prod target's);
      3. the profile's user is the nightly test identity (verify_read_target.login, migrate_202612241900), and its schema the one the var names;
      4. when it executes, the session's current_user is pgdt_read (verify_read_target.role, the profile's SET ROLE), the transaction is read only, and the
         server's system_identifier is the warehouse of record's (var pinned_system_identifier, the prod target's check). Unknown means refuse. -#}
{% macro pgdt_assert_verify_read_target() %}
  {% set v = var('verify_read_target') %}
  {% if flags.WHICH != v.command or flags.STORE_FAILURES %}
    {{ exceptions.raise_compiler_error("refusing to run: the verify_read target runs `dbt " ~ v.command ~ "` alone, never storing failures, not `dbt " ~ flags.WHICH ~ "`" ~ (" --store-failures" if flags.STORE_FAILURES else "")) }}
  {% endif %}
  {% if env_var('AIRFLOW_CTX_DAG_ID', '') != v.dag_id %}
    {{ exceptions.raise_compiler_error("refusing to run: the verify_read target runs only in the Airflow DAG " ~ v.dag_id) }}
  {% endif %}
  {% if target.user != v.login %}
    {{ exceptions.raise_compiler_error("refusing to run: the verify_read target connects as " ~ v.login ~ " alone, not " ~ target.user) }}
  {% endif %}
  {% if target.schema != v.schema %}
    {{ exceptions.raise_compiler_error("refusing to run: target schema is '" ~ target.schema ~ "', the target verify_read names only " ~ v.schema) }}
  {% endif %}
  {% if execute %}
    {% set got = run_query("select current_user::text, current_setting('transaction_read_only'), (select system_identifier::text from pg_control_system())") %}
    {% set row = got.rows[0] if (got is not none and got.rows | length == 1) else none %}
    {% if row is none %}
      {{ exceptions.raise_compiler_error("refusing to run: the verify_read session did not say who it is; unknown means refuse") }}
    {% elif row[0] != v.role %}
      {{ exceptions.raise_compiler_error("refusing to run: the verify_read session is " ~ row[0] ~ ", not " ~ v.role) }}
    {% elif row[1] != 'on' %}
      {{ exceptions.raise_compiler_error("refusing to run: the verify_read session is not read only (transaction_read_only is " ~ row[1] ~ ")") }}
    {% elif row[2] != (var('pinned_system_identifier') | string) %}
      {{ exceptions.raise_compiler_error("refusing to run: the server's system_identifier " ~ row[2] ~ " is not the warehouse of record's pinned value") }}
    {% endif %}
  {% endif %}
{% endmacro %}

{#- The lake target (#1400): dbt-duckdb, the Iceberg catalog attached read-only and the publication database attached as its target. It serves one
    scenario run's KPIs into pgdt_pub's schema scenario, and nothing else:
      1. the command is `dbt build` (var lake_target.command), with no --full-refresh: the served table is appended to, never replaced;
      2. it runs only inside the Airflow DAG scenario_run (lake_target.dag_id; the same fence as the prod target's, not a lock);
      3. its database and schema are pgdt_pub and scenario, and the run id in the environment (lake_target.run_id_var) is a UUID;
      4. when it executes, every selected resource carries the tag scenario_lake, and the attached publication database says its current_user is
         pub_scenario_runner (lake_target.login), whose grants and row-level security (migrate_pub_202612211600) are the database's line under all of it. -#}
{% macro pgdt_assert_lake_target() %}
  {% set lake = var('lake_target') %}
  {% if flags.WHICH != lake.command or flags.FULL_REFRESH %}
    {{ exceptions.raise_compiler_error("refusing to run: the lake target runs `dbt " ~ lake.command ~ "` alone, never --full-refresh, not `dbt " ~ flags.WHICH ~ "`" ~ (" --full-refresh" if flags.FULL_REFRESH else "")) }}
  {% endif %}
  {% if env_var('AIRFLOW_CTX_DAG_ID', '') != lake.dag_id %}
    {{ exceptions.raise_compiler_error("refusing to run: the lake target runs only in the Airflow DAG " ~ lake.dag_id) }}
  {% endif %}
  {% if target.database != lake.database or target.schema != lake.schema %}
    {{ exceptions.raise_compiler_error("refusing to run: the lake target writes only " ~ lake.database ~ "." ~ lake.schema ~ ", not " ~ target.database ~ "." ~ target.schema) }}
  {% endif %}
  {% if not modules.re.match(lake.run_id_pattern, env_var(lake.run_id_var, '')) %}
    {{ exceptions.raise_compiler_error("refusing to run: " ~ lake.run_id_var ~ " is not a scenario run id (a UUID)") }}
  {% endif %}
  {% if execute %}
    {% set ns = namespace(others=[]) %}
    {% for uid in selected_resources %}
      {% set node = graph.nodes.get(uid) %}
      {% if node is none or lake.tag not in node.tags %}
        {% set ns.others = ns.others + [uid] %}
      {% endif %}
    {% endfor %}
    {% if ns.others %}
      {{ exceptions.raise_compiler_error("refusing to run: the lake target builds only tag:" ~ lake.tag ~ ", not " ~ (ns.others | join(', '))) }}
    {% endif %}
    {% set who = run_query("select * from postgres_query('" ~ lake.database ~ "', 'select current_user::text')") %}
    {% set got = who.columns[0].values()[0] if (who is not none and who.rows | length == 1) else none %}
    {% if got != lake.login %}
      {{ exceptions.raise_compiler_error("refusing to run: the lake target's " ~ lake.database ~ " session is " ~ got ~ ", not " ~ lake.login) }}
    {% endif %}
  {% endif %}
{% endmacro %}

{#- The pub target (#1439): dbt-duckdb with the publication database attached as its target. It builds the read models of models/pub_build/ for one
    publication run, and nothing else:
      1. the command is `dbt build` (var pub_target.command), with no --full-refresh: a run's rows are replaced, a table never is;
      2. its database and schema are pgdt_pub and pub, and the run id in the environment (pub_target.run_id_var) has seal.RUN_ID's form;
      3. when it executes, every selected resource carries the tag pub_build, and the attached database says its current_user is pub_build_w
         (pub_target.login, db/pub/migrate_pub_202612212000_build_role.sql), whose grants are the database's line under all of it;
      4. when the selection holds a model that writes pgdt_pub, the run is not sealed (the seal row of metadata.build_definition, as
         db/pub/apply_pub.py refuse_if_sealed reads it), and it is in metadata.build_info unless every such model carries the tag
         pub_target.record_tag: the build record (pub_build_info) is written first, as its own step, so a selection holding it and any other model
         that writes pgdt_pub is refused. The stage alone (database memory) writes nothing, so the Operator's parity read against a sealed run may
         select it. -#}
{% macro pgdt_assert_pub_target() %}
  {% set pub = var('pub_target') %}
  {% set run_id = env_var(pub.run_id_var, '') %}
  {% if flags.WHICH != pub.command or flags.FULL_REFRESH %}
    {{ exceptions.raise_compiler_error("refusing to run: the pub target runs `dbt " ~ pub.command ~ "` alone, never --full-refresh, not `dbt " ~ flags.WHICH ~ "`" ~ (" --full-refresh" if flags.FULL_REFRESH else "")) }}
  {% endif %}
  {% if target.database != pub.database or target.schema != pub.schema %}
    {{ exceptions.raise_compiler_error("refusing to run: the pub target writes only " ~ pub.database ~ "." ~ pub.schema ~ ", not " ~ target.database ~ "." ~ target.schema) }}
  {% endif %}
  {% if not modules.re.match(pub.run_id_pattern, run_id) %}
    {{ exceptions.raise_compiler_error("refusing to run: " ~ pub.run_id_var ~ " is not a publication run id (seal.RUN_ID)") }}
  {% endif %}
  {% if execute %}
    {% set ns = namespace(others=[], writes=false, record=false) %}
    {% for uid in selected_resources %}
      {% set node = graph.nodes.get(uid) %}
      {% if node is none or pub.tag not in node.tags %}
        {% set ns.others = ns.others + [uid] %}
      {% elif node.resource_type == 'model' and node.database == pub.database and pub.record_tag in node.tags %}
        {% set ns.record = true %}
      {% elif node.resource_type == 'model' and node.database == pub.database %}
        {% set ns.writes = true %}
      {% endif %}
    {% endfor %}
    {% if ns.others %}
      {{ exceptions.raise_compiler_error("refusing to run: the pub target builds only tag:" ~ pub.tag ~ ", not " ~ (ns.others | join(', '))) }}
    {% endif %}
    {% if ns.record and ns.writes %}
      {{ exceptions.raise_compiler_error("refusing to run: the build record (tag:" ~ pub.record_tag ~ ") is its own step, before the run's build: select it alone") }}
    {% endif %}
    {% set q = "select current_user::text, (select count(*) from metadata.build_info where run_id = ''" ~ run_id ~ "''), "
               ~ "(select count(*) from metadata.build_definition where run_id = ''" ~ run_id ~ "'' and name = ''" ~ pub.seal_name ~ "'' and value = ''" ~ run_id ~ "'')" %}
    {% set got = run_query("select * from postgres_query('" ~ pub.database ~ "', '" ~ q ~ "')") %}
    {% set row = got.rows[0] if (got is not none and got.rows | length == 1) else none %}
    {% if row is none or row[0] != pub.login %}
      {{ exceptions.raise_compiler_error("refusing to run: the pub target's " ~ pub.database ~ " session is " ~ (row[0] if row is not none else 'unknown') ~ ", not " ~ pub.login) }}
    {% elif ns.writes and row[1] != 1 %}
      {{ exceptions.raise_compiler_error("refusing to run: run " ~ run_id ~ " is not in metadata.build_info: load the build record first") }}
    {% elif (ns.writes or ns.record) and row[2] != 0 %}
      {{ exceptions.raise_compiler_error("refusing to run: run " ~ run_id ~ " is sealed, and a sealed run does not change (seal_run.py --rollback first)") }}
    {% endif %}
  {% endif %}
{% endmacro %}

{#- The estimate target (#1389): dbt-duckdb on a file of the state folder, the checks of one estimate run's output before the run is recorded. It writes
    that file alone (the run's area totals and elementary's history) and reads the run's hourly files, so it holds:
      1. the command is `dbt build` (var estimate_target.command), with no --full-refresh: the area totals of past runs are the history the
         run-over-run test reads, appended to and never replaced;
      2. it runs only inside the Airflow DAG estimate_run (estimate_target.dag_id; the same fence as the other targets', not a lock), with the state
         folder set (PGDT_STATE_DIR), which the file and the run's files are under;
      3. its schema is estimate_outputs;
      4. when it executes, every selected resource carries the tag estimate_outputs or is elementary's own, or is a test whose every parent is one. -#}
{% macro pgdt_assert_estimate_target() %}
  {% set est = var('estimate_target') %}
  {% if flags.WHICH != est.command or flags.FULL_REFRESH %}
    {{ exceptions.raise_compiler_error("refusing to run: the estimate target runs `dbt " ~ est.command ~ "` alone, never --full-refresh, not `dbt " ~ flags.WHICH ~ "`" ~ (" --full-refresh" if flags.FULL_REFRESH else "")) }}
  {% endif %}
  {% if env_var('AIRFLOW_CTX_DAG_ID', '') != est.dag_id %}
    {{ exceptions.raise_compiler_error("refusing to run: the estimate target runs only in the Airflow DAG " ~ est.dag_id) }}
  {% endif %}
  {% if not env_var('PGDT_STATE_DIR', '') %}
    {{ exceptions.raise_compiler_error("refusing to run: PGDT_STATE_DIR is not set; the estimate target's file and the run's files are under it") }}
  {% endif %}
  {% if target.schema != est.schema %}
    {{ exceptions.raise_compiler_error("refusing to run: the estimate target writes only " ~ est.schema ~ ", not " ~ target.schema) }}
  {% endif %}
  {% if execute %}
    {% set ns = namespace(others=[]) %}
    {% for uid in selected_resources %}
      {% set node = graph.nodes.get(uid) %}
      {% set ok = node is not none and (est.tag in node.tags or node.package_name == 'elementary') %}
      {% if node is not none and not ok and node.resource_type == 'test' %}
        {% set parents = namespace(all=(node.depends_on.nodes | length) > 0) %}
        {% for p in node.depends_on.nodes %}
          {% set parent = graph.nodes.get(p) %}
          {% if parent is none or not (est.tag in parent.tags or parent.package_name == 'elementary') %}
            {% set parents.all = false %}
          {% endif %}
        {% endfor %}
        {% set ok = parents.all %}
      {% endif %}
      {% if not ok %}
        {% set ns.others = ns.others + [uid] %}
      {% endif %}
    {% endfor %}
    {% if ns.others %}
      {{ exceptions.raise_compiler_error("refusing to run: the estimate target builds only tag:" ~ est.tag ~ " and elementary's models, not " ~ (ns.others | join(', '))) }}
    {% endif %}
  {% endif %}
{% endmacro %}

{#- Schema naming by target, dbt's own hook for it: a model lands in its target's schema (var target_schemas: dev to dbt_dev, prod to
    dbt_prod) and nowhere else, but for the views readers read under their own names (below). A test's default custom schema (dbt_test__audit,
    used only if failures are stored) is folded into the target's schema too, so even stored failures never leave it. The ci, ci_read and verify_read
    targets build nothing (var ci_target and its siblings): each schema is named and never created, and a test that would store its failures is refused.
    Three custom schemas are admitted:
      * a model of this project's folder models/reader_views/ (#1245) lands in the schema it names, one of var reader_schemas (canonical, grid,
        public_data, staging), as it is: the view its readers read under its own name, which dbt owns. On every target the folder is on (not dev,
        dbt_project.yml), so contract C43 sees the same name declared on ci as on prod; only prod builds it. Any other schema, and the same schema on a
        model of another folder or package, is refused;
      * a model of models/pub_build/ may name pgdt_pub's schema pub_internal (var pub_target.internal_schema; #1524, the station roster's internal
        table) or metadata (var pub_target.metadata_schema; #1557, the run's build definitions), whose grants are the database's line; any other
        folder is refused. The folder is on for the pub target alone (dbt_project.yml), and
        dbt names the schema of a disabled node too when it parses, so the clause asks the folder, not the target: a parse of dev, prod or ci
        meets it and builds nothing there;
      * the elementary package's own models (dbt_project.yml, models.elementary) land in the target's schema with the suffix _elementary (dbt's
        default naming of a custom schema), so its run history never mixes with the models production reads. -#}
{% macro generate_schema_name(custom_schema_name, node) -%}
  {%- set schemas = var('target_schemas') -%}
  {%- set is_elementary = custom_schema_name == 'elementary' and node.package_name == 'elementary' and node.resource_type != 'test' -%}
  {%- set is_reader_view = custom_schema_name in var('reader_schemas') and node.package_name == 'pgdt' and node.resource_type == 'model'
                           and (node.fqn | length) > 2 and node.fqn[1] == 'reader_views' -%}
  {%- set is_pub_internal = custom_schema_name in (var('pub_target').internal_schema, var('pub_target').metadata_schema) and node.package_name == 'pgdt'
                            and node.resource_type == 'model' and (node.fqn | length) > 2 and node.fqn[1] == 'pub_build' -%}
  {%- if custom_schema_name is not none and node.resource_type != 'test' and not is_elementary and not is_reader_view and not is_pub_internal -%}
    {{ exceptions.raise_compiler_error("custom schema '" ~ custom_schema_name ~ "' on " ~ node.name ~ ": a model writes only its target's schema") }}
  {%- endif -%}
  {%- if is_reader_view or is_pub_internal -%}
    {{ custom_schema_name }}
  {%- elif target.name == 'lake' -%}
    {{ var('lake_target').schema }}
  {%- elif target.name == 'pub' -%}
    {{ var('pub_target').schema }}
  {%- elif target.name == 'estimate' -%}
    {{ var('estimate_target').schema }}{{ '_elementary' if is_elementary else '' }}
  {%- elif target.name in ('ci', 'ci_read', 'verify_read') -%}
    {%- if node.resource_type == 'test' and (node.config.store_failures or node.config.store_failures_as in ('table', 'view')) -%}
      {{ exceptions.raise_compiler_error("store_failures on " ~ node.name ~ ": the " ~ target.name ~ " target never stores failures; it writes nothing") }}
    {%- endif -%}
    {{ var(target.name ~ '_target').schema }}{{ '_elementary' if is_elementary else '' }}
  {%- else -%}
    {%- if target.name not in schemas -%}
      {{ exceptions.raise_compiler_error("target '" ~ target.name ~ "' has no schema in var target_schemas") }}
    {%- endif -%}
    {{ schemas[target.name] }}{{ '_elementary' if is_elementary else '' }}
  {%- endif -%}
{%- endmacro %}
