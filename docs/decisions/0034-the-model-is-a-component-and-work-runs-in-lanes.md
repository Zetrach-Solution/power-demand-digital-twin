# 0034. The estimation model is a pluggable component, and the work runs in lanes that route around a blocked one

- Date: 2026-10-22
- Decided by: project lead
- Status: accepted, amended by 0036 (the validation firewall in "Unchanged" is re-scoped to engine classes; estimation-method work may resume for classes S and F) and by 0069 (the validation firewall leaves "Unchanged": it is a research rule) and by 0080 (point 1: the engine registry becomes the MLflow Model Registry, with the aliases `@champion` and `@challenger`)
- Amends:
  - 0017 point 2: estimation-method work stays stopped, but the seam a new method needs is built now;
  - 0019 §5's ordering, in 0019's own numbering, of Phase 4 (serving) after Phase 3
    (engines on the grid): it becomes a parallel lane;
  - the roadmap's "What to do first" and its Tier 3 rows, in the roadmap's numbering:
    Phase 3 (frontend v2), Phase 4 (agentic) and Phase 5 (products, scenarios), plus the
    opening line of Phase 2 (operations);
  - 0033's header line "Nothing else in either document changes", as far as this record
    reaches.

## Context

On 2026-10-22, in the Lead session, the project lead said that the roadmap agreed some
weeks earlier has parts that no longer make sense, because the future changes with
reality. Their reasoning, paraphrased:
- the professor has not settled the final estimation method;
- one stalled workbench must not stall the whole project;
- the estimate-0.6.5 model, the national explorer's model, can stand as the baseline;
- the digital twin can be modernised around it now;
- when a new model idea arrives, it plugs into a pipeline that is already built.

A worktree's next action does not depend on one fixed path. Treating it as if it did is
part of why Phase 1 waited for 2027-01 until decision 0033.

They also noted that knowledge the lead assistant fixed in its own memory weeks ago is
invisible to them now. A plan held only in an agent's memory cannot be steered.

A read-only audit the same day (`PGDT_state/lead/roadmap_realignment_audit_2026-10-22.md`)
found the model wired into the pipeline rather than plugged in:
- persist imports `dt.engine.estimate.v6_5` directly;
- consumers select results by a literal run name;
- about twenty modules import shared helpers from the v6_5 package.

It also found deferrals whose reasons have lapsed.

## Decision

1. **The model is a component.**
   - Persist calls one engine interface, resolved through a registry entry.
   - estimate-0.6.5 is the champion. A new method is registered as a challenger beside it
     and is compared against it under the validator's metric, as decision 0026 requires.
   - Every consumer reads the champion run, never a literal run id, and a contract fails
     on a literal run id.
   - **The champion is one national method by default.** The registry can hold a champion
     per area only as a mechanism. A per-area method still needs the method-uniformity
     test (a method is adopted only where it applies to a majority of areas) and the
     project lead's approval. This record is not a licence for per-area methods.
   - **The validation firewall follows the registry.** Removing persist's static import of
     `dt.engine.estimate.v6_5` must not shrink C17's reachable set. That is the failure of
     2026-08-01, when the checker narrowed and passed. So:
     - every registered engine, champion or challenger, is on the estimating side;
     - C17's entry set (`governance/firewall_scope.py`) is derived from the registry;
     - C17's scope check fails if a registered engine is outside the reachable set;
     - its self-test proves that.
     The seam does not merge before this holds.
   - **Challenger output stays out of shared tables.** A challenger's runs stay out of the
     shared single-source tables and out of the publication database until every
     consumer selects by champion, the web repository's emitter included. CLAUDE.md
     records that today the emitter does not filter by run id, and a trial run would
     double its figures.
   - Shared helpers move out of the v6_5 package into `dt/core`.
   - This is platform work and starts now. It changes no estimate: `governance/engine_equivalence.py`
     must show the champion's output unchanged.
2. **Lanes, not phases.**
   - Only a needs-output dependency blocks: B consumes A's artefact.
   - An ordering that someone stated ("A before B") records its reason and date. It lapses
     when the reason does.
   - A blocked lane is routed around with a baseline or an interface, never waited on.
3. **Plans are visible and dated.**
   - Every roadmap commitment lives in the repository or a GitHub issue, stating when it
     was decided, by whom and why, never only in an agent's memory.
   - At each release the lead assistant marks the commitments whose reason no longer
     holds, and lists them for the project lead.
4. **What this unblocks, not what it schedules.**
   In the roadmap's numbering:
   - Phase 3 (frontend v2) is current work as grid-0.6.0.
   - Phase 4's report pipeline over the API may start once its endpoints exist.
   - Phase 5's scenarios on the champion model are no longer blocked; only a prediction
     interval on an estimate still waits on its ruling.
   - When each lane starts remains a priority call.

## Unchanged

- Estimation-method work itself stays stopped under 0017. The seam is built; no new
  method is.
- The validation firewall (C17), the NDA line, the single source of published figures
  and the frozen Paper A baseline.
- How a challenger becomes the champion: a claim of improvement names its baseline tag,
  its denominator and the validator's metric (CLAUDE.md, decision 0026). The project lead
  approves it.

## Consequences

- The platform engineer files and builds the seam: engine interface, registry entry,
  champion reads, helper move, and the literal-run-id contract.
- `docs/PRODUCTIONIZATION_PLAN.md` follows this record and 0033 in its English rewrite
  (issue [#234](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/234)).
- The team state's queue is renormalised to the lanes and the 0033 workstreams.
