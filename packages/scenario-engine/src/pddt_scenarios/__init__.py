"""The scenario platform's spec, its modification-type contract and its modification types (decision 0081).

A scenario is a base case plus a scenario delta. The modules:

- `base_case`: the hourly frame per station a modification reads (`BaseCase`) and what it returns (`Delta`);
- `contract`: the modification-type contract and its discovery through the entry-point group `pddt.scenarios`;
- `spec`: the scenario spec (`ScenarioSpec`), its JSON Schema, its identity (`spec_hash`) and its run cost (`run_cost`);
- `limits`: the spec's input bounds and the per-run cost cap;
- `engine`: `run(base_case, spec)`, a whole spec's modifications composed in order into one scenario delta;
- `d1_added_pv`: D1, added PV;
- `d2_added_load`: D2, added load;
- `d3_added_storage`: D3, added storage;
- `lake`: scenario results as Apache Iceberg tables;
- `tracking`: each scenario run as an MLflow run;
- `pub_source`: the base case of a resolved model version, from its published build.
"""
