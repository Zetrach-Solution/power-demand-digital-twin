# Spec: the inspector's structure, one frame at every scope ([#319](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/319))

Owned by the product designer. Written 2026-11-17 from the project lead's ask (the inspector reads as a long scroll of cards; one frame the member learns once, where a later function has a place to go), the Lead's benchmark (`PGDT_state/lead/research/inspector_and_screening_benchmark_2026-11-17.md`, documentation read as text, no live screens) and the Lead's corrections to it. This file replaces the section list of `spec-shell-control.md` section 8 (the seven station sections and the five national sections) with the frame below. Controls, sizes and density stay as `spec-inspector-density.md` has them; the width, splitter, collapse and phone rules of section 8 stay.

## What the benchmark gives

Mainstream detail panels (Esri Calcite, Carbon, Atlassian, Grafana, the GIS and asset-management products) agree on: a fixed header; a few key figures that stay in view; a small row of line tabs, the same for every kind of object; one block per series or topic inside a tab; a property list for facts; chips only as labels or filter tokens, never as buttons. The inspector here drops the long scroll and takes that frame. Nothing in the benchmark touches the estimate's claims, so every rule of the specs on headroom, the caveat and the basis stays where it is; this file only moves things.

## The frame (top to bottom, the same at every scope)

1. **Header**, fixed. A label line in the label role (`mute`): the scope type and its parent ("Substation · Chiba", "Utility area · Japan"); under it the name in the title role. At most two trailing icon buttons: the overflow menu and close, 28 px square ghost buttons (`spec-inspector-density.md` rule 4). **No chip, no pill, no capsule** around the name or anywhere in the header; the station chip with its X is gone. A second-station comparison hint stays as density rule 8 words it.
2. **No key-figure block.** The selection's figures are the KPI strip's, which follows the breadcrumb (`spec-one-fact-one-place.md` sections 1 and 3); the inspector opens on its tabs, so the tab row sits directly under the header and the chart starts above the fold. The headroom figures, their statistic, side and caveat belong to the headroom page's strip and inspector (the same spec, section 4). On a phone the KPI row of the sheet is the strip.
3. **Tabs**, a row of line tabs 36 px high under the header (role `tablist`; arrows move, Home and End jump; the active tab has a 2 px `accent` underline and `ink` text, the others `mute`): **Profile**, **Data**, **Method** on the net-flow page and **Headroom**, **Data**, **Method** on the headroom page (the product manager words the labels; slots `inspector.tab.profile`, `.headroom`, `.data`, `.method`). The same three tabs, in the same order, at Japan, an area, a municipality and a station: **a tab with nothing to show at a scope shows one line saying why, it is not removed**, so a member never searches. The selected tab is kept when the scope changes (a member comparing stations stays on Profile) and is kept in the URL (`?tab=`). A later function is a **block inside one of these tabs**; if one cannot be a block, it may add a fifth tab, never a sixth, and never a card above the tabs.
4. **The tab body**, the only part that scrolls. The tabs and the header stay put. The footer line "Estimate built {date}" ends the tab body of every tab.

## The tabs

### Profile (the series over time)

One block per series, in this order: **Net flow, PV, Total demand**. **At station scope each block names its basis in its own label line** (the estimated basis, as the basis chip words it; decision 0039), so the basis is read on the chart itself and not only through the Headroom tab. Each block is a chart 160 to 180 px tall with a value axis, in the series colour of the existing rule (net flow `ink`, PV `var-pv`, total demand `mute` dashed). **One segmented control, Day | Week | Year, at the top of the tab** (28 px, `spec-inspector-density.md` rule 3; the benchmark's 24 to 28 px, the density spec's 28 stands), drives all three charts at once; it replaces the Day and Week pills. **It is a shortcut that sets the time bar's window, not a second state** (`spec-time-mode.md`, item 6): the charts always draw the current window, and no segment is selected while the window is a brushed span that equals none of the three. Day shows the 24 hours of the shared day with the cursor at the time bar's hour; Week the seven days; Year the **band chart** of section 8 (daily minimum to maximum as a tinted band, the daily median as a line, a ringed point at the lowest hour, the baseline stated when it is not zero), and the duration curve is a second view under it, not a replacement. At area scope and above the blocks show the same three series for the scope (the trend of section 8), daily mean; no station is drawn over it. "Hourly values are not validated." sits at the foot of the tab, in the card of every chart, as today.

### Headroom (the annual statistics, on the headroom page)

A property list of the headroom statistics, each row a label, a value with its unit and the statistic named in the label: the side, the annual statistic the number is, the share of hours the bound holds, **the operating capacity with its source field and the as-of date**, and the "Screened on / Not screened" line (no tick, no pass icon). The basis chip stays here as a label with "Long feeder likely" when flagged. The caveat line and its link are in the page's KPI strip, once, and are not repeated here. At area scope and above this tab holds the counts of headroom (with a value, no value, no station), each with its denominator, and the sentence that headroom is not summed; no statistic of the values is drawn. The content is specified with the page in `spec-one-fact-one-place.md` section 4.

### Data (what the figure rests on)

**A condensed property list**: rows 32 px tall, a label column of 40% of the row, `mute` labels in the label role, values in the body role, a hairline between rows, no card. Station scope: the lowest hour and its value (a row about an hour), the estimated basis, area, municipality. Then a **Related units** block: the other stations of the municipality in register order, a basis chip on every row as a label, and the one line giving how many show no value on this side (`spec-shell-control.md` section 8, item "Related units"). At area scope and above: the lens line (one sentence, the product manager's), the residual line at Japan scope only, and the **children list** (areas, then municipalities, then stations; fixed register order; each row as section 8 specifies: name, the share bar, the signed sum with its own {m}, the share below zero). **The share bar encodes the share below zero and nothing else, never a signed sum; a station row has no share bar** (a station has one value, not a share of a set). "Hourly values are not validated." ends the Data tab, above the footer line. A switch of what the list shows is a segmented control in the block's header (Areas | Municipalities | Stations) only where it switches the list (density rule 7); it is not a pill under the header.

### Method (how to read the figure)

A short text block per layer in the current tab's scope: what the layer is, its basis, its limit, and the link to the method page in the documentation. No number appears in it without its scope; no figure is typed here (the key numbers are generated). The text is in the product manager's rows.

## Scope switching

By a click on the map, a click on a row of the children list, and the breadcrumb. **There is no "By area" pill and no scope switch inside the inspector.** If a scope toggle proves necessary after the build is walked, it is a segmented control in the scope bar (`spec-shell-control.md` section 4), not in the inspector, and it is a change to that section first.

## The pill rule (inspector and map furniture)

A rounded, pill-like element is a **tag** (a label, or a filter token that can be dismissed) and nothing else. Another view of the same data is a **segmented control** (square corners at `radius-ctl`, joined, equal width). A change of subject is **navigation** (a tab, a breadcrumb, a row). A button is a rectangle at `radius-ctl`. The three things the project lead pointed at (the "By area" pill, the Day and Week pills, the station chip) each broke it; they become, in order, navigation, a segmented control and a heading.

## Width and the other bands

The width rules are those of `spec-one-fact-one-place.md` section 5: default 20% of the window between 280 and 392 px, the member's range 280 to 560, collapse by `]`. On a tablet the drawer holds the same frame at 360 px. On a phone the sheet holds, at the middle snap (60%) and above, the header, the tab row and the tab body; at the peek height it holds the KPI row (the strip's cells) and the selection head, as `spec-shell-control.md` section 8 already words it. Targets are 44 px below 1100 px; the tab row keeps its labels on one line each in both languages or scrolls horizontally inside the sheet, never wraps.

## What this changes in `spec-shell-control.md` section 8

The tables of sections for station scope and the list for national, area and municipality scope are replaced by this file's frame; the year band chart, series colours, reserved items (Assistant, Scenario compare) and the width, collapse and phone rules stay. The Assistant opens as a docked conversation under the same header and **replaces the tab body while open** (the header and tabs stay); a Scenario compare is a block in Profile, or on a wide screen a second column as today. Neither adds a region. The density spec's rules 6 (the selection is a heading), 7 (the children switch) and 8 (the hint line) are the same rules; its section titles of rule 9 become the block titles inside tabs.

## Slots (for the product manager's copy rows)

`inspector.label.{type}` (the label line by scope type), `inspector.keyfigures.asof` ("At {hour}"), `inspector.keyfigures.net`, `.pv`, `.demand`, `.headroom`, `.headroom.count` ("{n} of {m} with a value"), `.headroom.caveat`; `inspector.tab.profile`, `.headroom`, `.data`, `.method`; `inspector.tab.empty` (the one-line reason a tab has nothing at a scope); `inspector.range.day`, `.week`, `.year`; `inspector.data.*` (one row label each); `inspector.method.*` (one text row per layer). Wording is the product manager's; no row carries a number.

## Acceptance (Playwright, en and ja, 1440 and 390, light and dark)

1. At Japan, an area, a municipality and a station the inspector has the same header and the same three tabs in the same order, with no key-figure block (the tab row sits directly under the header), and the header and tab row do not scroll while the tab body does.
2. The header contains no element that looks like a button around the name (no chip, no pill, no computed `border-radius` of 9999 px or half its height); its buttons are at most two, the overflow menu and close, 28 px.
3. The inspector shows none of the strip's figures: no element repeats a KPI cell, and the headroom caveat line appears only in the headroom page's strip.
4. In Profile, one segmented control (role `tablist` or `radiogroup`, one active segment, no accent fill, 28 px) drives all three charts; there are no Day or Week pills; each chart is 160 to 180 px tall.
5. In Data, the property list rows are 32 px with a 40% label column; the related-units list and the children list are in fixed register order.
6. The selected tab survives a change of scope and is in the URL; a tab with nothing to show at a scope is present and shows one line.
7. The only pill-like elements (computed radius of half the height) in the inspector are status chips and the basis chip; none is a control.
8. Phone: the sheet's KPI row is the strip (its values are not drawn twice); at the middle snap (60%) and above the tab row and body show; the tab row stays on one line or scrolls.
9. "Hourly values are not validated." is present at the foot of the Profile, Data and Headroom tabs wherever the tab shows a value (the copy row "Inspector, hourly caveat").
10. Walked beside `C_nat_1440_dark` and `C_stn_1440_dark` by the designer, headed, at 1440 and 390, with the tool named in the verdict.

## Open

- The product manager: the copy rows above, including the tab labels in Japanese.
- The Validator's conditions of 2026-11-17 on the headroom figures (statistic, side, caveat) now apply to the headroom page's strip (`spec-one-fact-one-place.md` section 4).
- Platform: nothing; no new data is read.
