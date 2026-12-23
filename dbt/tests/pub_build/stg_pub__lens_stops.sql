-- The stops of the lenses that read the stage and the run's table (#1609), as the retired loader's read-back held them: one row per problem, and the build
-- stops before pub_lens_unit and pub_lens_frame merge anything. The stage raises on every other stop of dt/publish/lens.py.
--   * per lens, unit_index is not 0 to n-1, each once, or a unit_key is held twice: the frames' columns are the units by unit_index;
--   * the stage's frames are not exactly the two lenses by net, pv and demand, or a frame's length is not 2 bytes x the hours of the run's fiscal
--     year (the run's build record's fiscal_year, macros/fiscal_calendar.sql) x the lens's n units;
--   * a unit of the run's pub.lens_unit that the stage does not hold, by lens and unit_index: the merge deletes nothing (pub_build_w holds no DELETE on
--     pub.lens_unit), so it would stay, served (a stray). The remedy is the run's discard by the Operator (seal_run.py --discard deletes the
--     run's lens rows with its record, after the later tables' rollbacks), then the run built again.
-- The run's units are read from the attached table itself, not through the model, so this test runs before the models are built.
{{ config(tags=['pub_after_series']) }}
{%- set pub = var('pub_target') %}
{%- set run_id = env_var(pub.run_id_var, '') %}
{%- set year_bytes = '2 * ' ~ fiscal_year_hours(pub_run_fiscal_year(pub, run_id)) %}

with units as (
    select lens, unit_index, unit_key from {{ ref('stg_pub__lens') }}
),

lenses as (
    select lens, count(*) as n from units group by lens
),

want as (
    select l.lens, v.variable
    from (values ('municipality'), ('prefecture')) as l (lens)
    cross join (values ('net'), ('pv'), ('demand')) as v (variable)
),

frames as (
    select lens, variable, octet_length(frame) as bytes from {{ ref('stg_pub__lens_frame') }}
)

select 'stg_pub__lens: unit_index is not 0 to n-1, each once' as problem, lens, null as unit
from units
group by lens
having count(distinct unit_index) <> count(*) or count(unit_index) <> count(*) or min(unit_index) <> 0 or max(unit_index) <> count(*) - 1
union all
select 'stg_pub__lens: a unit_key is held twice', lens, unit_key
from units
group by lens, unit_key
having count(*) > 1
union all
select 'stg_pub__lens_frame: the frames are not exactly two lenses by net, pv and demand', coalesce(w.lens, f.lens), coalesce(w.variable, f.variable)
from want as w
full join frames as f on f.lens = w.lens and f.variable = w.variable
where w.variable is null or f.variable is null
union all
select 'stg_pub__lens_frame: the length is not 2 x the year''s hours x the lens''s units', f.lens, f.variable
from frames as f
left join lenses as l on l.lens = f.lens
where l.n is null or f.bytes <> {{ year_bytes }} * l.n
union all
select 'the run''s pub.lens_unit holds a unit the stage does not', t.lens, cast(t.unit_index as varchar)
from {{ pub.database }}.{{ pub.schema }}.lens_unit as t
where t.run_id = '{{ run_id }}' and not exists (select 1 from units as u where u.lens = t.lens and u.unit_index = t.unit_index)
