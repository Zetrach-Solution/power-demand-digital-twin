# Spec: Monitoring, a platform function with its own rail entry ([#318](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/318))

Owned by the product designer. Written 2026-11-17 from three inputs: the project lead's ask ([#318](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/318): validation is a wall of text; make it a platform Monitoring function with its own left-nav entry, status and numbers first, explanation on demand), the Lead's benchmark (`PGDT_state/lead/research/monitoring_benchmark_2026-11-17.md`, product documentation read as text, no live screens), and two rulings: the PM's on disclosure and names, and the Validator's on what an accuracy figure may and may not carry (`PGDT_state/validator/accuracy_panel_claims_2026-11-10.md`, and the Validator's reply on [#318](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/318) of 2026-11-17). The cards of `spec-accuracy-panel.md` stand; this file moves them and adds a first screen in front of them.

## What the benchmark gives, and what it cannot be used for

The mainstream (Dagster, DataHub, Monte Carlo, Soda, Great Expectations, Statuspage, Grafana, Carbon, Dynatrace) agrees on: one rolled-up status per asset, worst component wins, Unknown a state of its own; status by shape, colour and label, at most five levels; a counter with its denominator; a table of one row per asset with one status per check family; an as-of date on every view; explanation on demand, never on the first screen. That is adopted for **pipeline health** (freshness and checks).

It is **not** adopted for accuracy. The Validator's ruling: no colour or shape level grades a value (no Healthy/Warning/Critical on a ratio, a correlation or a CV-RMSE), because the key holds no such band and a pass line would be invented; no pooled national figure; no shaded band on a trend; no top-n, no sort, no station list; no comparison across builds without a named baseline and the project lead. Elementary's weighted health score and Arize/Bigeye's worst-slice lists are out for the same reasons. Where the benchmark's section 4 conflicts with the Validator, the Validator wins; the differences are in "What this replaces in the report's section 4" below.

## Where it lives

A sixth rail entry, **Monitoring** (the project lead's instruction), route `/monitoring`. Slot: group "Look up", after Data and before the Foot group; icon `ListChecks`; label from the PM's glossary row. The reserved-slot table of `spec-shell-control.md` section 3 gets this row. On a phone the bottom bar keeps its five task entries and Monitoring is the first item under "More" (the rule that a sixth and later entry goes under "More" already exists); **one choice for the project lead, not decided here:** the alternative is to put Docs under "More" and keep Monitoring in the bar.

Views (tabs under the page heading, in this order; the PM's words): **Status** (the default), **Validation**, **Data freshness**, **How to read**. Routes `/monitoring`, `/monitoring/validation`, `/monitoring/freshness`, `/monitoring/how-to-read`. `/docs/validation` redirects to `/monitoring/validation`; the Validation tab leaves Documentation, and `spec-accuracy-panel.md` "Where it lives" is amended in the same change (it said the Validation tab of Documentation and "not a top entry"). The project lead asked for the first-level entry on 2026-11-17 ([#318](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/318): validation becomes a Monitoring function with its own new left-menu entry, status and numbers first).

## The Status view (the first screen)

Numbers and status only. **No sentence carries a number and no prose appears on this screen**; a definition is a tooltip or a link to "How to read". Top to bottom:

1. **As-of strip.** "Estimate built {date}" and "Period: FY2024", as the product's footer already words them. Nothing else: no release tag, no run or build id, no scorer (decisions 0038 and 0039).
2. **Two pipeline-health tiles, side by side** (Grafana stat style: label, one large value, the status mark, the denominator):
   - **Data freshness**: the worst-of status over the sources, with "{n} of {N} sources current". The status words are those of `freshness.md`; the two-column rule stands: what is loaded and what is published are shown beside each other, never merged into one verdict.
   - **Checks on the integrity of publication**: "{n} of {N}" with the status mark. **Only publication-integrity checks are counted**: the served figures equal the recorded ones, and the files and counts are as built. No accuracy or validation check is counted, because a status mark with a pass count beside the coverage grid would read as "the estimates passed". The label and its tooltip say so in words, and the tooltip says the count does not speak to how close the estimates are to measurements. Which checks count is set by the Validator and Platform; the member never sees the list. The PM words the label and the tooltip and the Validator rules them.
   These two tiles are the only place on the page where a status mark appears.
3. **The validation coverage grid.** One row per area, fixed north to south (Hokkaido, Tohoku, Tokyo, Chubu, Hokuriku, Kansai, Chugoku, Shikoku, Kyushu, Okinawa) in both languages, whatever the data; no sort, no filter, no control that reorders. Columns, in this order: area; state (words); whole-station n; partial n; months compared. The two n columns are separate and never summed in a cell. Where an area has no station-level truth (Hokkaido) its two n cells say so in words, never "0" and never a dash alone: a "0" reads as "compared, none matched". A row opens the area card (below).
   - **State** is words with a neutral shape of one hue for every state, derived by **one rule computed in code from the key rows, never typed per area**, in this order: `validation_panel.calibration_area` true gives "calibration area"; otherwise `station_level_truth` false gives "no station-level truth"; otherwise whole-station n greater than 0 gives "compared with measurements"; otherwise partial n greater than 0 gives "partial comparisons only" (today Chubu, Chugoku, Hokuriku, Kyushu and Shikoku; they never read "compared with measurements" unqualified). Four states. "Checked against the area total only" is not a state: every area has the area total, which is a block of the card. No state has its own colour and none is drawn as better or worse than another.
   - **Small counts** follow the key: below `validation_panel.min_for_median` the cell reads the count only ("1 comparison"); below `validation_panel.small_count_below` the n is bold with the small-count words. Neither threshold appears as a number in the UI.
   - **The Tokyo row** carries the calibration mark from `validation_panel.calibration_area` (true only for TEPCO) with the glossary's calibration words, and its figures are never set beside another area's as like with like.
   - **Every column header has a one-line tooltip**; the measures themselves are one click away. The tooltip of "months compared" adds: not the same stations as the two n columns (it is the n of the monthly-ratio basis, every station the estimate covers, not the register basis).
4. **A link to "How to read"** and nothing else of text.

**Matched stations** are shown in the grid as the two n columns, on the register basis (5,968), split by area. A total, where one is stated, is computed in code from the published per-area rows, never typed, and never as one pooled "validated" figure; the split between the calibration area and the rest is shown as the two figures, not as a share.

## The area card (one click from a grid row)

A side sheet (a bottom sheet on a phone) holding the area card exactly as `spec-accuracy-panel.md` section 2 specifies: whole-station block, partial block set apart, monthly ratio, area total. Added here and nothing else:
- The monthly ratio is the **median and the range of twelve values, drawn as a range**; no trend line with a shaded band (it would read as a pass zone).
- The capture band is stated in words, "inside the published band" or "outside it", with a neutral shape and the same hue for both states (Okinawa keeps its caveat). It is a check against a published range, not a grade.
- Figures in ink, tabular, with their basis, n and scope on every figure (FY2024, all hours or twelve months); no verdict word anywhere.

## The Data freshness view

The member build shows: a table with one row per source and the columns source, last fetched (date), coverage period (FY), expected cadence, status (freshness.md's words) and "Published by the utility (checked by hand)" (whether the fiscal year is listed on the utility's own page, with the date a person checked it; `freshness.md`'s "Published" and "Not published yet" rows). The last column sits beside the loaded coverage and never reconciles with it: a year can be unpublished while one hour of it is loaded, and the page shows both; and the same publication-integrity count as the Status tile, with the same label and tooltip. Sources are listed in a fixed order, not by status.

The **internal build** (the data team's console) adds, in this order: the build history as a row of status boxes, the row counts against expected, the contract-check list, and the lineage strip (ingest, canonical, engine, publication database, API) painted with the rolled-up status. None of these is drawn in the member build: they carry run ids, internal counts on the rungs of the station-count ladder, and the names of checks that would tell a member what proprietary data exists. The member text says "checks", never "contract".

## The status mark (pipeline health only)

At most five levels, each shape plus colour plus label, negative first, a consolidated group taking the worst: for example Ideal / Good, Neutral (with a slash: unknown, undefined, inactive), Warning (triangle), Critical (diamond), by the design systems' pattern (Carbon, Dynatrace). **Unknown is its own state** and never reads as healthy. The band edges are generated by Platform into `docs/key_numbers.json`; the front end only maps a band to a token. The token names are `status-ok`, `status-neutral`, `status-warn`, `status-critical` (a new token group, defined in `tokens.reference.css` in the change that builds this). This palette is used on the two tiles and on the Data freshness table and nowhere else: **no accuracy cell, card or figure ever carries it**, and the diverging data scale is never used for status.

## What this replaces in the benchmark's section 4

| Benchmark proposal | Here |
|---|---|
| As-of strip with release tag | build date and year only |
| National median monthly-ratio counter with the 0.85 to 1.06 span | removed: pooled, and the span is across areas |
| Health grid of four measures by ten areas with status per cell | a coverage grid of counts and state words; the figures are one click away on the card |
| "Calibration area, not graded" | the glossary's calibration words on the Tokyo card; nothing is graded anywhere |
| Monthly trend with the band shaded | a range of twelve values, no shading |
| Pipeline summary and view with build history, row counts, contract list, lineage | member: freshness and the check count; the rest internal only. Freshness stays internal while dt/core/disclosure_rules.py holds `freshness` back (until the Validator rules on its keys and band edges) |
| Tab "Accuracy" | "Validation" (the PM's name); "accuracy" alone is on the Validator's forbidden list |
| "Overview" as the first view | "Status" (Overview is the rail's first entry) |

## Phone

One column. The two tiles stack, the grid becomes one row per area (name, state words, n) that opens the sheet, the area card is a bottom sheet, the tabs become a segmented control under the heading (four segments: the labels must fit one line each in both languages or the control scrolls horizontally). 44 px targets below 1100 px.

## Slots (for the PM's copy rows)

`monitoring.nav` (the rail label), `monitoring.tab.status`, `.validation`, `.freshness`, `.how_to_read`; `monitoring.asof.built`, `monitoring.asof.period`; `monitoring.tile.freshness.label`, `.count` ("{n} of {N} sources current"), `monitoring.tile.checks.label`, `.count`, `.tooltip`; `monitoring.grid.col.area`, `.state`, `.whole_n`, `.partial_n`, `.months`, each with a tooltip row; `monitoring.state.compared`, `.calibration`, `.no_truth`, `.partial_only`; `monitoring.grid.n_no_truth` (the words in the n cells where there is no station-level truth); `monitoring.status.ok`, `.neutral`, `.warn`, `.critical`, `.unknown`; `monitoring.freshness.col.source`, `.fetched`, `.period`, `.cadence`, `.status`; `monitoring.band.inside`, `.outside`; `monitoring.read_more` (the link to How to read). Wording is the PM's; the Validator rules the accuracy rows.

## Acceptance (Playwright, ja and en, 1440 and 390, light and dark)

1. The rail has six entries on desktop and tablet; on a phone the bar has five and Monitoring is under "More"; `/docs/validation` redirects to `/monitoring/validation`.
2. The Status view contains no paragraph: every text node outside tooltips, links and the labelled cells is a label, a value or a state word; and no figure appears without its denominator or scope.
3. The grid has ten rows in the fixed order in both languages with the data shuffled in a test, and the state column is derived by the single rule above (a test feeds mixed cases: calibration, no truth, whole n greater than 0, whole n 0 with partial n greater than 0); there is no sort or filter control; the two n columns are separate cells; Hokkaido's n cells carry words, not "0"; the Tokyo row carries the calibration mark and no other row does.
4. The status palette appears only on the two tiles and on the Data freshness table; a test fails if any accuracy cell, card or figure takes a `status-*` token or a colour that varies with a value.
5. The as-of strip contains the build date and the year and no other token (no release, run, build or scorer string).
6. The checks tile counts only publication-integrity checks (a test fails if a check tagged accuracy or validation is in its count) and its label and tooltip say so. No page of Monitoring contains: a pooled national figure, a shaded band, a sort, a station name or list, a "better than" comparison, or a verdict word (the banned list of the Validator's ruling).
7. Member build: no build-history, row-count, contract-list or lineage element is in the DOM; internal build: all four are.
8. Walked beside the project lead's picked frame, headed, by the designer, with the tool named.

## Open

- The project lead: the phone choice (Monitoring in "More" or Docs in "More").
- The PM: the glossary terms and slot rows, including "Waveform correlation" if the card keeps that label (the Validator asks for the glossary entry first).
- Platform: the status band edges for freshness and the checks, generated into the key.
