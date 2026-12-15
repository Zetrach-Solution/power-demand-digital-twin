# Spec: the legend shows the marks in view, and a finding strip above the map ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) options 1B and 3B)

Owner: product designer. Builder: product engineer. Status: spec for the build the project lead approved on 2026-11-06 (section 1 of the [#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) combined proposal, third in the PM's order). Frame: `docs/design/wireframes/ux_options_1136.png`, points 1 and 3 (synthetic data only).

## Today

`MapLegend.tsx` is one card at the map's top-left. It is open when the map has room and a chip that opens on a tap when it has not. What it lists depends on the caller; there is no rule that every mark on the map is named. The share of stations below zero, by area, sits in the controls column (`FunctionRegion.tsx`), where a reader takes it for a control. The basemap's own lines compete with ours.

## 1B: the legend names every mark in view

1. **Rule**: every mark the map draws at the current zoom and filter is named in the legend, in words, and no mark is named that is not in view. A new mark cannot ship without a legend row (a build test enumerates the mark kinds against the legend rows).
2. **At most four mark kinds** besides the colour scale. The headroom map has: no value (hatched), long-feeder notch, and the dashed edge for daily-grain units. A substation with no estimated service area draws no mark and has no row ([#305](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/305)); the map note counts it. If a fifth appears, merge or drop one; the dashed edge is the first candidate.
3. **Layout**: the colour scale first (quantity, unit, low to high), then one row per mark in view (a sample drawn at legend size, then the words), then one row "All symbols" that opens the full list. The full list is the same component with every row shown, so it cannot drift.
4. **Closed by default on every screen** ([Zetrach-Solution/power-grid-dt-history#1643](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1643)): the legend is one pill at the map's corner, on a wide map and a phone alike, and a click or tap opens it. Whether it is open is one value shared by both maps and kept for the session (`sessionStorage`, where the browser allows); a first visit always sees it closed, and on a phone the open key is a sheet above the map's bottom edge, never over the search box. The pill names the quantity and the number of marks in view (copy keys `Legend, chip, headroom` and `Legend, chip, net flow`: the quantity, then "symbols in view: ‹count›", which stays valid at a count of one) and opens on a tap. Content stays in the DOM either way (existing behaviour, kept).
5. **Basemap**: the basemap is muted to a pale grey so that only our marks carry colour or shape. Place names stay legible: the darkest pixels of a place name reach **at least 3:1 against the background around it** (the figure for large text), measured on a screenshot at 1440; 4.5:1 is the aim where the tile layer can give it without the basemap competing with our marks. The labels are part of the raster tiles, so the lever is the tile layer's contrast and brightness. This is a basemap style change, not a change to the colour scale of the data.
6. **Tap or click on a mark** selects its station, and the card says what the mark means in the legend's own words (one source). A mark that the legend names and the card does not explain is a defect. A hover tooltip is not required; the net-flow map has one only for the day's-average mark.
7. **The method link** sits at the legend's lower edge ("How this is made") and opens the Method tab of Documentation once it exists. Until then it is not drawn.

### Not in this change

No change to the headroom colour scale, its breaks or its end colours (the Validator owns what a colour means). No new mark kind. No second map.

## 3B: the finding strip

1. **Where**: one strip directly above the map, full width of the map region, 44 px high on a tablet or wider, the same height in every state so the map never moves when the cursor, the area or the mode changes. **On a phone (under 640) there is no strip above the map: at the sheet's peek the claim and the opening sentence are folded away, and from the middle snap they show in the sheet in full (decided 2026-11-17, with the Validator's conditions below).** The sentence fits inside it (two lines at most). It is drawn whenever the build serves an as-of date; where no sentence applies it holds the time string and the date (the headroom strip, which has no time mode, the date alone). It is not a hero panel and not a card with a heading.
2. **What it says**: one sentence with its area, its hour or range, and its denominator, from data the build serves. Net-flow analysis shape (copy key `Finding, net flow`; Japanese in the copy rows): "‹time› · In the ‹area›, ‹share›% of ‹n› counted substations have estimated net flow below zero." (the glossary's "counted substations" and "estimated net flow below zero"; ‹n› is the counted substations with a value at that hour) The placeholders are filled from the build; every figure in this spec is a placeholder, and the frame shows invented lettered areas and round numbers. The sentence is built from the build's opening record, which already carries the area, the share and the margin (`opening` in the bundle); it is not typed.
3. **Which area**: the area the person has selected; with none selected, the strip reuses the ruled rows `Opening, areas` and `Opening, area, alone` from the build's opening record (the areas the opening rests on and the margin, as the build serves them), at the opening hour only, and when areas are selected only if every area the opening sentence names is among them; otherwise the strip holds the idle form above. It never names a single area as the largest on its own, and never says "the highest in Japan". The sentence never names a station.
4. **Follows the time mode**: the sentence's time part is the same string as the map's mode chip (spec-time-mode.md), so Hour, Day and Month all read true; the strip reads the grain and the cursor, never the window. The build date sits at the right end of the strip, small (copy key `Finding, as of`, which reads "Estimate built ‹date›"). It names the build date only, not the date of the utilities' flow data: a member build shows no estimate version or run id, so no release is drawn; an internal build adds the existing run label. **In Day and Month the strip shows a share only by the Validator's period rule** (`spec-time-mode.md`, "The claim the Day and Month grains rest on"): a station counts only if it has a finite value in every hour of the period, and the strip shows the share of those counted substations whose period mean is below zero, with the n of that rule beside it; it is not a share of hours. Until the build serves that share the strip shows none. The earlier Range mean wording (`share_below_zero_range`) retires with the mode.
5. **The by-area detail** (today the share-by-area list in the controls column) moves to one tab beside the series in the display region, labelled "By area". The controls column is controls only.
6. **Headroom map**: the strip reads the build's headroom summary in the same shape (the existing `No value, count` rows for the side in view, with no typed figure; no separate `Finding, headroom` key); where the build has no such summary the strip is not drawn rather than invented.
7. **The strip carries no accuracy claim** and no word that implies one. The PM and the Validator own the wording of the sentence; this spec fixes the shape only.
8. **Departure from the market**: the benchmark found no utility map with a territory-wide figure above the map. The strip stays one line with its denominator and build date for that reason; the PM has flagged the departure to the project lead.

### Relation to the time-mode spec

The mode text of `spec-time-mode.md` is the finding strip's time part. Where no strip is drawn, no mode text is drawn either (the annual headroom map has no time mode). The station card keeps its own copy of the mode text.

**The phone fold, and what it must keep** (the Validator's three conditions, 2026-11-17): (a) the legend title keeps its statistic and unit ("Headroom in at least 90% of hours (MW)"); (b) every headroom number keeps its statistic beside it, including the station card at the peek; (c) the footer disclosure and its two links stay visible at every sheet height. Acceptance: at 390, at the peek, a headroom number is never on screen without its statistic, and the status line with the global statement is drawn.

## Acceptance (Playwright, ja and en, 1440 and 390)

1. Every mark kind in view has a legend row; a view that shows only the scale shows no mark rows. A test enumerates mark kinds against rows.
2. "All symbols" lists every row and matches the rows shown in view.
3. At 390 the chip names the quantity and the count of marks in view.
4. The basemap's place names reach 3:1 against the background around them (darkest label pixels, screenshot at 1440, the figures posted with the walk); the data colours are byte-identical to before.
5. The strip is 44 px at 1024 and 1440, in every state, and is not drawn at 390 (the phone folds it into the sheet, see rule 1), and the map's top does not move when the cursor is scrubbed, an area is chosen, the grain changes or the window is brushed; it reads the area, time and denominator from the build, and changes when the area or the time mode changes.
6. Switching the grain changes the strip's time part and the map together; brushing the window changes neither.
7. The controls column contains no result, only controls; "By area" opens the share-by-area list.
8. Perception statement with screenshots.

## Open for the PM and the Validator

The wording of the sentence (PM), and whether any word in it can be read as a claim of accuracy (Validator). New glossary rows needed: "finding strip" is a design name only and never appears in page text; the visible tab name "By area" is checked against the glossary before the strings go in.
