# Spec: the method page ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) point 4, ranked first by the panel)

Owner of the shape: product designer. Owner of the words: the PM (copy), the Validator (anything about what is checked or how far it can be trusted). Builder: product engineer. Status: spec for the build the project lead approved on 2026-11-06 (section 1 of the [#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) combined proposal, fourth in the PM's order). Every figure on the page comes from `docs/key_numbers.json` or the build's own record, never typed; this spec carries placeholders only.

## Why

A buyer pays for a number they can defend to someone else. Without a page that says how the indicative headroom value is made, the value is a screenshot; with it, the value is a source. Utility publishers all put the screening-guide statement and the method on or beside the map; the benchmark found no Japanese publisher that states any validation.

## Where it lives

The Method tab of the Documentation entry (see `spec-navigation-by-task.md`), route `/docs/method`. The method link in the corner of both maps (and in the station card's basis block) opens it. A PDF of the same page is offered from the page's header, versioned (below). Until the page has content, no link to it is drawn.

## The page, in order

One column, readable at 390 px and printable on A4 from the same markup. Every section is a heading and short paragraphs or one list; no table wider than the column.

1. **What this value is** (the unmissable sentence, set apart at the top): a screening bound; the utility's own connection study decides. Copy key `Method, screening sentence`. It is the same sentence that sits in the card's caveat; one source.
2. **The formula in words**: how the indicative headroom value at the share of hours in `headroom.share_of_hours` (`docs/key_numbers.json`; the copy fills it, it is never typed) is formed from the operating capacity and the estimated hourly net flow, in one short paragraph and one worked line with placeholders (‹capacity›, ‹flow›, ‹value›). No equation image.
3. **The inputs**: whose operating capacity and its as-of date; the net-flow estimate and its build date; the basemap and boundaries source. Each is a line saying what the input is, its date from the build, not typed; the full source list with each source's date read and terms of use is the *Sources and terms* tab, which the inputs section points to (copy key `Method, inputs, sources`). A member build carries no provenance block and names no release, estimate version or run id (`dt/api/disclose.py` bars them from every member response); an internal build may add the run label.
4. **The statistic over the hours**: the share-of-hours position (from `headroom.share_of_hours`, filled by the copy) and what it means for a reader ("the value is available at least that share of the hours of the year"; the Validator words this), the direction of the two directions (load, generation), and the treatment of hours with no estimate.
5. **The criteria list**, as two short lists with the same heading style: *Included*: the transformer's thermal limit, at the substation (not at feeder level). *Not included*: line thermal limits, feeder level, voltage, protection, fault level, N-1, limits upstream of the substation, capacity already reserved in the utility's connection queue. The list is the point; it is never collapsed.
6. **Who it is for, and who it is not**: one data-centre and battery sentence. The distribution bound screens small and edge loads and battery charging; hyperscale sites connect at extra-high voltage above distribution substations. Copy key `Method, data centre sentence`; the PM owns the words.
7. **How far it can be trusted**: the checked-against statement. It is a block of key-numbers rows in the Validator's words (copy keys under `Method, trust`), including, where both exist, the comparison with the utilities' published available capacity: agreement, direction and size of the difference. That comparison is shown to members only when the Validator approves it (it is not claimed yet, [Zetrach-Solution/power-grid-dt-history#1195](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1195)), and it never feeds the estimate (the model card names what does). Where the Validator has no approved row, the block says what is not yet claimed and does not fill the space. Decision 0004 point 3: no hourly or daily accuracy claim until the project lead approves a metric for that grain.
8. **Freshness**: the refresh statement and the build date, each from the build, as the card shows it. A member build shows no release version; an internal build may add the run label.
9. **Licence and use**: the licence for internal and commercial use and the named role's sign-off on the method, if the PM and the project lead have decided one; otherwise this section is not drawn.
10. **Contact**: where to send a question about the method.

Sections 7 and 9 are drawn only when their rows exist. A section with no content is omitted, not shown empty.

## The versioned PDF

The page header carries "Download as PDF" with the build date in the file name pattern the build uses for exports (`‹product›_method_‹build date›.pdf`; no release or run id, as in every member file). The PDF is rendered from the same page at build time, so the two cannot disagree. It carries the screening sentence on its first page and the build date in the footer of every page.

## What the page never does

- It states no figure that is not a key-numbers row or a build record. It carries no accuracy claim the Validator has not approved.
- It shows no measured value at a station held back for checking, and names no held-back station.
- It does not say "capacity" where the glossary reserves the utility's own available-capacity figure; it uses the glossary's terms.
- It uses no proprietary data and implies none.

## Acceptance (Playwright, ja and en, 1440 and 390)

1. `/docs/method` renders the sections in the order above; sections 7 and 9 are absent when their rows are absent, and no empty heading appears.
2. The screening sentence is the first block and is identical to the card caveat's source string.
3. Every figure and date on the page equals its source row (key numbers or build record); a test compares them. A member build shows no release, estimate version or run id anywhere on the page or in its PDF.
4. The corner link on both maps opens the page; with no page content, no link is drawn.
5. The PDF exists for the current build, its name carries the build date, its first page carries the screening sentence, and its footer carries the build date. Neither carries a release or run id.
6. At 390 no horizontal scroll; the criteria lists stay visible without a tap.
7. Print view (A4) shows the same sections and no navigation chrome.
8. Perception statement with screenshots.

## Open

- Words for sections 2, 4, 6, 9, 10: the PM. Section 7 and the share-of-hours sentence: the Validator.
- Whether the licence and sign-off (section 9) exist before the demo: the PM and the project lead.
- New glossary rows, if the words need a term the table lacks: the PM, before prose.
