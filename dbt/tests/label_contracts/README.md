# The data tests that read labelled data

Contracts C1, C33 and C34 read labelled data: the answer-key membership, the years and rules it is declared under, the holds and the flag on the
measured rows. They move from `governance/check_contracts.py` to dbt (#1230; the decision on #492 of 2026-12-16) as these singular tests, which run
under a separate read-only test identity, never under the production transform role:

```bash
dbt test --target ci_read --select tag:label_tests
```

- **The identity.** The target `ci_read` (`dbt/profiles.yml`) logs in as `pgdt_ci_ro` and sets the role `pgdt_read` on every connection, so the
  session's `current_user` is the read layer. `pgdt_read` reads `validation` and `public_data` (migrate_072, moved to the layer role by 078) and,
  alone, the view `canonical.v_flow_measured_device` (migrate_202612162300). `pgdt_transform`, which builds production models, and its logins
  `dbt_runner` and `dbt_dev_runner` hold nothing on any of them. `dbt/macros/guards.sql` holds the target to `dbt test`, never storing failures,
  as `pgdt_read`, on a read-only session of the development copy (var `ci_read_target`).
- **The selection.** `dbt_project.yml` tags this folder `label_tests` and enables it for the `ci_read` target alone, so no other target has these
  tests: the production `dbt build` of `pgdt_dbt`, the nightly `dbt test` of `pgdt_verify` and the `ci` target's `path:tests/contracts` never run
  them.
- **No dbt source.** The label relations are read by name. A dbt source is a grant to `pgdt_transform` (`dbt/grants.yml` equals the declared
  sources), and `validation` is never opened to it; the declared-table contract C43 leaves out `validation` and every relation catalogued
  `evaluation_only`, which the view is. The estimation input is read through its existing source, `source('public_data', 'flow_estimation_input')`.

| contract | test file | fails (returns a row) when |
|---|---|---|
| C1 | `c01_the_estimation_input_holds_no_answer_key_device_and_no_undecided_or_held_year.sql` | a device of the estimation input is in `validation.flow_truth_membership`; a `(utility, fiscal_year)` of the input has no row in `validation.flow_truth_year` (`input_undeclared`); or one has a row of kind `held` (`held_in_input`) |
| C33 | `c33_the_truth_membership_agrees_with_the_flag_the_rule_and_the_years.sql` | a device flagged `is_lt_truth` is not a member, or a member is not flagged; a TEPCO FY2023 device of scope `KT` or `LL6` is not a member, or a TEPCO FY2023 member is not such a device; a member has no rule with its `rule_version`; a year with members is not declared (a loaded year with no declaration is C1's concern); a year declared `empty` has members; a loaded year declared `derived` or `explicit_list` has none; a kind is unknown or is not its rule's; or the view shows no measured device |
| C34 | `c34_held_devices_are_not_members_do_not_reach_the_input_and_say_why.sql` | a held device is a member, or reaches the estimation input; a hold matches no row of `public_data.flow_measured`; a hold's reason or decider is blank (whitespace or U+3000 alone), or its year is null or outside 2000 to 2100; a hold's year is not declared; a held year's rule has a blank description, or the rule is missing |

That no member reaches the estimation input, the last part of the runner's C33, is C1's first predicate: the input's devices are measured
devices, so the runner counted the same rows twice.

**Retirement checks** (`retirement/`, the same tag and target, by inheritance): before a migration drops a legacy relation of `validation`, a test
here shows that its successor holds every row of it. They are not contracts and replace none (descriptions in `retirement/_retirement.yml`).

| legacy relation | test file | fails (returns a row) when |
|---|---|---|
| `validation.lt_truth_ts` (#1249) | `retirement/legacy_lt_truth_ts_is_covered_by_flow_measured.sql` | a device and hour of the legacy series has no TEPCO row of `public_data.flow_measured` with the same `equipment_id` and `ts`, or one whose flow differs by more than 0.001 MW (a null flow matches only a null); or the legacy series shows no row |

Nothing automated runs these tests yet: the gates workflow's database job has no `ci_read` step, and the production host has no `pgdt_ci_ro`
login for the nightly `pgdt_verify`. Until both exist, `governance/check_contracts.py` keeps C1, C33 and C34 and runs them as before (RUNBOOK,
"The tests that read labelled data").
