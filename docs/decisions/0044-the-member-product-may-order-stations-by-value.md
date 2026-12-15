# 0044. The member product may order stations by value

- Date: 2026-11-18
- Decided by: project lead (Lead session, 2026-11-18 JST; recorded below)
- Status: accepted when the project lead approves the pull request that carries this record

## Context

The member product carried a rule that no page ranks, sorts or lists stations by a value: no top-n, no sort control on a value column, no ordered list of substations by headroom or net flow. The rule lived in the design specs (`docs/design/`), in product copy notes and in the PM's banned-word list. It was cited to decisions 0033 and 0038, but neither record carries it; the citation was the specs' own.

The post-demo modules ([#327](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/327)) include a siting view that has to say which substations to choose for a given total of storage or data centres. That is an ordering by value by nature, and the rule blocked it. On 2026-11-18 the project lead retired the rule ([#325](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/325)).

## Mainstream equivalent

The hosting-capacity maps that grid operators publish ("hosting capacity" in their own usage, not this project's term) let the reader narrow and order substations by value. Elia's grid hosting capacity map (https://www.elia.be/en/customers/connection/grid-hosting-capacity) filters substations by a minimum connection capacity in MW. Ordering is an ordinary part of a screening tool.

## Decision

1. **Ordering by value is allowed in the member product.** A page may sort, filter by a value threshold and show the first n stations of an order by any stored value, headroom included.
2. **The eligibility rule stays.** A list sorted by a data value never leads with an ineligible station, such as one whose series is the area fallback (`docs/design/information-architecture.md` rule 2b). This is what makes a value-sorted list safe.
3. **The indicative framing stays.** Headroom remains an indicative screening bound: not a connection decision, not a recommendation of where to connect, not hosting capacity and not available capacity. A view still never sums headroom.
4. **An order by headroom carries its caveat** (the Validator's ruling on [#325](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/325), part b):
   - the list's header or key says once that the order is of indicative values and carries their error, that stations close in value are not ordered with any confidence, and that the order is not a ranking of where to connect;
   - no rank number or result word ("No. 1", "best", "top N"); the position in the list is the only rank shown;
   - the order states its denominator: only stations with a value for the chosen side are in it, and the ones without a value are counted and shown as having none, never placed last as if lowest;
   - the line that hourly values are not validated, and the operating-capacity basis, stay beside it.
5. **What the retirement does not reach** (part c): no "best" mark, label or colour; no difference mark between two selected stations, and "higher" or "lower" cues only as a sort direction; no sort or filter on a validation figure (`spec-accuracy-panel.md`), and no ordering by a validation figure or a held-out truth value; the counted-set denominators, the operating-capacity definition and the forbidden-word list in strings are unchanged.
6. **The old rule goes everywhere in the same change set.** The specs ([Zetrach-Solution/power-grid-dt-history#1583](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1583)), the PM's copy notes and banned-word list, and the code and tests that enforce the old rule are changed by their owners; nothing is left disabled in place.

### What this supersedes

| ruling | where | scope |
|---|---|---|
| Validator, 2026-10-22: indicative headroom is "never a ranking of places to connect" | `docs/GLOSSARY.md`, indicative headroom row | in part: only for ordering. The row is reworded to keep the screening-bound meaning, not deleted |
| Validator, 2026-11-07: nothing in the list orders or filters by headroom | `docs/design/workbench-controls.md` | in full, for the member product |
| Validator, 2026-11-10: no best, higher, lower or difference mark | `docs/design/workbench-controls.md` | in part: a plain order (sort arrow, position in the shown list) is allowed; the rest stays, as in point 5 |

## Consequences

- The Product Designer removes the rule from the specs ([Zetrach-Solution/power-grid-dt-history#1583](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1583)). The PM removes it from the copy notes and has removed the ranking words from the banned-word list. The Product Engineer changes the checks in code that forbid sort or rank controls.
- No ranking feature is built before the December demo. This record only removes the block.

## Evidence

- The project lead, Lead session, 2026-11-18 JST: the rule may be retired, so that a siting and investment view can name the substations it picks. Paraphrased in English, because repository text is English only.
- The Validator's ruling on what this supersedes: https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/325#issuecomment-6982347931
- Issue [#325](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/325); specs change [Zetrach-Solution/power-grid-dt-history#1583](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1583); post-demo modules [#327](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/327).
