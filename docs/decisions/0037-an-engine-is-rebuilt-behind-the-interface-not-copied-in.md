# 0037. A new engine is rebuilt behind the engine interface, not copied in

- Date: 2026-10-24
- Decided by: project lead (the direction); the procedure was drafted by the lead assistant and is approved by the reviewer (decision 0035)
- Status: accepted, amended by 0080 (points 2, 4 and 6: the engine keeps the scikit-learn estimator API and is logged as an MLflow pyfunc, the package is the clean-room repository restructured, every run is an MLflow run, and promotion passes 0080's gate and moves an alias; the principle of rebuilding, never copying, stands)
- Amends:
  - 0017 point 2 (estimation-method work stays stopped) and point 5 (the estimation scientist has stopped), for the intake of one class R method;
  - 0034's "Unchanged" line that estimation-method work stays stopped, for the same intake.

## Context

On 2026-10-24, in the Lead session, the project lead said, paraphrased:
- a new distribution-substation demand estimation method, developed in a separate agent session, is nearly finished;
- the professor has approved it to become the project's official engine;
- the code in that session is not clean, and if PGDT has no mainstream framework to receive it, bringing it over would spread that quality through the project;
- so the code and the framework should be brought to industry-mainstream level first.

The procedure below is the lead assistant's answer to that direction.

The audit behind decision 0034 found the current engine wired into the pipeline rather than plugged in: persist imports `dt.engine.estimate.v6_5` directly, consumers select results by a literal run name, and about twenty modules import helpers from the v6_5 package. A second engine copied in today would be wired in the same way, beside the first.

## Decision

1. **The seam comes first.** The engine interface and registry ([#235](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/235)) and C17's entry set derived from the registry land before any code of the new method merges. The champion reads ([#236](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/236)) and the web emitter ([#239](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/239)) land before its output reaches a shared table. This is decision 0034's order; this record makes it the gate for the new method rather than a queue position.
2. **The method is rebuilt, not copied.** The source session's code is a reference specification, not a contribution.
   - The method is written again as a package under `dt/engine/`, behind the interface: `fit` is its calibration inside TEPCO, and `predict` is its national allocation for a year.
   - The package is named for the method, never for a version (decision 0026). The name enters `docs/GLOSSARY.md` before it enters code.
   - Its parameters live in its registry entry. Derived quantities are computed on every run and recorded, never configured (discipline 5).
   - Nothing is imported from the source session, and no file of it is committed.
   - Decision 0013's exemption does not apply. That exemption covers a method another researcher owns, reproduced with its own calibration; a method rebuilt here becomes PGDT's own estimate and is held to PGDT's firewall.
3. **Parity is proven, not asserted.** The source session hands over its outputs for FY2024, its inputs' checksums, its run configuration, and a selection statement: every dataset and station set it used to choose a structure, a parameter, a threshold or a stopping point (not only to fit), and which scores it looked at while choosing. They are kept outside git, because they are per-station estimates: in `PGDT_state/intake/` on the host, beside the repository, and pinned by sha256 in the intake pull request. A parity test compares the rebuilt engine's output with them: exactly, or within a tolerance stated and justified in that pull request. A difference that the tolerance does not cover is explained, or the rebuild is wrong. A difference that follows from a choice re-derived inside TEPCO (point 6) counts as explained when the pull request names the choice and shows the difference comes from it.
4. **The package meets the repository's standards on entry.**
   - `ruff check` and `ruff format` are clean.
   - Tests run under pytest, with at least 80% line coverage of the package measured by pytest-cov.
   - It is type-checked once the platform adds a type checker to `requirements_lock.txt`; the tool is chosen in that pull request.
   - No absolute path, no workspace outside this repository, and no constant typed in from a commit message or a chat.
   - Every fit logs its run id, configuration, input checksums and metrics to the tracking server ([#249](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/249)).
5. **Its class is declared and checked.** The intake pull request declares the engine class (decision 0036). C17 runs over it through the registry, and C17's self-test covers the new package's registry entry: removing the entry from the reachable set must fail the check. If any path reaches a measured flow or an examiner statistic outside the calibration area, the engine is class S, and it waits for the hold-out contract (decision 0036, point 5). As class R it is bound by `docs/REJECTED.md`: a component recorded there as failed enters only with the new evidence that file asks for.
6. **It enters as a challenger.**
   - The Validator scores it against estimate-0.6.5 on the same evaluation set and with the same metric. The claim names the baseline tag and the denominator (decision 0026).
   - A choice made with a measured flow or an examiner statistic outside the calibration area in view is answer-key information, even when it arrives as configuration. Each such choice is either re-derived inside TEPCO in the rebuild, or the engine is class S (point 5) and waits for the hold-out contract. The Validator reads the selection statement before any score of this engine is claimed, and rules on which stations remain a valid evaluation set. A score on stations that influenced a choice is not reported as a challenger score.
   - Its runs stay out of the shared tables and the publication database until every consumer selects by champion (decision 0034).
   - The project lead approves its promotion to champion. Promotion is released as a new `estimate-X.Y.Z` tag with a changelog entry.
   - `docs/key_numbers.json` changes only with that release.
7. **The estimation scientist restarts for this intake.** A new session holds the seat under its charter (`docs/charter/roles/estimation-scientist.md`). That session does the rebuild; the source session does not. The platform engineer owns the interface, the registry, the tracking server and the firewall's scope. The estimation scientist owns the package and the parity test.

## Mainstream equivalent

This is a reference implementation ported behind a stable interface and checked by characterisation tests, the usual way a research prototype moves into a production codebase. Its parts are the scikit-learn estimator convention, a model registry with champion and challenger aliases (MLflow), and a quality gate in CI. None of it is new. The project's addition is that the firewall's scope follows the registry, so an engine cannot enter by a path the checker does not see.

## Consequences

- Platform's [#235](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/235) moves ahead of the publication-database work that is not yet open. Branches start now. Pull requests follow the fill chain already in the gate, because the seam's merge and its engine-equivalence run need the database.
- [#237](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/237) (moving the shared helpers out of v6_5) needs the estimation seat's consent. Restarting the seat also settles [#196](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/196), the formatting of the estimation-owned files.
- The source session's handover is a short list: outputs, input checksums, run configuration, the selection statement (point 3), and a written description of the method. Nothing else is needed from it.
- The method's own record, which names it and states what it changes against estimate-0.6.5, is the estimation scientist's, as decision 0017 requires of every new method.
- Ruled out: copying the source code into `dt/`; naming the package or a table for a version; merging the method before the seam; any of the method's output in a shared table before the champion reads land.

## Evidence

- Decision 0034, and `PGDT_state/lead/roadmap_realignment_audit_2026-10-22.md` (the wiring found by the audit).
- Issue [#249](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/249) (the target architecture), [#235](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/235) to [#239](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/239) (the seam), [#196](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/196) (the vacant estimation seat).
- Decision 0036 (engine classes and the hold-out).
