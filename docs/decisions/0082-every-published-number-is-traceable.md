# 0082. Every published number is traceable to its decision, its model run and its source data

- Date: 2026-12-16
- Decided by: the project lead: the approving review of this record's pull request (link added at merge); drafted by the Lead
- Status: accepted when the pull request that carries it merges; amended by 0084 ("Mainstream equivalent", first bullet: model
  governance is framed by NIST AI RMF, ISO/IEC 42001 and the METI AI Guidelines)
- Amends:
  - 0049, its Decision table's rows "Dataset definition" and "Lineage": the principle is enforced. One authoritative column per
    attribute in silver, column descriptions carrying unit, grain and concept checked in CI by a standard dbt tool (point 7); lineage
    from dbt and from every production job, with dataset names taken from the dbt manifest (point 3). The rows' sources are unchanged;
    `orchestration/lineage_datasets.py` retires as 0049 already says, and its refusal list is not carried over (point 3);
  - 0080 point 1, in part, "one experiment per engine": an engine's production and calibration runs stay in its experiment, and each
    experimentation workspace has one MLflow experiment of its own (point 5). The registry still holds one registered model per engine;
  - 0080 point 3: what a run logs is extended to every estimate run, experiments included, and gains the image digest, the data snapshot
    ids and the eight KPIs; published outputs carry the run id internally (point 2);
  - 0080 point 4: the characterization baseline joins the promotion gate; a failed invariant that passed on the baseline blocks
    promotion as a guardrail metric does (point 1);
  - 0080 point 8: model risk management gains change control, the model change record, and open findings in the model inventory
    (point 4);
  - 0080, "What retires", the row for `dt/registry/`: each piece is named with its replacement, and the hand-written provenance fields of
    `metadata.build_info` join it (point 2).

## Context

On 2026-12-16 the first outside user of the published data, an analyst, exposed two defects.

1. **PV shape.** Estimated PV has one hourly shape across every substation of a utility area. Both engines allocate one area-summed
   PV curve by capacity: `dt/foundation/compute_pv_regional_fy2024.py` sums the curves of the weather points into one series per area
   (the zero-fit series), and estimate-0.6.5 (`dt/engine/estimate/v6_5/engine.py`) and the substation load engine
   (`packages/substation-load/src/substation_load/pv.py`) take its outer product with each substation's PV capacity. A per-substation
   PV pipeline, each substation on its nearest MSM weather point, was replaced when PV first entered the engine, 2026-07-14 to 17,
   before this repository existed. No record, evaluation or reason was written. The change cannot now be traced, and the effect of
   restoring it on accuracy is unknown.
2. **Capacity.** About 50 columns express six concepts: operating capacity, equipment capacity, the published available capacity a
   utility files, derived hosting capacity, indicative headroom, and a choice made inside an engine's code.
   - The same value carries different names (`opcap_mva`, `opcap_mw`, `op_cap_mw`, `capacity_mw`, `operating_capacity_mw`, the
     API's `capacity`).
   - The same name carries different values (`capacity_mw` is operating capacity in the publication layer and equipment capacity
     first inside the substation load engine).
   - Labels are wrong: `_mva` on values read as MW, and a table comment naming equipment capacity on a column of operating capacity.
   - Some copies are filled by scripts by hand, not derived.
   - The register (`substation_master`) and the canonical roster join only on normalised names (`norm2`); no golden record
     identifies a substation.

   The inventory is in the Lead's state folder (`data_productisation/capacity_inventory_2026-12-16.md`, private).

Both defects are one gap: no published number can be traced to the decision, the model run and the source data that produced it.
Lineage today is partial:
- OpenLineage events reach Marquez from some Airflow tasks only; dbt and the production scripts emit nothing, and the dataset list is
  kept by hand (`orchestration/lineage_datasets.py`);
- MLflow is decided (0080) but estimate runs are not tracked in it; their provenance is homegrown (`dt/registry/`, `metadata.build_info`);
- a change to a model's semantics needs no record and no evaluation;
- 0049's principle, one source for each kind of fact, has never been enforced at the level of a column;
- research runs outside the platform, in separate workspaces with copied data and their own scorers, and its results enter by copying
  code in: #1108 brought the substation load package in byte for byte from its outside repository.

On 2026-12-16, in the Lead session, the project lead directed, paraphrased:
- fix this as a platform, not with a local patch;
- every step is a Pareto improvement: it may break nothing else;
- experiments run inside the platform's dev environment by default;
- prepare a professional environment and a guide, so that a stateless agent starting fresh works to enterprise practice, not academic
  habit.

## Decision

1. **A safety net before any change: the characterization baseline.**
   - The current champion is pinned as one MLflow run, the baseline run, which records:
     - the eight accuracy KPIs from the evaluation harness (`dt/validate/evaluation_harness.py`) on the registered evaluation set, with
       their bootstrap intervals (0080 point 4);
     - golden output samples: the champion's hourly net flow, total demand and PV for a fixed sample of substations stratified by area,
       measurement layer and capacity tercile, with the per-area aggregates `governance/golden.py` records. They are artifacts of the
       baseline run, never files in git: the data stay private (0057);
     - invariant tests over the run's outputs, each a dbt data test or a pytest, whose bounds are set in the pull request that adds the
       test, not here. The first three: PV peak at most a stated multiple of operating capacity at every substation; within an area, the
       PV shapes of substations are not all identical (the share of substation pairs whose hourly PV correlation exceeds a stated bound
       stays below a stated share); every published capacity column carries a unit and a concept.
   - An invariant the champion already fails is recorded in the baseline as a known failure, tied to its open finding (point 4). A known
     failure clears only when a promoted model passes it. The area-wide PV shape is such a failure today.
   - Each `data-platform-X.Y.Z` release names its baseline run and tags its data snapshot: each input's full-content hash, the dbt
     manifest hash and the Parquet export of 0080 point 3, and Iceberg snapshot ids once the inputs live in the lakehouse (0060).
   - Every later candidate is compared with the baseline. A regression is a primary or guardrail metric outside its tolerance (0080
     point 4), an invariant that passed on the baseline and fails, or, for a change claimed byte-identical, any difference from the
     golden samples. A regression blocks promotion.
   - The baseline extends the existing golden reference (`governance/golden.py`) and engine equivalence proof
     (`governance/engine_equivalence.py`); it is not a second mechanism. When a new champion is released, its release pins the next
     baseline.
2. **Model lineage: every estimate run is an MLflow run.**
   - Production and experiment runs alike carry: the git sha and the image digest (tags); the inputs' full-content hashes, the dbt
     manifest hash and the snapshot ids (inputs); every parameter; the derived quantities such as `LF_REAL` and `PLOAD_SCALE` (metrics,
     discipline 5); the eight KPIs from the harness, a TEPCO score marked in-sample; and the DAG run id and OpenLineage run id (tags). A
     run that cannot record one of them stops before it writes an output.
   - Published outputs carry the run id: every output row (0080 point 2), every sealed run of the publication database, and
     `metadata.build_info.run_id` is the MLflow run id. Members still see the dataset version and never the run id (0039 §3, 0049).
   - What each homegrown piece is replaced by:

     | piece | what it records today | replaced by |
     |---|---|---|
     | `dt/registry/fingerprint.py` | a digest of `conf/model`, the sha256 of the engine's required files, the raw-data manifest digest, each input table's row count and latest row | the run's parameters; its git sha and image digest; each input's full-content hash, the dbt manifest hash and the snapshot ids. Its CRLF-normalising file digest, which `governance/golden.py` and `dt/publish/build_record.py` also use, moves to the one reader left in the same pull request |
     | `dt/registry/run_record.py`, `runs.py`, `reproduce.py` | a run's own record, its registration and its replay | the MLflow run; a rerun from its git sha, image digest and data snapshot |
     | `dt/registry/derived.py` | the derived quantities of a run | the run's metrics |
     | `metadata.build_info.main_sha` | the commit checked out when the build ran (`git rev-parse HEAD`) | the champion run's git sha tag |
     | `metadata.build_info.estimate_version` | a version read from the estimate changelog, or the fixed text for an unreleased build | the registered model's name and version, read from the run through the alias |

     Earlier runs' records stay as history, append-only, as 0080 says.
3. **Data lineage: dbt and every production job emit OpenLineage to Marquez.**
   - dbt runs through `openlineage-dbt` in the `pgdt_dbt` DAG (0049 slice 6), with column-level lineage wherever the integration emits
     the column lineage facet.
   - Every production DAG is lineage-enabled. Each task that calls a script (ingest, engine, persist, publish) declares the tables it
     reads and writes as Airflow assets named from the dbt manifest (0049 slice 7), and the OpenLineage provider sends them.
   - `orchestration/lineage_datasets.py` retires when the two emitters cover its list. Its refusal of answer-key names is not carried
     over: lineage is the record of what a run read, truth included (0069 point 2), and Marquez stays internal on loopback. `proprietary`
     names stay refused by the dbt source check (0069 point 4).
   - From a published row, the run id leads to the MLflow run, and its OpenLineage run id to the datasets and columns it read.
4. **Decision lineage: model change control.**
   - A pull request that changes a model's semantics carries a model change record: a short rationale (what changes and why, the
     finding or hypothesis it answers), its issue, and a link to an MLflow evaluation run of the changed model against the
     characterization baseline on the harness. The run carries the pull request's number as a tag.
   - In scope: engine code (`packages/<model>/`, `dt/engine/`), model features (a package's feature preparation), and the dbt models
     that feed an engine (its contracted input models and their parents in the dbt manifest). The check computes the scope from the
     changed paths and the manifest; the author does not choose it.
   - Out of scope: a refactor whose outputs are byte-identical. It links instead an identity run that compares its outputs with the
     golden samples (for estimate-0.6.5, `governance/engine_equivalence.py`, which runs both commits), logged as an MLflow run.
   - This is a gate. Its named harm is a wrong product delivered to a customer, as on 2026-12-16; gates exist only for one-way doors or
     named harm, and this one is the second. It is a text check of the description against the changed paths, a hook of pre-commit's
     manual stage (0074) inside the one required check (0068), so it costs seconds of the pull request path. Its owner is the platform
     role. It retires if model changes stop arriving by pull request. The reviewer judges the record's content; the promotion gate
     judges the numbers.
   - The model inventory is the MLflow Model Registry, one registered model per engine, with each model's card (0080 point 8).
     Undocumented legacy assumptions are registered there as open findings: each an issue, listed in the card's open findings with the
     experiment that would re-validate it. The first is the area-wide PV shape; the next is the engine's capacity choice, which exists
     only in code. A finding closes only with a challenger promoted or rejected under its model change record.
5. **The experimentation workspace, in the dev environment.**
   - An experiment runs in the platform's dev environment on ESI (0051), never in the warehouse of record or in production.
   - Each experiment gets one writable schema, `sandbox_<experiment>`, named from its issue: written only by the experiment's role,
     read-only access to silver and gold through the layer group roles (0065), no write grant on any shared table. A sandbox schema
     holds no data of record: its inputs are derived from silver and gold, its results are logged to MLflow.
   - Retention: a sandbox schema is dropped 30 days after its experiment's last run by the existing retention mechanism (`retention.py`
     in `pgdt-ops`); the rule ships with the workspace (0055 points 1 and 4).
   - One MLflow experiment per workspace. Each variant is a run tagged with its hypothesis, its issue, its data snapshot and its code
     sha, with point 2's record.
   - Every run is scored by the same evaluation harness on the same evaluation set, under 0080 point 4's protocol (development folds
     for selection, the sealed hold-out once per frozen candidate). A score computed by another scorer is not evidence.
   - Promotion is only through the registry: the variant's code merges into its model package by a pull request with its model change
     record, the calibration pipeline registers it at `@challenger`, it runs in shadow in staging, the gate scores it, and an approved
     release moves `@champion` (0080 point 4). Never by copying code, outputs or parameters in from elsewhere (0037's principle).
   - Work outside the platform is allowed only where data may not enter it (the NDA data in `proprietary`), or for exploration before a
     hypothesis exists. Its conclusions count only after a re-run inside, on the harness.
6. **An environment and a guide for a stateless agent.** The enterprise path is made the easy path, in four slices:
   - **the experiment template**: one command creates a workspace with a models-from-code pyfunc skeleton, the MLflow logging of
     point 2, the harness call, the sandbox schema, and a README whose hypothesis and decision fields are those of the experiment brief
     (`docs/charter/templates/experiment-brief.md`), so there is one form;
   - **the guide**, `docs/EXPERIMENTATION.md`: how an experiment is opened, run, scored, recorded and promoted or rejected; it extends
     the experiment protocol of `docs/ACCURACY.md` §3 rather than adding a second one;
   - **a short section in `CLAUDE.md`** that points to the guide;
   - **the check**: point 4's hook also fails a pull request labelled as an experiment that names no issue or links no MLflow run. One
     hook, not two.
7. **The canonical data model: conformed dimensions, medallion layers and a golden record.**
   - **The substation golden record.** `dim_substation` in silver carries a permanent `substation_id` and a crosswalk of every
     external code: the utility's list code, the canonical roster's `national_id` and `roster_no`, and the register's station id. It is
     built by dbt from the register and the canonical roster with match and survivorship rules; a substation the rules cannot match is a
     row of a reviewed exception list, never a name join. An identifier is never reused or derived from a name; a split or a merge
     gives new identifiers linked to their predecessors. Joins on `norm2`, and the register bridge of `validation.station_key_map`
     (`kind='master'`), become joins on `substation_id`.
   - **One authoritative column per attribute** in silver, named `<meaning>_<unit>`, for example `operating_capacity_mw` and
     `equipment_capacity_mw`; the unit in the name is the unit of the value. Every other copy is derived by dbt; hand-filled copies
     retire. The capacity an engine uses is chosen in its contracted input model and named there, not in its code.
   - **Gold derives only from silver**, with silver's names.
   - **Column descriptions are compulsory**: unit, grain and concept, the concept naming a row of `docs/GLOSSARY.md`. CI enforces them
     with dbt-project-evaluator, or dbt-checkpoint where a column-level rule is needed (for example `check-model-columns-have-desc` and
     `check-column-desc-are-same`); the slice names the rules. No homegrown checker. The named harm is the mislabelled column that
     reached a customer; the check is a ratchet that covers each domain as it migrates, so nothing existing turns red.
   - **Published contracts change by versioned deprecation**: the new name is added; the old one is kept for one release, marked
     deprecated (a dbt model version with a `deprecation_date`, `deprecated` in the API's OpenAPI schema, a `deprecated` changelog
     fragment); then it is removed.
   - **The pilot domain** is substation identity and capacity. Then demand, PV, weather and the grid, each migrated strangler-fig style
     under point 1's safety net, compared by the existing strangler macro (`dbt/macros/strangler.sql`). No rung of the station-count
     ladder moves in a migration; a change to one is a change of its own (`docs/DATA_CONTRACT.md` §2).
8. **Measures of data trust.** Five measures: columns per concept, description coverage, contract coverage, lineage coverage, and the
   share of runs tracked in MLflow. One scheduled job computes them from the dbt manifest, Marquez and MLflow and writes them beside the
   KPI tables of 0080 point 5, which the existing Grafana reads (0058). They are reported, never a gate. No new store.
9. **Order.** Point 1, then 2, then 5 and 6, then 3, then 4, then 7; point 8 grows with each. Every step is a Pareto improvement:
   it leaves the characterization baseline, the contracts and every published figure as they were, unless a model change record states
   the movement. The first end-to-end case is the PV shape: the per-substation PV is restored as a challenger in a workspace, scored on
   the harness, and promoted or rejected with a recorded rationale.

## Mainstream equivalent

This is the ordinary control set of a regulated model platform in 2026, each part bought or standard:
- model risk management as 0080 point 8 frames it (SR 26-2 and OCC Bulletin 2026-13, the successors of SR 11-7): a model inventory,
  documentation, change control and effective challenge, the challenge here being the harness, the gate and an independent reviewer;
- Google's MLOps maturity levels: the estimate moves from level 0 (scripts, manual steps, untracked runs) to level 1 (automated
  pipelines, tracked runs, gated promotion), with level 2's continuous delivery of pipelines through 0051;
- the Databricks MLOps "deploy code" pattern: code, not models or results, moves from dev to staging to production, and each environment
  runs it;
- MLflow tracking and the Model Registry (0080); OpenLineage, from dbt and Airflow, into Marquez (0049);
- Kimball conformed dimensions, and a master-data-management golden record with a crosswalk and survivorship rules;
- medallion layering (bronze, silver, gold), as `docs/architecture/model.yaml` already draws the warehouse;
- dbt-project-evaluator or dbt-checkpoint for documentation and naming rules; dbt model versions for deprecation;
- characterization tests (Feathers) for the safety net, and the strangler fig pattern (Fowler) for each migration.

What stays ours: the invariants' bounds, the scope rule of the change check, and the match rules of `dim_substation`.

Not adopted:

| Mainstream | What we use instead | Why not now | Revisit when |
|---|---|---|---|
| A feature store (Feast) | contracted dbt models as features | no online serving (0080) | a consumer needs a model's answer within a request |
| A commercial data catalog (Collibra, Atlan, Alation) or an open one (DataHub, OpenMetadata) | Marquez and dbt docs | they suffice for one team; a second catalogue beside dbt's is what 0049 refused; 0059 point 6 holds a full catalogue | members or a buyer need governed search across datasets |
| An MDM hub (Informatica, Reltio) | `dim_substation` built by dbt | one entity, a few thousand rows, one team | a second mastered entity with its own stewards |
| Model risk management software (ValidMind, ModelOp) | the MLflow registry, the model card and pull requests | one model family; the evidence already lives in MLflow and git | an outside auditor asks for a governance product |

## Consequences

- Every published number leads to a run id, the run to its code, image, inputs and scores, its inputs to their lineage, and the model's
  current form to its change records. A number that cannot be traced this way is a defect.
- The promotion gate of 0080 includes the characterization baseline; a known failure clears only by a promotion.
- Research results enter only as code merged by a pull request and versions promoted through the registry. 0050's open access is
  unchanged: this record decides where an experiment runs and how its result counts, not what it reads.
- `dim_substation` becomes the one identity of a substation; the register and the canonical roster become its sources and retire as
  sources of identity when their readers move.
- No published figure, KPI value or station count changes because of this record; each change it enables arrives with its own model
  change record and release.
- Rules out: code, outputs or parameters copied in from outside workspaces; hand-filled copies of a column; joins on names; a model
  change without a record and an evaluation run; a score from a scorer other than the harness offered as evidence; a homegrown
  description checker; a second lineage list beside the dbt manifest.
- Decisions 0049 and 0080 carry a forward pointer to this record.

## Evidence

- The outside user's report of 2026-12-16 and the project lead's direction the same day, in the Lead session.
- The capacity inventory: the Lead's state folder, `data_productisation/capacity_inventory_2026-12-16.md` (private), a read-only audit of
  origin/main.
- The PV allocation: `dt/foundation/compute_pv_regional_fy2024.py`, `dt/engine/estimate/v6_5/engine.py` and
  `packages/substation-load/src/substation_load/pv.py` at origin/main.
- Pull request #1108 (the substation load package).
- The existing mechanisms extended: `governance/golden.py`, `governance/engine_equivalence.py`, `dbt/macros/strangler.sql`,
  `docs/charter/templates/experiment-brief.md`.
- Decisions 0037, 0039, 0049, 0050, 0051, 0055, 0057, 0058, 0059, 0060, 0065, 0068, 0069, 0074, 0080, 0081.
