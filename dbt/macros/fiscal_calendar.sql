{#- The hours of a fiscal year (April to March), from the calendar, never a constant (#1397): 24 times the days from 1 April of `fy` to 1 April of the
    next year, so 8,784 in a year that holds 29 February. `fy` is any SQL integer expression, a literal or a column; the expression is DuckDB and
    PostgreSQL alike (make_date, and a date less a date is a number of days). dt/core/fiscal_calendar.py is the same rule in Python;
    tests/unit/test_fiscal_calendar.py runs this macro in DuckDB and holds the two equal. -#}
{% macro fiscal_year_hours(fy) -%}
cast(24 * (make_date(cast(({{ fy }}) as integer) + 1, 4, 1) - make_date(cast(({{ fy }}) as integer), 4, 1)) as integer)
{%- endmacro %}

{#- The fiscal year a publication run's build record holds (metadata.build_info.fiscal_year of the attached pgdt_pub, #1924), as a scalar subquery: the
    stop tests of tests/pub_build/ hold every series to 2 x fiscal_year_hours(pub_run_fiscal_year(pub, run_id)) bytes. `pub` is var('pub_target'). -#}
{% macro pub_run_fiscal_year(pub, run_id) -%}
(select b.fiscal_year from {{ pub.database }}.{{ pub.metadata_schema }}.build_info as b where b.run_id = '{{ run_id }}')
{%- endmacro %}
