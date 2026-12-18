# Experimentation

How an experiment is opened, run, scored, recorded, and promoted or rejected (decision 0082 points 5 and 6; decision 0080 point 4).
This is the experiment protocol: `docs/ACCURACY.md` §3 ranks the candidates and points here. Terms are the glossary's:
experiment brief, experimentation workspace, experiment template, sandbox schema.

## Open

1. Write the experiment brief as a GitHub issue: copy `docs/charter/templates/experiment-brief.md` from its first rule down, and
   label the issue `kind/build` and `experiment`. Everything down to the decision rule is filled in before the first run, and the
   decision rule is not edited after it.
2. Read `docs/REJECTED.md` first. The brief's *Prior evidence* names every entry that touches the idea and what is new this time.
3. On a branch of its own, render the workspace with the experiment template (Copier):

   ```bash
   .venv/bin/python -m dt experiment new --issue <n> --slug <short-name> --hypothesis "<the claim in one line>" --engine <package>
   ```

   It writes `experiments/<n>-<short-name>/`:
   - `model.py`: the variant, an MLflow model from code with its signature;
   - `run.py`: the run, its record and its score;
   - `dbt_vars.yml`: the sandbox schema `sandbox_<n>`, as the dbt variable `sandbox_schema`;
   - `README.md`: the brief's sections, read from the brief template when the workspace is rendered.

   The workspace stays on its branch. Its folder never merges to main; its results live in MLflow.

## Run

- In the platform's dev environment on ESI (decision 0051), never against the warehouse of record or in production.
- Inputs derive from silver and gold through `dt/db`. The only schema an experiment writes is its sandbox schema, which holds no data
  of record. `load_evaluation_set` in `run.py` loads the registered evaluation set by name (`EVALUATION_SET`, `evaluation_set@<version>`,
  `dt/validate/evaluation_set.py`); `read_truth`, which reads its members' truth and capacity, is the one function the experiment writes
  besides the variant. `run` refuses truth that is not the set's members over its period, and tags the run with the set.
- The variant changes the one factor the brief names (*The change*); everything else is held at the champion.
- Each variant is one run:

  ```bash
  MLFLOW_TRACKING_URI=<the dev tracking server> .venv/bin/python experiments/<n>-<short-name> --data-snapshot <id>
  ```

## Score

- Only the evaluation harness scores (`dt/validate/evaluation_harness.py`, through `evaluation_mlflow.evaluate`, which `run.py`
  calls), on the registered evaluation set. A score from another scorer is not evidence.
- Selection (structure, parameters, thresholds, stopping) uses the development folds only. The sealed hold-out is scored once per frozen
  candidate. A candidate changed after its hold-out scoring is a new candidate.
- The brief's budget holds: at most its number of iterations, or its date.

## Record

- One MLflow experiment per workspace, `experiment-<n>`. Every run carries the tags `hypothesis`, `issue`, `data_snapshot` and
  `git_sha`, the harness's tags (`kpi_set`, `evaluation_protocol`, `model_uri`, `evaluation_set_digest`), the evaluation set's
  (`evaluation_set`, `evaluation_set_version`, `evaluation_set_run_id`) and the eight KPIs.
- The issue's *Result* section lists the run ids and links the runs at close.
- A pull request labelled `experiment` names its issue (`#<n>`) and links an MLflow run (the run's URL or `runs:/<run id>`).
  `python -m dt change-record` checks this against the pull request in the GitHub event (`GITHUB_EVENT_PATH`). No gate runs it yet;
  the reviewer checks the record by hand until a gate does.

## Close

- **Adopt.** The variant's code merges into its model package (`packages/<engine>/`) by a pull request with its model change record. The
  calibration pipeline registers it at `@challenger`; it runs in shadow in staging; the promotion gate scores it; an approved release
  moves `@champion` (decision 0080 point 4). Never by copying code, outputs or parameters in from elsewhere.
- **Reject.** An entry in `docs/REJECTED.md`: the claim, the runs, and the decision rule that rejected it.
- **Park.** The issue states what would decide it, and stays open.

## Outside the platform

Only for data that may not enter the platform (`proprietary`), or for exploration before a hypothesis exists. Its conclusions count
only after a re-run inside, on the harness.
