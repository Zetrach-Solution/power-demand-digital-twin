# Spec: the shell, Control (look chosen 2026-11-13)

Owner: product designer. Builder: product engineer. Status: spec for the build of [Zetrach-Solution/power-grid-dt-history#1370](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1370) stage 1; the project lead chose this look, by eye, from the side-by-side options on 2026-11-13 (relayed by the Lead). It replaces the shell, the look (Paper) and the top-tab navigation container; their rules that still hold are kept in `design-system.md`, `information-architecture.md` and `spec-navigation-by-task.md`. Wording on screen is the product manager's and the glossary's; every label here names a role, not a string. No figure typed here is a published figure. The frame images in `shell-control/` are synthetic (`000` placeholders, invented polygons); real-data walks stay under `PGDT_state/design/`.

**The reference.** The look is the option C mock the project lead picked on 2026-11-13. Open the images before you build, write or rule; this spec describes the mock and does not replace it; **the reference images decide the look, the copy rows decide the words**; and where the two disagree you ask the designer, you do not pick one. The images stay in `PGDT_state`, not in git, because they carry mock numbers:

- `PGDT_state/designer/redesign_2026-11-13/shots/` : `C_nat_1440_dark.png`, `C_nat_1440_light.png`, `C_nat_390_dark.png`, `C_nat_390_light.png`, `C_stn_1440_dark.png`, `C_stn_1440_light.png`, `C_stn_390_dark.png`, `C_stn_390_light.png`
- the source: `PGDT_state/designer/redesign_2026-11-13/src/` (`part3.js` `buildC3`, `shell2.html` tokens)
- the regions to match: top bar with command search, the full-width KPI bar, the icon rail, the docked inspector (summary card, year trend, areas with bars), the time panel, the status bar, and station dots on black.
- **The rail and the layer switch**: the rail keeps the five task entries (Overview, Headroom map, Net-flow analysis, Data, Docs) in the mock's look; Net flow, PV, Total demand and Indicative headroom are switched from the scope bar's cells, with the underline on the active one, and a segmented row returns to the toolbar only if the cells alone do not make clear that they can be clicked.

## 1. The frame is the product

The project lead chose Control because it reads as professional, its rail shows that the map is one function among several, and its frame is strong enough that nothing can be stuffed in. That last reason is a requirement:

> **Every function has a home in the rail, the inspector or the status bar. Nothing new floats over the map.** The one floating element is the time card (section 9), chosen by the project lead.

The frame has eight fixed places. A new function takes one of them; it never adds a ninth.

| # | Place | What it is for |
|---|---|---|
| 1 | Top bar (40 px) | where you are (breadcrumb), search, global: info, language, account |
| 2 | KPI strip (40 px) | the figures for what you are looking at, in one row |
| 3 | Rail (56 px; 48 under 1440) | which function you are in |
| 4 | Map toolbar (over the map, top left) | what the map draws: layer, lens, side |
| 5 | Map furniture | the legend and the selection callout only (section 7) |
| 6 | Inspector (392 px by default, docked right, resizable and collapsible) | detail of the selection, in a fixed order of sections |
| 7 | Time card (floats over the bottom of the map) | the shared time control and the year chart |
| 8 | Status bar (24 px) | the not-validated line, position, the method link |

![The frame, dark](shell-control/frame_dark.png)
![The frame, light](shell-control/frame_light.png)

Dark is the default (the project lead's pick, 2026-11-13) and the demo theme; light is the second theme, chosen by the member in the account menu and kept in the browser. The system's colour preference is not read: a page cannot tell "light" from "no preference". The two share one layout and one token set (section 9). Components sit in slots and are pluggable by contract: see `spec-pluggable-views.md`.

**Mapping to the four regions** (`information-architecture.md` section 5): Map = the canvas with its toolbar; Function = the rail and the toolbar; Display = the inspector; Time = the time panel. The linked-state contract and its acceptance tests are unchanged.

## 2. The rail

Fixed width 56 px, icon above a 9.5 px label, labels always visible. The active item (on the map route, the one whose layer is shown: headroom for Headroom map, net flow, PV or total demand for Net-flow analysis; the toolbar's layer switch and the rail read the same URL state) has `surface-2` fill and a 2 px `accent` bar on its left edge. Order and slots are fixed so that nothing reorders when a function ships.

| Group | Slot | Item | Route | Today |
|---|---|---|---|---|
| Work | 1 | Overview | `/` | yes |
| Work | 2 | Headroom map, Net-flow analysis | `/map` on its layer (layer, lens and hour are state: `?layer=&lens=&h=`) | yes; two rail items, one route: Headroom map opens the map on the headroom layer, Net-flow analysis on net flow (PV and total demand belong to it) |
| Work | 3 | Scenario | `/scenario` | reserved |
| Work | 4 | Siting | `/siting` | reserved |
| Work | 5 | 3D | `/3d` | reserved |
| Look up | 6 | Data | `/data` (opens on Stations; Download is its second tab) | yes (the register grid) |
| Look up | 7 | Monitoring | `/monitoring` (Status, Validation, Data freshness, How to read; `spec-monitoring.md`) | yes (a sixth rail entry; on a phone it is the first item under "More") |
| Foot | 8 | Assistant | opens the docked assistant in the inspector | reserved |
| Foot | 9 | Docs | `/docs` (Method, Validation when it has content, Sources and terms, About) | yes |

- **A reserved slot is not drawn** in a member build (the earlier rule stands: a greyed "later" item reads as unfinished). Its position and icon are fixed here, so the day it ships it appears in its place. The frame images draw reserved slots dashed for the reader of this document only.
- **A function is a rail item with a route.** If it acts on the map, its controls live in the map toolbar; its output is in the inspector or on its own page. It does not bring a floating panel.
- **Old routes redirect** (`/headroom` to `/map?layer=headroom`, `/pv` and `/balance` to `/map?layer=pv`, the others as in `spec-navigation-by-task.md`). The five entries of `spec-navigation-by-task.md` (item 14) are the rail's five: Overview, Headroom map, Net-flow analysis, Data and Docs, with the glossary's terms and the copy rows' short labels (the fifth reads "Docs" on the rail and "Documentation" as the page heading); the "tabs live in the page" rule for Data and Docs stands.
- **Phone:** the rail becomes the bottom bar, at most five items (Overview, Headroom map, Net-flow analysis, Data, Docs); a sixth and later go under a "More" item. Tablet (640 to 1099): the rail shows icons only (48 px).
- Icons are the lucide set (Home for Overview, Map for Headroom map, Activity for Net-flow analysis, Database for Data, BookOpen for Docs; reserved: SlidersHorizontal for Scenario, MapPin for Siting, Box for 3D, Sparkles for Assistant).

## 3. Top bar and breadcrumb

Left to right: logo and product name, the breadcrumb, a centred search field (shortcut `/`), then info, notifications (only when it has content), language and account. Internal builds add the run chip after the breadcrumb; a member build has none (decisions 0033, 0038).

**Search comes first**: it finds a substation, a place or a municipality by name or code; choosing a result sets the selection and the breadcrumb.

**Breadcrumb rules**

1. The path is **Japan > Utility area > Municipality > Station**. Prefecture is a lens, not a level, because a prefecture can cross utility areas.
2. It always starts at Japan and shows only the levels that apply: a station with no municipality in the register skips that level; an area view stops at the area.
3. The last segment is the selection, bold, not a link. Every earlier segment is a link: it selects that scope and moves the map to it; **layer, lens and hour are kept**.
4. It mirrors the URL (`?area=&muni=&st=`): a pasted link opens on the same breadcrumb.
5. Names are the served names (Japanese or English by language); an unnamed level is not drawn.
6. When it does not fit, the middle segments collapse to an ellipsis that opens a menu; the first and last always show. On a phone it moves under the search field and shows the last two segments.
7. Selecting a station through the map, the register or the search all rewrite it the same way.

## 4. The KPI strip

One row of 40 px under the top bar, right of the rail: the scope name with its scope mark and info button, then the figures of the active page for the selection. It is specified in `spec-one-fact-one-place.md` section 3 (net flow) and section 4 (headroom). The figures follow the breadcrumb at every scope; every figure is served, none is typed; a sum across units is a claim the Validator clears before it ships; headroom is a count of stations, never a sum of MW (section 6). The basis sentences of each scope (Japan, utility area, municipality, station, with the incomplete mark of section 6 rule 9) are the product manager's and sit behind the strip's info button.

## 5. The map toolbar

One floating bar at the map's top left, 44 px high, `surface` with a hairline: **layer switch** (segmented: Net flow, PV, Total demand, Indicative headroom; it stays only if, on the built page, the scope bar's cells alone do not make clear that they are clickable, which the designer judges by eye; the cells of section 4 are the switch), a divider, the **lens control** (section 6), and, only on the headroom layer at station scope, the **side switch** (Added generation, Added load) and the **size mark** (section 5a). Beside the lens control, on a summed lens, sits a **Density | Total** toggle (section 6, rule 7). On a phone it is a second row under the top bar: four icon buttons and the lens control.

The toolbar is where a later map function puts its map controls (a scenario's compare toggle, a siting filter). It does not grow a second row on a desktop; a control that does not fit goes in an overflow menu at its right edge.

### 5a. The size mark

The existing "Mark a size" control sits in the toolbar after the lens control, on the headroom layer only (a station-scope view shows its value in the inspector; the mark never needs the inspector).

- The control shows its size once set ("Mark a size · {size} MW"); its outline turns `accent` while a mark is set.
- **While a mark is set, three things are visible without opening anything**: the side row ("Added generation (reverse flow)"), the statement ("Marked: the screening bound is at least {size} MW in at least {share} of the hours of FY2024") and the caveat line (a screening value on thermal capacity only; the mark orders nothing). They sit in an opaque strip attached under the toolbar, and nothing floats over the legend, the station card or the inspector.
- **Edit** opens, in the same attached panel, the size field, "Clear the mark", the count of stations in the selection with no value (not marked), the link to the method page, and the optional **Show only the marked substations** toggle. The design works without that toggle; the room is drawn so it can be added.
- The count is in the scope bar next to Headroom, with its full denominator and the selection named: "{n} marked of the {m} substations with a value in {unit}, the current selection". It follows the breadcrumb.
- **How a mark is drawn** (the mark must never hide the values it qualifies, at any marked share and any zoom; seen on the served build with most substations marked, where the rings turned the national view into solid black, or solid white in dark). Two parts, both in `ink` and the ground, never a pass or fail colour:
  1. **The fill of a marked unit is never touched**: its colour is exactly what it is with no mark set. The mark is carried first by fading the unmarked units that have a value to 35% opacity on the ground; the units with no value keep their hatch and are neither faded nor counted.
  2. **A thin ring is added only where there is room.** It is `ink` (white in dark), 1 px, drawn 2 px inside the unit's outline so that it reads as a second line beside the border, which is a hairline of a similar colour (a ring flush with the border cannot be told from it at area zoom), and only on a unit whose shorter on-screen side is at least 8 px (the on-screen side is taken from the unit's projected bounding box in screen pixels, the smaller of its width and height; a station symbol uses its diameter); below that size no ring is drawn and the fade alone carries the mark. A ring stroke is never wider than 15% of the unit's shorter side, so it can never cover its unit.
  The same drawing applies to a station symbol and to a service-area polygon. No pass or fail colour, no list. **Acceptance:** at national zoom with 96% of the selection marked, the marked units' fill colours are identical to the unmarked state (compared on the rendered map), and the increase in `ink` pixels over the same view with no mark set is at most 10% of the canvas pixels (the canvas draws place names and borders in ink-like colours even with no mark, so the measure is the increase: ink pixels with the mark, minus ink pixels in the same view with no mark, over the canvas pixels). **Measured at two views**, because at national zoom most units are under 8 px and few rings draw, so that view alone would pass with little drawn: (a) the national view, and (b) a city view (MapLibre zoom 9, centre 139.70°E 35.70°N, viewport 1440×900) where most units are wide enough for a ring. The ink-increase limit and the identical-fill check hold at both, and at (b) the rings are present: at least one ring per ten marked units in view, for each marked unit, take the union of the projected bounding boxes of all its ring paths, widened by each path's stroke width and by twice the ring's inset from the outline (the ring sits 2 px inside, so the box of an 8 px unit would otherwise read 4 px); its smaller side is at least 8 px. Station rings are exempt. A ring path belongs to the unit named on its entry (the `unit` field of the `marked` layer's data). The rings are two deck.gl layers, the path layer `marked` (polygon units) and the point layer `marked-points` (station symbols), which MapLibre's `queryRenderedFeatures` does not see; count from the layers' own data: the entries of both (one per ring path or per symbol) whose first vertex or position projects inside the canvas, against the marked units and stations whose centroid or position is inside the canvas. The canvas is the element `map-canvas-area`. A unit cut by the canvas edge is in view when its centroid is. The layer's data is read from the deck instance in the test; if it is not exposed, the PE exposes it. The 8 px side is the bounding-box side defined above. **Measuring:** "ink" is a pixel of the rendered map whose colour is within 12 (per channel, 0 to 255) of the `ink` token of the active theme; anti-aliased edge pixels that blend with a fill fall outside that tolerance and do not count. "The map" is the map canvas only, with the toolbar, its strip, the legend, the time card, the credit and the inspector excluded (and any open popover); every element drawn over the canvas is excluded by its bounding rectangle (`getBoundingClientRect`), not by hiding it, since a hidden element leaves the map showing through: `map-toolbar` (with its strip), `finding-strip`, `peek`, `map-search`, `map-legend` (with `legend-toggle` and `legend-body`), `map-time-chip`, and MapLibre's own `.maplibregl-ctrl-attrib` and `.maplibregl-ctrl-group`; any other element over the canvas is added to this list and to the test. Excluded pixels are in neither the ink counts nor the denominator; the one denominator is the canvas pixels outside the excluded rectangles. Words never on screen: firm, limiting factor, binding constraint, capacity on its own, available, fits, hosting capacity, candidate, shortlist, match, meet, qualifies, suitable, passes.

## 6. Lenses

A **lens** is how the layer is drawn on the map: what shape is coloured. The control shows "Display unit" (the member-facing name for a lens; prose in these documents keeps "lens") and the current name, with an "Estimated" chip when the lens is estimated.

| Lens | What is coloured | Status |
|---|---|---|
| Municipality | station estimates allocated to each municipality | default at national and area zoom; **demo set**; needs Platform's allocation (rule 4) |
| Prefecture | the sum by prefecture | needs the aggregation |
| Utility area | the served area totals | exists (the area frame); **demo set** |
| 1 km mesh, 500 m mesh | the sum in each cell | not built; shown as "Not built yet" |
| Measured 500 m | measured values per 500 m cell | locked: "Needs smart-meter data" (reserved) |
| Estimated service area | the cell around each station | at station zoom; today's cells, labelled estimated; **demo set** |
| Actual feeder areas | real boundaries where a utility shares its network data | locked: "Needs utility data" |

Rules:

1. **Headroom is not additive.** On the headroom layer every lens draws neutral polygons, and every station is **one symbol at every zoom** (the project lead's pick, 2026-11-13): filled by the sequential ramp, hollow for no value, sized and made translucent by zoom so that dense areas stay readable (rule 10). Stations are not grouped and no statistic of their values is drawn. Headroom is never summed into a polygon; the legend says so. Legend counts (no value, no station) follow the scope like the scope bar. At station scope the estimated service area is the station's own cell and may be filled.
2. **The menu states a status for every lens** (Default, Ready, Estimated, Not built yet, Needs utility data, Needs smart-meter data), groups them ("Sum the layer into...", "Per station"), marks the **demo set** (municipality, utility area, estimated service area) with a "Demo set" tag, and always shows the locked slots. Clicking the locked lens opens its explainer card, never nothing. The slot is part of the design: richer member data unlocks finer lenses.
3. **The lens follows the zoom until a member picks one**; a picked lens is kept in the URL (`?lens=`).
4. **Each lens says what it sums and what that does not mean** in one line in the inspector (copy by the product manager). **A municipality value is allocated from station estimates:** Platform assigns each station's value to the 1 km mesh and then to the municipality, using public weights (PV by PV capacity per mesh; demand by households plus employees). A stated residual of stations cannot be allocated; the inspector line says so with its count, served, **at Japan scope only** (a utility area or a municipality shows no residual line). The lens line reads "allocated from station estimates", never "located in".
5. **A fixed scale per lens and period**, served by the API (the fixed-scale rule in `design-system.md`); the legend names the lens and the unit ("MW per municipality").
6. A unit with no allocated estimate is drawn as no value (hatched), with the number of such units in the legend; no rule here counts stations inside a unit (the allocation is not served).
7. **Density is the default on a summed lens** (MW per km²), with a **Total** toggle in the toolbar (decided); the density is MW per km² of the unit. **The hover** shows, and only shows: the unit name; the layer's value at the shared hour in the current mode; the scope bar's own municipality sentence for that unit (plain, incomplete, or the no-PV and no-total-demand variant), so the hover and the bar say the same thing; and the incomplete mark wherever the lens rule sets it. **It shows no station count**: the API serves no station-to-unit allocation, and counting stations inside a polygon would claim "stations located in the unit", which the lens copy denies. Units with no polygon (the two of unassigned land) are not drawn; they are listed outside the map with the prefecture beside the name. There is no per-station average. The scale is fixed per lens and mode.
8. **Every scope-bar value follows the breadcrumb**: at Tokyo area the headroom count is Tokyo's ({n} of {m}, both served), not the national one. Figures in the mocks (for example 1,100 of 1,412, 39 of 60, 60 MW) are illustrative; none is typed in a build.
9. **A unit whose allocation is incomplete** is drawn with a distinct mark (a dotted outline), never the plain ramp. The inspector gives the weight, the share of the unit's allocation that is covered, as a served figure, and the legend names the mark with the count of such units and its denominator. A unit with no value is never drawn as zero.
10. **Symbol size and opacity by zoom** (headroom layer; the values are build parameters, the shape is the rule). Radius grows with zoom in four stops: about 1.5 px at national zoom (z4), 3 px at z6, 5 px at z8 and 6.5 px from z10; between stops it interpolates linearly. Fill opacity is 0.7 at z4 and rises to 0.95 by z8, so that overlapping symbols darken and a dense region shows as dense rather than as one flat field. Every symbol has a thin outline in the map ground colour (0.4 px) so neighbours stay separable. The draw order is fixed (register order), never by value, so no value sits on top because of its headroom. Hollow symbols (no value) are drawn first, under the filled ones, at 0.7 opacity. No statistic of the values is computed to thin or group symbols; where two stations coincide at a zoom, both are drawn.

11. **Net flow draws one dot per station by default** (the project lead's pick, option C of the redesign): on the net-flow layer the default lens is the "Per station" group's station-dot view, at every zoom. A station with no estimated service area draws no dot ([#305](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/305)): search finds it and a ring marks it only while it is selected. Each station with a value is one dot filled on the diverging scale (`neg`, `mid`, `pos` in OKLab, the scale fixed per layer and mode), over the dark ground in the dark theme; a station with no value is hollow at 0.7 opacity, drawn first. Size and opacity follow rule 10. The draw order is fixed (register order), never by value; stations are not grouped and no statistic of their values is drawn. The municipality, utility-area and service-area lenses stay selectable in the display-unit control and are not the default. A dot's hover or card states no accuracy, and no tier-based confidence; the "no recorded location" note and "hourly values are not validated" stay visible. This rule is for the net-flow layer; the PV and total-demand layers are not decided here.

## 7. Map furniture

Over the map there is **only**: the toolbar, the legend (bottom left), the selection callout (the selected unit's name and headline value, one tag), the hover tooltip, place names, the zoom control, and the time card (section 9). Anything else is a defect.

- **Long-feeder mark:** off by default. The flag stays where it is a claim about one station, the station card ("Long feeder likely"); the map mark (the corner triangle) is an opt-in layer, switched on by one toggle in the layer menu, and the legend row for it shows only while the layer is on. The default map carries no triangle, so no mark sits on the dots.
- **Legend:** title with layer and unit, the lens line, the ramp with end labels, the no-value swatch with a count, and where it applies the ring explained in one line. One legend per view.
- **Colour:** net flow is `neg`, `mid`, `pos` in OKLab; PV and demand have no map scale beyond the diverging one; headroom is the `seq` ramp built from `accent`; no value is hatched over `no-value`. The selection outline is `ink` (white in dark), never `accent`.

## 8. The inspector

**The structure of the inspector (header, three tabs, one frame at every scope) is `spec-inspector-structure.md` ([#319](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/319)), and it replaces the section lists below where they differ; this section keeps the width, collapse, year band chart, series colours, reserved items and the phone and band rules.**

`surface`, scrolling inside itself, a hairline on its left. **Width: 392 px by default; the member resizes it by a splitter on its left edge, from 320 px (minimum) to 560 px (maximum), and the map resizes with it.** The splitter is keyboard-operable (arrows move it 16 px, Home and End jump to the limits, double-click or Enter resets to 392 px). **It collapses** to a 28 px strip with an expand handle, by a control in its header or the key `]`; a collapsed inspector gives the map its width. The width and the collapsed state are remembered per member in the browser. The map never goes below 480 px wide: at a narrower window the maximum shrinks to keep it. On a phone the inspector is the bottom sheet below, and none of this applies. It always shows **the selection**: Japan, a utility area, a municipality or a station, and its sections come in this fixed order. A section that has no content is absent, not empty.

**Station scope**

| # | Section | Slot (`inspector.section.*`) | Holds |
|---|---|---|---|
| 1 | Header | shell | the name, the place line, close |
| 2 | Headline card (headroom page only) | `headline` | the side label, the headroom number in tabular figures (MW), the basis chip (and "Long feeder likely" when flagged), the statistic line and **the "Screened on / Not screened" line** (no tick, no pass icon); the one-line caveat is the page's KPI strip's, once (`spec-one-fact-one-place.md` section 4); when there is no value the card is replaced by the reason line |
| 3 | At the shared hour | `hour` | three tiles (Net flow, PV, Total demand, MW) and a 24-hour chart with the cursor; "Hourly values are not validated." in the card |
| 4 | Lowest hour, capacity | `extremes` | two cards: the lowest hour in the estimate and the operating capacity |
| 5 | Year profile | `year` | the **band chart** (below) |
| 6 | Related units | `related` | the other stations in the municipality, **one fixed order (register order)**, a basis chip on every row, one line giving how many of the listed stations show no value on this side |
| 7 | Footer | shell | "Estimate built {date}" |

**National, area and municipality scope:** 1 Header; 2 the lens line (one sentence); 3 the summary card (slot `summary`) (net flow at the shared hour and the share of stations below zero); 4 the year trend (slot `trend`) (the three flow series, daily mean); 5 the children list (slot `children`) (areas, then municipalities, then stations; fixed register order). **Each row** shows the name, a bar, the signed sum of the layer's value over the row's counted substations at the shared hour in MW with its own {m}, and the share of those counted substations below zero in %. **The bar encodes the share below zero**, which is normalised by each row's own set: it is drawn from a zero baseline at 0% to 100% of the track, in one colour (not graded by value). The signed MW sum is a number in the row, never a bar, because on one common scale the bars would show only the size of an area. The list states that it is in register order, north to south; 7 Footer.

**The year band chart** (kept from option B) is drawn wherever a unit has a series (every station is hourly): the daily minimum to maximum as a tinted band with the daily median as a line, on a labelled value axis whose baseline is stated in the card when it is not zero; no label on the envelope and no peak marker; a ringed point marks the lowest hour. "Hourly values are not validated." sits inside the same card. The duration curve and the day chart stay available under it; the profile adds a view and replaces nothing.

**Series colours:** net flow is `ink`, PV is `var-pv`, total demand is `mute` drawn dashed (a second cue); the accent never colours data. Colour is never the only carrier: the sign appears as a signed value and demand is dashed.

**Reserved:** the Assistant opens in the inspector as a docked conversation under the same header; a Scenario compare opens as a second column beside the inspector on a wide screen and as an inspector tab otherwise. Neither adds a region.

**Phone:** the inspector is a bottom sheet that is **always present, at least at its peek height**, with the national scope's content when nothing is selected (so every control in the inspector is reachable at every width, whatever is selected); it never closes, a change of scope or filter returns it to peek, **the peek height ends at a whole row of content** (the sheet's height is taken from the bottom of the last whole row within 45% of the main area, so no chip, tile or line is cut across its middle; the binding acceptance is the canvas height below), and it has three snap heights (peek: the headline card; middle, **60% of the main area (the viewport less the top bar, as the band code measures it), the height at which the station card's headline is fully visible under the key block**; full). **The sheet's order is the same at every snap**: the grab handle; the KPI row with the full-width headroom row under it; the time row (play, the thin year chart, the hour); the selection head; the tab row; the tab body, which scrolls inside the sheet. The peek shows through the selection head, the middle snap adds the tab row and the first rows of the body, and full shows all of it. The expanded time panel (grain, full year chart, window label and track) is a block that opens in place under the time row on a tap, **closed at every snap, full included**, so the tab row stays on screen; it is never above the header. At peek the row's year chart is an indicator; the window is brushed on the panel's track (#1461). **A tap on the time row at the peek lifts the sheet to the middle snap and opens the panel; returning to the peek closes it**, so the peek never grows. **The handle's tap cycles peek, middle, full, then back to peek.** The map's notes (substations not drawn on the map) are not in the sheet: on a phone they are rows named "Not drawn on the map" in the legend body.

**The frame by width** (the three bands; every rule here is checked at 390, 768 and 1440, light and dark, en and ja). The frame never exceeds the viewport and the page never scrolls sideways at any width; a frame wider than the viewport is a defect, whatever its content. The map has no minimum width: it takes what the rail, the inspector and the bars leave. **The map has a minimum height of 240 px at 640 and wider** (200 px under 640, as the phone band says): in a short window (a small laptop, or 150% browser zoom, which gives a 1045 by 485 px viewport at 1568 by 727) the time panel collapses to its one-row form first, then the scope bar's context lines drop, and the map is never left smaller than that. At a smaller map the national fit is re-run on the canvas's real size, so Japan is always in view; seen on 2026-11-17 at 150% zoom, where the map was 156 px tall and framed North America. The frame's own minimum is 320.
- **1100 and wider (desktop):** as drawn above. Rail 56, inspector docked 320 to 560.
- **640 to 1099 (tablet):** rail 48, icons only. The inspector is a drawer over the map's right edge, below the map toolbar and its strip (the toolbar stays visible and operable; the drawer never covers a mark button), 360 wide (90% of the viewport under 720), reachable at all times: a **Details panel** button at the right end of the map toolbar (icon PanelRight; copy row from the product manager's [Zetrach-Solution/power-grid-dt-history#1483](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1483)) opens it, with the national scope's content when nothing is selected, and a selection opens it too. It closes by Escape, the close control or a tap on the map, and **never by a change of scope or filter** (choosing an area that clears a selection outside it leaves the drawer open on the new scope); the map keeps its full width and is not resized. No splitter.
- **Under 640 (phone), as the picked mock (`C_nat_390_*`, `C_stn_390_*`):** the map is the page and the sheet lies over its lower part. Top bar 46: the logo mark, **one search field** filling the row (36 px high, 16 px text so a phone does not zoom on focus), and the info button. There is no toolbar row and no search icon; the 44 px search icon of the earlier wording is withdrawn. The map takes everything between the top bar and the sheet: at 390 × 844 with the sheet at peek it is about 450 px tall, and at least 200 px at 375 × 812 with the status bar drawn. The sheet's first content is the **KPI row**: the four KPI cells (Net flow, PV, Total demand, Indicative headroom) in equal width, the active layer's cell underlined 2 px `accent`; a tap on a cell switches the layer. There is no Layer menu on a phone. Under the KPI row come the play button with the thin year chart and the hour, then the selection head: for a station its name row first (name, "area · municipality", close), then the opening sentence; with nothing selected the scope head ("Japan", "{k} utility areas · {m} of {5,968} substations counted", with 5,968 taken from `stations.headline`, never typed). The Hour | Day | Month control (`spec-time-mode.md`) is in the time panel when the sheet is expanded, not in the peek. The legend chip sits at the canvas's bottom left, never over the top bar. **Acceptance:** at 375 × 812 the canvas part that no control covers is at least 200 px tall, and choosing an area frames it in that band. The bottom bar (above) is 56 high with the safe-area inset and carries the five task entries. The status bar is one line with an ellipsis and a "Show all" link that opens the full text; it sits directly above the bottom bar and is **always drawn on a phone**. Its statement "Screening values · not a connection study" (the global caveat, section 9 item 7) is never dropped at any width, and the one-line caveat beside each value stays under the value in the headline card, which the peek shows. Neither moves into a menu.

**The KPI strip and the status bar by width** (the contents are `spec-one-fact-one-place.md` sections 3 and 4, only their fit changes):
- **KPI strip, 1100 and wider:** one row of 40 px: the scope name and mark at the left, the cells, and on the headroom page the caveat at the right.
- **640 to 1099:** the cells stay in one row; the breadcrumb collapses to its last two segments with an ellipsis menu (section 3 rule 6); on the headroom page the caveat wraps to two lines and is never cut. Height grows to fit, 40 minimum.
- **Under 640:** the scope name above one row of equal cells; on the headroom page the caveat line under the cells, never dropped and never moved into a menu.
- **Status bar, every width:** 24 px, one line, `mute` ink: the not-validated line with its info button, the map position and zoom, the method link. When they do not fit, the position drops first; the not-validated line is never dropped and shortens last by an ellipsis. When anything is dropped or shortened a "Show all" link ends the line and opens a popover (a sheet under 640) that lists the contents in full. "Show all" is a keyboard-reachable button; the popover closes on Escape or an outside tap and returns focus to the link.
- **The Layer menu** (not on a phone, where the KPI cells switch the layer; used wherever the toolbar's segmented switch does not fit): one button, "Layer: {name}" with a chevron, at least 44 px high, in the toolbar's place. It opens a popover (the overlay layer, `role=menu`, four `menuitemradio` entries: Net flow, PV, Total demand, Indicative headroom; arrow keys move, Enter selects, Escape closes and returns focus). The selected entry has a check and the accent bar. Choosing one closes the menu and changes the layer; the toolbar's label updates. The display-unit control stays beside the button; if the row cannot hold it at 320, it becomes a second section of the same menu, headed "Display unit".

## 9. The time panel and the status bar

**Time card** (floating over the bottom of the map) and the **status bar** (24 px, one line) are specified in `spec-one-fact-one-place.md` sections 3 and 4: the card is play, the hour label, Hour | Day | Month, the track and the month bar with its brush, with no national series; the status bar holds the not-validated line, the map position and the method link. The time card is an independent component (the `time.panel` slot of `spec-pluggable-views.md`): it reads and writes only the shell's time cursor (hour, mode, playing) and takes the cursor and the typed series as input; it knows nothing of the map, the layer, the lens or the inspector. It never appears on the headroom page, where the value is a whole year. Keys: arrow = 1 h, Page Up and Down = 1 day (`spec-time-mode.md`).

A new fact that must always be visible takes a slot by changing the table of `spec-one-fact-one-place.md` section 1 in a reviewed spec change.

## 10. Tokens, type, shape

Values are in `tokens.reference.css` (hex and OKLCH in the comments), light and dark, in the Product Engineer's channel-triplet format. Names are the existing ones (`bg`, `surface`, `surface-2`, `ink`, `mute`, `line`, `accent`, `accent-ink`, `neg`, `pos`, `mid`, `seq-0..4`, `series-1..10`) plus these **additions**: `accent-text` (the accent as text on `surface`), `map-land`, `map-water`, `map-road`, `map-park`, `no-value`, `chip`, `chip-ink`, `var-pv`, `font-mono`. The `rail-*` and `notice-*` tokens are removed: the rail is `surface`, a notice is `surface-2` with `mute` text.

| Token | Light | Dark |
|---|---|---|
| `bg` (ground, recessed card, search field) | #ebedef | #07090c |
| `surface` (bars, rail, inspector, panels) | #f9fafc | #101418 |
| `surface-2` (control fill, selected row) | #e5e8ec | #202429 |
| `ink` / `mute` | #12171b / #595e64 | #e8ebef / #9399a0 |
| `line` | #ced1d5 | #2f3338 |
| `accent` / `accent-text` | #cb7300 / #9d4700 | #f9b73f / #fac053 |
| `neg` / `mid` / `pos` | #1666aa / #e6e8ea / #e75623 | #5497d9 / #2b2e32 / #ff7448 |
| `var-pv` | #0091ad | #51cade |
| `seq-0` to `seq-4` (headroom: more is darker in light, brighter in dark) | #fbf5df to #893a0e | #412714 to #fef1a1 |
| `map-land` / `map-water` | #ebedef / #cdd3da | #0e1114 / #030406 |
| `no-value` | #d9dbdd (hatched) | #1f2225 (hatched) |

**Contrast** (WCAG 2.x, from the hex values; text needs 4.5, large text and non-text 3):

| Pair | Light | Dark |
|---|---|---|
| ink on bg / on surface | 15.4 / 17.3 | 16.7 / 15.5 |
| mute on surface / on bg | 6.3 / 5.6 | 6.4 / 6.9 |
| mute on surface-2 | 5.3 | 5.4 |
| accent-text on surface / on surface-2 | 6.0 / 5.1 | 11.2 / 9.4 |
| accent-ink on accent (button label) | 5.2 | 11.2 |
| accent on surface (non-text: the rail bar, the underline) | 3.4 | 10.4 |
| neg / pos on surface (lines, large figures only) | 5.7 / 3.5 | 6.0 / 6.9 |
| var-pv on surface (line) | 3.6 | 9.6 |
| chip-ink on chip | 7.8 | 10.8 |
| line on bg (decoration only) | 1.3 | 1.6 |

`pos` in the light theme is 3.5: it is used for the diverging scale, lines and large figures, never for small text. `line` is decoration: a control's boundary is also marked by a fill or the focus ring.

**One risk to check at the build.** In the dark theme `mid` (zero) and `no-value` are close in lightness. The hatch is what separates "zero" from "no value", so a flat no-value fill is a defect; the walk checks the pair under the colour-vision simulations in `design-system.md` 9b.

**Type.** Latin: Inter (variable). Numerals that are compared or shown large (the headline number, KPI values, the hour, table figures, axes): JetBrains Mono (variable), tabular. Japanese: Noto Sans JP. All three are self-hosted through Fontsource, pinned in the lockfile (`@fontsource-variable/inter` 5.3.0, `@fontsource-variable/jetbrains-mono` 5.3.0, `@fontsource/noto-sans-jp` 5.3.1; all OFL-1.1 by their package licence field); no external font host. Record the real payload in the build's report. Weights: 400 and 600 (500 for the mono numerals).

| Role | Size / line (px) | Face, weight |
|---|---|---|
| headline number | 44 to 52 / 1 | mono 500 |
| KPI value | 19 / 1.1 | mono 500 |
| title (the selection) | 18 / 22 | sans 600 |
| body, table | 13 / 20 | sans 400 |
| label, caption | 11.5 / 16 | sans 400, `mute` |
| overline | 10.5 / 14, +0.06 em, Latin only | sans 600 |
| axis, hour | 10.5 to 14 | mono 500 |

Reading pages (Docs, Method) keep 14 / 24 in a column of about 40 full-width characters. Console surfaces (everything in sections 1 to 9) use the table above.

**Pages inside the frame** (Overview, Data, Documentation use the frame's own light and dark tokens; no token is added). Three rules: (1) a data grid's rows alternate `surface` and `surface-2` with a hairline, and hover is an `ink` overlay at 6% and nothing else (no bar); a selected row has the 2 px `accent` bar on its left edge and an `accent` tint at 12% over the row, which differs from a stripe by the bar and the hue, never by a `surface-2` fill alone; (2) the reading column's body text is `ink`, `mute` is for captions only, and links use `accent-text`; (3) a raster figure or diagram drawn on white sits on a `surface` card, never bare on the dark ground; where a dark variant has been supplied for that figure, use the variant and no card.

**Shape and depth.** Radius 6 on panels and cards, 5 on controls, chips fully rounded. The docked chrome (bars, rail, inspector, time panel) is flat and separated by `line`; only the toolbar, the lens menu, the callout and the tooltip carry `shadow-float`.

**Basemap.** The look needs a basemap whose ground, water and roads come from `map-*`, in both themes. The one-basemap rule of `design-system.md` section 9 stands: the source is one for every module. The mock used a recoloured open vector style; the production source (self-hosted PMTiles styled from these tokens) is Platform's, and **until it exists the dark theme has no basemap that fits the tokens**. That dependency is open and is raised in [Zetrach-Solution/power-grid-dt-history#1370](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1370), not decided here. Place names stay in the layer specified in `spec-place-name-layer.md`.

**Basemap rules.** (1) Names outside Japan are not drawn below zoom 7, then drawn muted one size step lower; foreign land is flatter than Japan's if that is cheap. (2) Place names stay on GSI's tiles, with their own credit row; whether to self-host them is a Lead decision, not made here. (3) Japanese weights: the bundled Noto Sans JP has 400 and 700 only, so a 600 renders on 700 and a 500 on 400; the spec's Japanese text uses 400 or 700. (4) **National view fit**: on the opening view the map fits Japan's bounds, Okinawa included, in the visible box (the map minus toolbar, legend, key, credit and search box), so Japan fills 92% of the limiting dimension (8% padding). A station is never under the legend, key, credit or search box; where that clearance binds before the 92%, the clearance wins and the build reports both shares.

## 11. Motion and loading

As `design-system.md` section 7, plus: the first load shows a skeleton of the final frame (bars, rail, an empty map ground, the inspector's section outlines) in `surface-2`, never a bare ellipsis; a lens or layer change keeps the previous frame under a 120 ms fade; the cursor and the "where to look" rings have no animation in the product's default (a pulse is allowed only when `prefers-reduced-motion` is not set, and never on more than the rings).

**Cold-load target** (the design budget [Zetrach-Solution/power-grid-dt-history#1370](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1370) asks for; today the first net-flow load takes 14 to 17 s cold, as recorded in [Zetrach-Solution/power-grid-dt-history#1370](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1370), item 6). Cold means an empty browser cache, the first visit after sign-in, the served build. The page loads in layers, and each layer shows its own skeleton until it fills; no layer waits for another, and no skeleton shows a number.
1. **The frame** (bars, rail, map ground, inspector outlines) paints in 1 s or less, from the app shell alone, with no request answered yet.
2. **First figures** (the KPI strip's cells and the national fill on the map) in 5 s or less.
3. **Everything usable** (the inspector's sections, search, the time card) in 8 s or less.
4. **A load still unfinished at 20 s** shows one line in its place, "This is taking longer than expected" with a Retry button (copy is the product manager's); it never shows a bare ellipsis.
The product engineer reports the measured time of each layer on the served build; where a target is missed, the report names the layer and the time, and the target is revisited with that number in hand. A skeleton is `surface-2` blocks of the final shapes with no shimmer under `prefers-reduced-motion`.

## 12. Acceptance (Playwright, en and ja, 1440 and 390, light and dark)

1. The frame has exactly the eight places; no element other than section 7's list (the time card included) floats over the map; a reserved rail slot is not drawn in a member build.
2. The rail order is the order in section 2; the active item has the bar; old routes redirect.
3. The breadcrumb follows section 3 for a pasted `?st=` link, and a parent segment keeps layer, lens and hour.
4. The KPI strip's units follow section 4; its active cell follows the layer; a headroom cell is a count.
5. The lens menu lists every lens with a status, always shows the locked one, and the locked one opens its card; on the headroom layer no polygon is filled by headroom at national or area zoom.
6. The inspector's sections are in the order of section 8 for a station and for Japan; the screened line has no icon beside it; the caveat line is directly under it; "Hourly values are not validated." is inside both charts' cards; the related-units list has one fixed order and a basis chip on every row.
7. The status bar has exactly the seven contents of section 9, including the credit and the Method link.
8. Contrast: every pair in the table passes; `mid` and `no-value` are distinguishable under the three colour-vision simulations.
9. With a size mark set, the side row, the statement and the caveat line are visible without opening anything; the scope bar shows the marked count with its denominator and the selection; nothing covers the legend, the station card or the inspector; no word from the banned list is on screen.
10. The density mode shows MW per km² with a Total toggle and a hover that shows the unit name, the value in the current mode, the scope bar's own municipality sentence and the incomplete mark, with no station count (item 7); at national zoom headroom is one symbol per station, with no grouping, no statistic of the values, no sum and no mean; every scope-bar value follows the breadcrumb.
11. The inspector splitter resizes between 320 and 560 px by pointer and by keyboard, resets to 392 px, collapses and expands, remembers its state, and the map resizes with it and stays at least 480 px wide.
12. The time card works with every other component removed from the page, and changes only the shell's time cursor; moving the cursor from anywhere else moves the card.
13. Perception statement with screenshots at 1440 and 390 in both themes (the Designer walks it).

## 13. Not decided here

Wording (product manager, glossary), claims and figures (Validator, `key_numbers.json`), the aggregation and the production tiles (Platform), the code (Product Engineer). Stage 2 and 3 functions (scenario, siting, 3D, assistant) are not designed; this spec only keeps their places.

## 14. The other pages

Each page keeps the top bar, the rail and the status bar of section 1. Wording is the product manager's; layouts below are the project lead's picks of 2026-11-13.

**Overview (the landing page; pick C).** One sentence, then four task entries, no map. The sentence (copy: product manager): "Indicative headroom and hourly estimates of net flow, PV and total demand for {stations} distribution substations in {regions} utility areas, FY2024, built from public data. An estimate under development." The two numbers are bound to the key numbers. The four entries are buyer jobs, not a copy of the rail: **headroom** (opens the map on the headroom layer), **net flow below zero** (opens the map on the net-flow layer), **stations** (look up, mark a size, download the rows) and **data files** (one row per file, with build date and checksum). Each is a card with a name, one line and where it opens. The old heading, intro, one-substation card and compare card retire; that content lives in the inspector. The scope bar shows the national figures.

**Stations (pick A).** The stations grid of `spec-station-grid.md`: a search box, the filter chips (Area, Municipality, Reverse-flow headroom), the size mark as a chip in the filter row with its count line, one Download that acts on the list as shown, the grid's own order and sorts, and "Show on map" per row.

**Data files (pick B): one regularly published file per row.** The member term is "data file" (a glossary row comes first); "catalogue" is not used on member pages. Rows come from the pipeline's file registry, served by Platform and never typed; a file that is not in the registry is not on the page. Columns: **File, What it holds, Covers, One row per, Period, Size, Built, Checksum (SHA-256)**, and a **Download** on every row. "One row per" arrives as a code that the copy maps to words. There are no combined selectors: a file per area, per year or per kind is its own row, so the page does not change shape as the registry grows. Above the list the shell draws the own-use line and the caveat line. The page has an **empty state** (no files published) and shows a refused or failed download as the state row of `spec-station-grid.md` (no file made, one retry only where a retry can change the answer).

**Docs (pick A): a tree with an overview contents.** A tree of pages on the left (Method, Terms, Glossary, Data dictionary, release notes), the page in a single reading column, and an "On this page" contents for the current page at its top; the Method page has an overview contents that links to every section. The reading column is at most 760 px wide. Figures on a docs page come from the key numbers; none is typed.
