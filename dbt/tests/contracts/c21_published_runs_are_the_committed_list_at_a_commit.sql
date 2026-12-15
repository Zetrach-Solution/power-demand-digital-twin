-- Contract C21, the warehouse half: every published run names the commit of the code that made it, and the published runs are the committed list
-- (dbt_project.yml, var c21_published_run_commits), run by run and commit by commit. The repository half, that each commit of that list is in this
-- repository, in the archived history (governance/provenance_archive.txt) or on the debt ledger (governance/provenance_debt.txt), is a unit test,
-- tests/unit/test_provenance_archive.py, which reads the same list: together they say that the code of every published run is somewhere we hold, or
-- is a debt we have written down. Why it exists: on 2026-07-31 the published estimates named commits that were in no repository of ours.
-- A commit is a lowercase hexadecimal object name of 7 to 40 characters: the run register keeps the abbreviated name git printed when the run was
-- made (the ten runs of record name 1d94c52, artifacts/validation/h0/run_manifest.json), so a full name alone would fail every published run.
-- The runs are read through the view v_published_run_commit (migrate_086: run_id and git_commit of the published rows of the run register), so an
-- unpublished run never reaches this test; that filter is pinned by the migration and tests/unit/test_migrate_086.py. This test and that unit test
-- are C21's only form (#492).
-- The same predicate judges inline VALUES rows first, as strangler_tolerance_selftest.sql does, so a predicate that stops biting fails the test: a
-- NULL commit, a name with a letter beyond f, one of 6 characters, one in upper case and one of 41 are each one violation; an abbreviated and a full
-- name none.
-- Returns one row per failed self-test case, one per published run with no well-formed commit, one per published run the list does not hold at its
-- commit, one per run of the list that is not published at its commit, and one when no run is published (the test would be looking at nothing).
with self_test_rows (test_case, run_id, git_commit) as (
    values ('null commit', 'r', null::text),
           ('not hex', 'r', 'g1d94c5'),
           ('too short', 'r', '1d94c5'),
           ('upper case', 'r', '1D94C52'),
           ('too long', 'r', '1d94c5218dca8cd44b0bc99d4ea331e66db61b04a'),
           ('abbreviated', 'r', '1d94c52'),
           ('full', 'r', '1d94c5218dca8cd44b0bc99d4ea331e66db61b04')
),
expected (test_case, violations) as (
    values ('null commit', 1), ('not hex', 1), ('too short', 1), ('upper case', 1), ('too long', 1), ('abbreviated', 0), ('full', 0)
),
judged_rows as (
    select test_case, run_id, git_commit::text as git_commit
    from self_test_rows
    union all
    select null, run_id::text, git_commit::text
    from {{ source('canonical_provenance', 'v_published_run_commit') }}
),
judged as (
    select test_case, run_id, git_commit,
           coalesce(git_commit !~ '^[0-9a-f]{7,40}$', true) as not_a_commit
    from judged_rows
),
self_test as (
    select e.test_case, e.violations as expected, count(*) filter (where j.not_a_commit) as found
    from expected e
    left join judged j on j.test_case = e.test_case
    group by e.test_case, e.violations
),
published as (
    select run_id, git_commit
    from judged
    where test_case is null
),
committed (run_id, git_commit) as (
    values
    {%- for run_id, commit in var('c21_published_run_commits').items() %}
        ('{{ run_id }}', '{{ commit }}'){{ "," if not loop.last }}
    {%- endfor %}
)
select 'the self-test does not bite' as failure, test_case, null::text as run_id, null::text as git_commit, found as n
from self_test
where found <> expected
union all
select 'a published run names no commit, or not a hexadecimal object name of 7 to 40 characters', null, run_id, git_commit, 1
from judged
where test_case is null and not_a_commit
union all
select 'a published run is not on the committed list at its commit', null, p.run_id, p.git_commit, 1
from published p
where not exists (select 1 from committed c where c.run_id = p.run_id and c.git_commit = p.git_commit)
union all
select 'a run of the committed list is not published at its commit', null, c.run_id, c.git_commit, 1
from committed c
where not exists (select 1 from published p where p.run_id = c.run_id and p.git_commit = c.git_commit)
union all
select 'no run is published', null, null, null, count(*)
from published
having count(*) = 0
