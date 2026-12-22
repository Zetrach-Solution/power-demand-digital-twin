{#- elementary's test materialization (#1389), adopted for the DuckDB adapter alone: elementary records each test's result and an anomaly test's
    metrics through it, and the run-over-run test of models/estimate_outputs/ reads those metrics as its history. dbt 1.8 and later take a package's
    override of a built-in materialization only when the root project adopts it, which is this file (elementary's documented install step); adopting
    it by adapter leaves every Postgres target on dbt's own test materialization, where elementary stays off (dbt_project.yml, models.elementary).
    The DuckDB targets are lake, which has no test; pub, whose tests (tests/pub_build/) stay on dbt's own, as elementary is off there; and estimate,
    the one target that takes elementary's. -#}
{% materialization test, adapter='duckdb' %}
  {% if target.name == 'estimate' %}
    {{ return(elementary.materialization_test_default()) }}
  {% else %}
    {{ return(dbt.materialization_test_default()) }}
  {% endif %}
{% endmaterialization %}
