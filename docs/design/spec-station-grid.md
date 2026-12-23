# Spec: the station grid ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) point 6, option 6B)

Owner of the shape: product designer. Builder: product engineer; the export route is Platform's. Status: spec for the build the project lead approved on 2026-11-06 (section 1 of the [#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) combined proposal, fifth in the PM's order). Frame: `docs/design/wireframes/ux_options_1136.png`, point 6 (invented names and values only). Every count, name and value in this spec is a placeholder.

## Today

The register is a printed table of four columns and the first rows only: no filter, no sort, no export, no way back to the map. A screening starts from the list, and the export is the buying act: the panel's walk-away point for four archetypes.

## The change

The register becomes a data grid on the *Stations* tab of the Data entry (`/data`, see `spec-navigation-by-task.md`), with the *Download* tab beside it. A row opens the same card as the map: one selection, one card.

### Columns

Default set, in order; a column chooser adds or removes the rest, and the choice is kept in the URL.

| Column | Notes |
|---|---|
| Station | name, with the stable station key on a second line in a muted small size |
| Area | utility area |
| Municipality | |
| Operating capacity | with its unit; its note ("Grid, column, operating capacity, note") is a line above the grid at every width, as are the headroom statistic and the card's caveat |
| Headroom, load direction | indicative headroom, the value at the share of hours the copy fills from `headroom.share_of_hours` in `docs/key_numbers.json` (never typed); the hatched no-value state where there is none |
| Headroom, generation direction | same |
| Caveat | a short fixed phrase per row (the card's caveat key), never free text |

**Tier:** the grid has no tier column, no tier filter and no tier label (Validator's answer, confirmed by the Lead, 2026-11-07). **Subject to disclosure review, not committed here:** the held-back designation. The Validator and Platform decide whether the grid may show it and in what words (decisions 0033, 0038, 0039). A held-back station never shows a measured value in any column, and the grid never names why one is held back beyond the ruled designation.

### Behaviour

1. **All rows, virtual scrolling.** Not the first rows only; the row count is shown above the grid with its denominator and the build date (copy key `Grid, count`; the number is the build's, never typed).
2. **Filters** in a bar above the grid, each a chip that opens a small control: area, prefecture, municipality, voltage. One status filter is allowed, reverse-flow side only: "has a value / no value", with no threshold; its count comes from the same served set as the map, so it equals the legend's and the strip's count. There is no filter or label by tier (above), estimate layer, series basis or strict rank eligibility, and no "has a load value" filter on a member build (it would be the basis marker under another name). Filters combine with "and". A filter chip shows its current choice. "Clear all" is one action.
3. **Filter to the current map view** (benchmark addition): a toggle that limits rows to stations inside the map's visible extent; it is off by default and states its state on the chip.
4. **Search** by station name or key, one box, applied with the filters.
5. **Order.** The default order is area, then station key. Any column can sort, ascending and descending, the active sort marked on the header, with a stable second sort on the station key; the sort is in the URL. A list sorted by a data value never leads with an ineligible station (`information-architecture.md`, rule 2b). **When the order is by a headroom value** (Validator ruling on [#325](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/325), decision 0044): (a) one line in the grid's header or key says the order is of indicative values and carries their error, that substations close in value are not ordered with any confidence, and that the order is not a ranking of where to connect; (b) the only rank shown is the row's position; no rank number, "No. 1", "best" or "top N" wording, and no best mark, label or colour; (c) the denominator is stated beside the order: only substations with a value for the chosen side are in the order, and the count of those without a value is shown with them as having none, never placed last as if they were lowest; (d) the line that hourly values are not validated and the operating-capacity basis stay beside it. Headroom stays an indicative screening bound.
6. **Select rows to show them on the map.** A checkbox column and a "Show on map" action (works on the selection); a single row also has "Show on map" in its row menu. The map zooms to the selected stations and marks them; it does not change the colour scale.
7. **Click a row** (benchmark addition) to open the station card in a side drawer and, with the Show-on-map action, zoom the map to the station. The drawer is the same card component the map uses; closing it keeps the filters.
8. **Export** (the Download tab and a Download button above the grid, right of the count line; section *Export* below). The project lead said yes on 2026-11-08 (decision 0027, class 6), for every signed-in member; the requirement is [Zetrach-Solution/power-grid-dt-history#1190](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1190) (`docs/product/proposals/station-level-export.md`). It carries only what the grid may show (the same disclosure rule) and passes `dt/disclosure` like every export. A member file carries no run id, estimate version, build id or release: the build date takes their place. A member's export is logged by Platform's rule, not shown in the grid.
9. **Empty result**: "No stations match" with the filters listed and a Clear action, never a blank grid.
10. **Phone (390)**: the grid becomes a list of cards with the station, area, operating capacity and the two headroom values; sort and filters sit in a sheet; export stays reachable. No horizontal scroll.
11. **URL**: filters, sort, search and columns are in the URL, so a filtered list can be sent as a link. **The ticked rows are not**: the selection is page state, kept while the person stays in the session and gone when the page is reloaded or the link is opened elsewhere. Reason: a selection can hold thousands of keys, which do not belong in a link, and routing them through the shared map state would flood the series route with them (the Reviewer's finding on [Zetrach-Solution/power-grid-dt-history#1326](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1326)). A link to a list therefore carries the filters, never the ticks; to share a set of stations, share the filtered list.

### Export (the entry point)

The project lead said yes on 2026-11-08 (decision 0027, class 6): station-level values may be exported by every signed-in member now, and by the public tier not before ESI period 4 ends ([Zetrach-Solution/power-grid-dt-history#1190](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1190)). One button, one panel, three scopes, two contents. The route, formats, limits and logging are Platform's; the panel below is the member's side of them.

1. **Where it is.** A *Download* button above the grid, right of the count line, and the same panel from the Download tab. The station card (map and drawer) has *Download this substation*, which opens the same panel with one substation chosen. On a phone the button sits in the toolbar beside the filter sheet's button, and the panel is a bottom sheet. A person who is not signed in sees no button, no locked state and no teaser; the route also refuses the request before it reads a row.
2. **What the panel asks**, top to bottom, with no step after it:
   - *Scope*: **This list** (the grid with the filters in force, the default, with its station count), **One area** (a chooser of the ten areas in their fixed order) or **One substation** (the one chosen in the drawer, or found by name or key in the panel).
   - *Content*: **The list as shown** (the grid's columns; CSV or GeoJSON) or **FY2024 hourly series** (estimated net flow, total demand and PV, in MW; CSV).
   - A **terms line** (copy from the PM; for now: for the member's own use, not to be redistributed) and the **caveat**, both in the language the member is reading, above the one action *Download*.
3. **The count before the click.** The panel says how many stations the file will hold, from the build and never typed. When the hourly series covers fewer stations than the scope holds, it says so with both counts ("‹n› of ‹m› stations in this list have an hourly series") before the download, not in the file alone. A station that has no series is not written as zeros or blanks.
4. **Size.** Where Platform's limit is passed, the action is off and the panel says why in one sentence and offers the nearest scope that fits ("Narrow the list or choose one area"); a file is never cut short without saying so. While a large file is prepared the action shows its state; closing the panel does not cancel it, and the result arrives where the person is (a line under the Download button).
5. **Failing closed.** If the disclosure check or the route refuses, no file is produced and no partial file is offered; the panel says the file was not created and offers one retry, except that a 413 which carries a limit offers no retry (the same request would be refused again) and points to a nearer scope instead. The member is told nothing about which station or column caused it.
6. **What the file looks like to the person who opens it.** The file name carries the scope, the content and the build date, and no run id or version (for example `pgdt_list_area_2026-11-08.csv`; Platform fixes the pattern). Every file opens with a header block that names the build date, the filters in force, the units for the series, the caveat and the terms line; where a CSV cannot hold a header block without breaking readers, Platform chooses the sidecar, and the choice is the same for every file. Rows are keyed by the register key.
7. **One rule for held-back stations.** The panel, the file and its header show nothing of a station's held-back state beyond what the grid shows; the held-back designation stays the disclosure review's decision (open below).
8. **How the list reaches the route (Platform's, [Zetrach-Solution/power-grid-dt-history#1329](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1329)).** The station-list export is a GET: `GET /v1/export/stations` for the file and `GET /v1/export/stations/count` for the count the panel shows before the click (the API keeps its GET and HEAD invariant, so there is no POST). The list of stations travels in the request as a base64url bitmask tied to the build hash, so it is not a list of keys in a link. The panel's count and the file come from the same list and the same build; the member sees no hash and no mask. This is the transport only: nothing in the panel, the file or the acceptance below changes.

Acceptance of the export (Playwright, ja and en, 1440 and 390, a member user):

- E1. A signed-in member sees the Download button above the grid and *Download this substation* on a card; a person who is not signed in sees neither and gets a refusal from the route.
- E2. Each scope and content gives a file whose rows equal the scope's stations; the count in the panel equals the rows of the file.
- E3. When the series covers fewer stations than the scope, the panel says so before the download, with both counts.
- E4. A file holds no run id, estimate version, build id, release, tier note or series basis, in the name, the header or any column; `dt/disclosure` passes on it.
- E5. A held-back station's measured value is in no file; the panel and the file show no more of the designation than the grid.
- E6. Over the limit, the action is off with its reason and a nearer scope; a refused or failed request gives no file and one retry, except a 413 that carries a limit, which gives the too-large row and no retry. The failure line shows only after a Download press, never at rest.
- E7. Phone: the sheet fits 390 with 44 px targets and no horizontal scroll; the card's action opens the same sheet.
- E8. Perception statement with screenshots of the panel in its states (default, series with fewer stations, over the limit, preparing, refused).

### Accessibility

A real table with column headers for the desktop grid; sort state in `aria-sort`; the filter bar and the drawer reachable by keyboard; the virtual scroll keeps row counts in `aria-rowcount`; touch targets 44 px on the phone.

### Not in this change

No docked table under the map (the follow-up; the demo keeps the register on its own route). No second map, no change to the headroom colour scale, no feeder view, no new analysis.

## Acceptance (Playwright, ja and en, 1440 and 390)

1. `/data` opens the grid with every row reachable by scrolling; the count above it equals the build's station count for the view and carries the build date.
2. Each filter narrows the grid and the count; "Clear all" restores it; filters combine.
3. Every column sorts in both directions and stably, the active column carries `aria-sort`, and a URL naming a sort column restores it. Sorted by a headroom column, the grid shows the header line of rule 5, the denominator and the count without a value, no rank word and no best mark; stations without a value are not placed in the order.
4. Selecting rows and "Show on map" zooms the map to them; the colour scale is unchanged.
5. Click a row: the drawer shows the same card as the map for that station.
6. "Filter to the current map view" follows the map extent.
7. Export of the filtered list returns CSV and GeoJSON whose rows equal the grid's rows, each with the caveat and the build date and no run id, estimate version or release; a held-back station's measured value is absent from the file, from every grid column and from the drawer; `dt/disclosure` passes. The Export section's acceptance (items E1 to E8) holds.
8. A link with filters, sort and columns reproduces the same grid.
9. Phone: cards, sheet for filters, no horizontal scroll, 44 px targets.
10. Perception statement with screenshots.

## Open

- The prefecture and voltage filters (point 2) are not in the first build: the served units carry neither field, and the copy rows ([Zetrach-Solution/power-grid-dt-history#1278](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1278)) have none. The first build ships the area and municipality filters. They return as a follow-up once Platform serves the fields (decided with the PM, 2026-11-11); until then the filter bar shows only the two, not disabled chips.
- The held-back designation in the grid: the Validator and Platform (disclosure review).
- The export format details, limits and logging: Platform. Whether to build the export: decided, yes, 2026-11-08 ([Zetrach-Solution/power-grid-dt-history#1190](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1190)). The terms line of the file and the licence behind it: the PM and the project lead ([Zetrach-Solution/power-grid-dt-history#1190](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1190), Open).
- A size-by-load column: the Validator answered on 2026-11-07 that Peak is not allowed (the maximum of an unvalidated hourly estimate) and that the annual mean is the one to ask about, with its label; the grid has no such column until it is asked and answered. Keep Operating capacity away from any value column that lets a reader subtract it.
- Wording of column and filter labels, the caveat phrases and the count line: the PM, against the glossary.
