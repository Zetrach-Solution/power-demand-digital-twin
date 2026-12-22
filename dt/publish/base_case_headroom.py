"""The step of the DAG scenario_run with `base_run` (tier 1, decision 0081 point 7): a published build's base case headroom, planned by
`dt.publish.headroom.plan_base_case` from what pgdt_pub holds of the build and written to scenario.base_case_headroom, from which dbt's
stage stg_pub__headroom builds the served headroom of pgdt_pub (#1671; RUNBOOK.md, step 6).

It is a module of its own, apart from `dt.publish.headroom`, because the API imports that module and the API image holds neither the lake nor the
published base case's source (decision 0081 point 5.2, tests/unit/test_api_closure.py).
"""

import argparse
import sys

from dt.publish import headroom


def main(argv=None, *, source=None, catalog=None):
    """Reads the published build's headroom inputs as pub_scenario_runner (`PubBaseCaseSource.headroom_inputs`), plans them with
    `headroom.plan_base_case` and writes the plan to the Iceberg table scenario.base_case_headroom (`pddt_scenarios.lake.write_headroom`). A build
    the table already holds is refused (exit 1), and nothing is written. `source` and `catalog` are injectable; by default the DSN file of
    PGDT_PUB_DSN_RUNNER_FILE and PyIceberg's own configuration."""
    from pddt_scenarios import lake
    from pddt_scenarios.pub_source import PubBaseCaseSource

    parser = argparse.ArgumentParser(
        description="write a published build's base case headroom to the lake"
    )
    parser.add_argument("--base-run", required=True)
    args = parser.parse_args(argv)
    if not headroom.BASE_RUN.fullmatch(args.base_run):
        parser.error(
            f"refusing base run {args.base_run!r}: letters, digits, dot, underscore and hyphen only, 1 to 64 characters"
        )
    source = source or PubBaseCaseSource.from_env()
    inputs = source.headroom_inputs(args.base_run, headroom.DEFINITIONS)
    plan, counts = headroom.plan_base_case(inputs)
    if catalog is None:
        from pyiceberg.catalog import load_catalog

        catalog = load_catalog()
    try:
        written = lake.write_headroom(catalog, args.base_run, inputs["model_version"], plan)
    except ValueError as e:
        print(f"refused: {e}", file=sys.stderr)
        return 1
    print(
        f"base run {args.base_run} ({inputs['model_version']}): {len(plan)} stations, {written} rows written to "
        f"{'.'.join(lake.HEADROOM_TABLE)}; with a reverse value {counts['reverse']}, with a load value {counts['load']}, "
        f"reverse by layer {counts['by_layer']}; as_of {inputs['as_of']}",
        file=sys.stderr,
    )
    return 0
