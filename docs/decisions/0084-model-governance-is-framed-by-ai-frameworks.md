# 0084. Model governance is framed by NIST AI RMF, ISO/IEC 42001 and the METI AI Guidelines

- Date: 2026-12-18
- Decided by: the Lead, under epic #1122 (its item "Model governance vocabulary: NIST AI RMF, ISO/IEC 42001 and METI AI Guidelines, not
  SR 26-2", red team of 2026-12-15); drafted by an agent job (issue #1284)
- Status: accepted. [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session).
- Amends:
  - 0080 point 8, its framing: the model's governance is stated in the three AI frameworks below, not in US bank supervision. The three
    work items, the model card as the record and the uncertainty plan stand;
  - 0082, "Mainstream equivalent", its first bullet: the model inventory, documentation, change control and effective challenge are
    named by the same three frameworks. Point 4 (change control, the model change record, open findings) stands.

## Context

0080 point 8 framed model governance by the Federal Reserve's and the OCC's guidance on model risk management, with the NIST AI RMF
only as the vocabulary for an AI model, and 0082 repeated that framing. A reviewer from an enterprise or the Japanese public sector
audits against AI frameworks, not against US bank supervision; the model card's "Governance" section already maps the project to
them (#1148).

## Decision

1. **Model governance is framed by three AI frameworks**: NIST AI RMF 1.0 and its four functions (Govern, Map, Measure, Manage);
   ISO/IEC 42001:2023, the AI management system, and its Annex A control areas; and the METI AI Guidelines for Business and their
   common guiding principles.
2. **0080's three work items are named as functions**: conceptual soundness under Map and Measure; ongoing monitoring (0080 point 5)
   under Manage and Measure; outcomes analysis (0080 point 4) under Measure.
3. **The model card holds the governance crosswalk**: one row per existing control the card's framework tables name, and one per gap they
   evidence, with its path, its NIST AI RMF function, its
   ISO/IEC 42001 Annex A area, its METI principle and its status (`docs/MODEL_CARD.md`, "Governance").
4. This record decides vocabulary only. It adds no control, tool or check.

## Mainstream equivalent

NIST AI RMF 1.0 with NIST's published crosswalk to ISO/IEC 42001, and the METI AI Guidelines for Business, the frameworks an AI system
is audited against in 2026. Model risk management (MRM) is the banking term a finance reader may bring; its three elements map to the
functions of point 2.

## Consequences

- The glossary's row for model risk management names this record and the three frameworks, and calls MRM bank supervision's vocabulary.
- The bodies and Evidence of 0080 and 0082 are unchanged; they keep their citations as history.
- A gap in the crosswalk stays a gap until a control closes it; this record closes none.

## Evidence

- Epic #1122; issue #1284; #1148 (the model card's "Governance" section); decisions 0080 point 8 and 0082.
