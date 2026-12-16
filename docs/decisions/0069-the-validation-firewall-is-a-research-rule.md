# 0069. The validation firewall is a research rule, not a rule of the system

- Date: 2026-12-10
- Decided by: the project lead (ruling of 2026-12-10, carried by issue #727); recorded by an agent job on that issue
- Status: accepted, amended by 0080 (point 1, in part: the hold-out contract's scoring protocol, development folds, a sealed hold-out scored once per frozen candidate and its ledger, returns as the promotion gate; its access fence stays out)
- Supersedes: 0036 and 0012
- Amends:
  - 0003 point 2 (contract C17 and the permission table are no longer the enforcement) and point 3 (the ban on leave-one-out is a research rule);
  - 0006 point 2 (the curtailment exception is recorded in the model card, not in a permission table);
  - 0013 point 3 (the firewall no longer governs PGDT's own estimate as a system rule; pv1 is not an input of the estimate, as before);
  - 0020, the list `FORBIDDEN` and the contract that held it equal to the catalogue (C31); the catalogue's `usage` column stays;
  - 0034, the validation firewall in its "Unchanged" list;
  - 0047, the reserved class `firewall_widening`;
  - 0049, Scheduling and the guardrail, rule 4;
  - 0050 point 3 (the production estimate keeps discipline 1 and C17);
  - 0024 §2, in pgdt-ops: of its two reserved classes, claims remains.

## Context

Since 2026-07-31 the rule "validation data is the answer key" was a rule of the whole system: discipline 1 of `CLAUDE.md`, contracts
C17a to C17c (the estimating side's reachable set, its input provenance and the checker's self-test), C31 (the list `FORBIDDEN` equal to
the catalogue), the hold-out contract of decision 0036 and its §7 checks, a reserved review class `firewall_widening`, Edit and Write
denials in the agent workflows, and a source check in dbt. It held for every engine, registered or not, and for every DAG task and dbt
model. Keeping data that scores a model out of what trains it is a property of each model and of its evaluation, and a platform-wide
gate made every change to the platform answer a modelling question.

## Decision

1. **The validation firewall is a research rule.** No validation data in a class R engine, no cross-validation (leave-one-out and similar)
   that consumes truth, the hold-out contract of decision 0036 and its §7 checks, and contract C17 leave the system. They bind research
   work as its method, not the platform.
2. **Data-leakage control lives with each model.** A model's card names the inputs it learns from (`docs/MODEL_CARD.md` for the
   published estimate), its evaluation set is registered with it, and lineage (OpenLineage) shows what a run read.
3. **Deleted with the rule**: C17a to C17c and C31, `governance/firewall_scope.py` and its self-test, the provenance debt list, the
   hold-out contract document, the class `firewall_widening` and every path and approval condition it held, the agent workflows'
   firewall denials and publish refusals, and the explanations that stated the rule.
4. **Unchanged**: the validation schema and `dt/validate`; the catalogue's `usage` column and the truth membership (decision 0020) with
   contracts C1, C32 to C34, which define the published model's input and its evaluation set; the engine class (R, S, F or W) as
   registry metadata that a claim names; the published-figures rule (`docs/key_numbers.json`); every rule about the NDA data
   (`proprietary`, contracts C12 and C13, the dbt source check, which now names that schema only) and the frozen baseline, which issue
   #728 takes up; and every number of the estimate.

## Mainstream equivalent

Data-leakage control in the model lifecycle (model risk management): a model card naming the training data, an evaluation dataset
registered with the model version, and data lineage from the orchestrator and the transformation tool (OpenLineage). Platforms do not
carry a global firewall between training and evaluation data; they record per model what was used.

## Consequences

- The contracts number 29. The no-database job runs fewer contracts, and no change to the platform is refused for reaching a table the
  estimate could read.
- A change to what the published model reads is a model change: it shows in the model card and in lineage, and a change to
  `public_data.flow_estimation_input` or to `validation.flow_truth_year` stays the project lead's (standing orders, SO-7 part D).
- The declared-table contract (C43) leaves out a relation the catalogue marks `evaluation_only` or `source`, since dbt holds no grant on
  it, in place of the list `FORBIDDEN`.
- The published estimate is unchanged: its inputs are the ones its model card names.

## Evidence

The project lead's ruling of 2026-12-10, carried by issue #727. `docs/MODEL_CARD.md`; `governance/check_contracts.py`;
`dbt/tests/contracts/c43_every_relation_is_declared_or_on_the_baseline.sql`; `dbt/firewall_check.py`.
