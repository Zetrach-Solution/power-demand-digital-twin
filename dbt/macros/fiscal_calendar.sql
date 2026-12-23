{#- The hours of a fiscal year (April to March), from the calendar, never a constant (#1397): 24 times the days from 1 April of `fy` to 1 April of the
    next year, so 8,784 in a year that holds 29 February. `fy` is any SQL integer expression, a literal or a column; the expression is DuckDB and
    PostgreSQL alike (make_date, and a date less a date is a number of days). dt/core/fiscal_calendar.py is the same rule in Python;
    tests/unit/test_fiscal_calendar.py runs this macro in DuckDB and holds the two equal. -#}
{% macro fiscal_year_hours(fy) -%}
cast(24 * (make_date(cast(({{ fy }}) as integer) + 1, 4, 1) - make_date(cast(({{ fy }}) as integer), 4, 1)) as integer)
{%- endmacro %}
