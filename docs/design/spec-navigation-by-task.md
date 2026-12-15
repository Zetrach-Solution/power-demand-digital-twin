# Spec: navigation by task ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) point 5, option 5B)

Owner: product designer. Builder: product engineer. Status: spec for the build the project lead approved on 2026-11-06 (section 1 of the [#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) combined proposal, second in the PM's order). Frame: `docs/design/wireframes/ux_options_1136.png`, point 5 (synthetic data only).

## Today

`web/src/modules.ts` lists nine entries: Overview `/`, net-flow map `/map`, indicative headroom `/headroom`, PV `/pv`, supply-demand balance `/balance`, register `/register`, validation account `/validation`, data and sources `/data`, about `/about`. `/pv`, `/balance` and `/validation` render `StubPage` ("in preparation"). A buyer who clicks any of the three ends on an unfinished page, and rank 1 of the ranking points at the validation page.

## The change

**Container superseded 2026-11-13.** The five entries, their order, the redirects, the no-empty-pages rule and the in-page tabs below stand. The row of top tabs is replaced by the rail of `spec-shell-control.md` section 2: the rail carries the same five: Overview, Headroom map, Net-flow analysis, Data and Docs (the page heading is Documentation). Headroom map and Net-flow analysis are two rail items on one map route, each opening it on its layer; Stations is the first tab of Data. Where this spec says "tab" for a top-level entry, read "rail item".

Five entries, ordered as a buyer works: look, understand why, check, take away, read. The five entries are one row of top tabs under the title bar at every width ([Zetrach-Solution/power-grid-dt-history#1235](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1235)). An entry appears only when its page has content. Data is the fifth tab and is marked current on `/data` and its tabs.

| # | Entry (EN / JA) | Route | Holds | Replaces |
|---|---|---|---|---|
| 1 | Overview | `/` | what this is, how fresh; one card for each of the other four entries | Overview |
| 2 | Headroom map | `/headroom` | the indicative headroom map and its station card; the method link in the corner | Indicative headroom |
| 3 | Net-flow analysis | `/map` | the net-flow map, typical day, duration curve; PV and demand as series (the series selector already exists) | Net-flow map; PV and balance entries leave the tabs |
| 4 | Data | `/data` | two in-page tabs: *Stations* (the register; becomes the grid in step 5 of the order) and *Download* | Register; Data and sources (download part) |
| 5 | Documentation | `/docs` | in-page tabs: *Method*, *Validation* (only once it has content), *Sources and terms*, *About* | Data and sources (sources part); About; Validation account |

The order of the tabs is the order above. Entry 2 comes before entry 3 because the December demo is the headroom map.

## Rules

1. **No empty pages in the tabs.** A module declares `hasContent`; the tabs and the Overview cards render only entries where it is true. `StubPage` is not reachable from the tabs. Old routes (`/pv`, `/balance`, `/validation`, `/register`, `/about`) redirect: `/pv` and `/balance` to `/map` with the series preselected, `/register` to `/data`, `/about` and `/validation` to `/docs`, so a saved link does not land on the catch-all. A redirect from `/validation` while the Validation tab is hidden lands on the Documentation landing tab with one line of copy (copy key `Documentation, validation pending`): the validation account is not published yet, and the Method tab says what is checked. The line is shown only on that redirect, never in the tabs.
2. **Tabs live in the page, not in the top row.** Data has two and Documentation up to four. **A second row of tabs is drawn only where there are two or more, and it is the quieter level**: 36 px high (the top row is 45), smaller text, a neutral underline for the current tab, **and on a phone a tap target of at least 44 px** (the drawn row stays 36 px; the tappable area is taller than it looks), so the two rows read as primary and secondary. A tab is a URL segment (`/data/download`, `/docs/method`), so a link opens on the tab.
3. **The Validation tab is hidden until it has content**, so a build without the accuracy panel shows Documentation with Method (and Sources and terms, About where they have content) and no second Validation entry. Where the build serves the panel it is that tab (spec-accuracy-panel.md).
4. **The method link** is in the corner of both maps next to the legend and opens `/docs/method`. Until the method page exists (step 4), the link is not drawn rather than pointing at an empty tab.
5. **Overview cards**: four cards, each a sentence of a task the person can do ("Find where a connection could fit", "Find the substations whose net flow is negative, and when", "See a substation's hours and typical day", "Compare net flow, PV and demand"), each opening the page that does it, with the view preselected where the task needs one, so a task can open the same entry as another. **Laid out two by two** (one column on a phone), equal size, never an orphan in a grid of three. **A different icon on each card** (see 7). No card for a task whose page is not shown.
6. **Phone (390)**: the same row of tabs. Where the labels do not fit (English), the row scrolls sideways, the current tab is scrolled into view and the next tab's edge shows as the cue; labels are always visible (no icon-only), 44 px targets. The active entry is marked by weight and an underline, not colour alone.
7. **Icons** (on the Overview cards, one per card; the tabs carry text only): the lucide set, four different icons: Gauge (headroom), TrendingDown (negative net flow), Zap (a substation's hours), ChartLine (compare series).

8. **Footer**: one line on a desktop, the caveat in full width at the page's foot, with the method link at its end (the PM's rows `Footer, line` and `Footer, method link`); on a phone, one line clipped with "Details". It never takes three lines at 11 px.

## Strings and glossary

"Headroom map" and "Net-flow analysis" are built from the glossary's own terms (the glossary reserves the utility's own available-capacity figure and the measured flow quantity, so "capacity map" and "flow analysis" would collide). **"Data" and "Documentation" are new.** Both enter `docs/GLOSSARY.md` in the same PR that changes the navigation (writer consent on the blob; the PM or I own the row). The tab names *Stations*, *Download*, *Method*, *Validation*, *Sources and terms* are checked against the glossary by the PM before the strings go in; strings are served from the database, and the Japanese labels are written in the copy rows of the build PR with the PM's glossary check.

## Acceptance (Playwright, ja and en, 1440 and 390)

1. The row shows exactly five tabs in the order above, Data current on `/data`; none opens "in preparation".
2. Every old route redirects as listed; no route renders `StubPage`.
3. `/data` opens on Stations, `/data/download` on Download; `/docs` opens on Method (once it exists) or Sources and terms (until then); a Validation tab is absent.
4. Overview shows four cards in a two-by-two grid, each with its own icon, each opening its entry.
5. The method link is absent on both maps until the Method tab exists, then present and opening it.
6. Phone: at 390 the row fits without wrapping (Japanese) or scrolls with the current tab in view (English); the active state is not colour alone. A second tab row is 36 px and appears only with two or more tabs.
7. Perception statement with screenshots.

## Not in this change

No new page content (the register grid is step 5, the method page step 4, the accuracy panel step 6 of the order); no second map; no change to the colour scale.

## Open for the PM

Confirm the tab names against the glossary, and the redirect of `/validation` to `/docs` while the Validation tab is hidden.
