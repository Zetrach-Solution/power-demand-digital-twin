# Spec: screening, the member states a condition and the map shows who meets it ([#317](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/317))

Owned by the product designer. Written 2026-11-17 from the project lead's ask (screening above or below a value), the Lead's benchmark (`PGDT_state/lead/research/inspector_and_screening_benchmark_2026-11-17.md`; no product found filters on a derived statistic of a station, so the slot is ours), the Lead's corrections, and the Validator's ruling of 2026-11-17 on what a screen may and may not say. Where the benchmark and the Validator differ, the Validator wins.

## What it is

A **screen** is a condition the member types about a station's estimate; the map shows which substations meet it. It is a line the member draws on an estimate: the map shows which stations are within it, and nothing here says that a station is unusual.

It generalises "Mark a size" (`spec-shell-control.md` section 5), a one-condition screen drawn by the same rule, which stays as it is; this change does not merge the two.

## The control

A ghost button **Screen** in the map toolbar (`spec-shell-control.md` section 5, after the lens control), 32 px, outline `accent` while a screen is set. It opens a popover about 360 px wide (a bottom sheet on a phone, 44 px targets) holding the conditions.
It is a dialog (the WAI-ARIA APG Dialog pattern, made responsive): opening it moves the focus inside, Escape closes it alone, Close and Escape give the focus back to the control that opened it, and on a phone the sheet is modal (the page behind is inert and Tab stays inside).

**A condition is one sentence of four fields** (Esri's filter builder and Linear's filter bar are the pattern; the benchmark):

[Quantity] [Statistic] [Operator] [Value] [unit]

- **Quantity:** Net flow, PV, Total demand, Indicative headroom.
- **Statistic** (each of these is the station's own value; none compares a station with another):
  - "at the selected hour": the value at the time bar's hour; it is the only statistic that moves with the time bar;
  - "highest hourly value in the estimate": the year's highest hourly estimate;
  - "lowest hourly value in the estimate": the year's lowest;
  - "p-th percentile of its own hours": p is a whole number typed by the member, 1 to 99, and the percentile is taken over **that station's own** hourly values over FY2024;
  - "hours above X MW": the estimated number of hours in FY2024 at which the value is above X (the member types X); the operator and value then compare that count of hours.
  For Indicative headroom the statistic is the single served screening value, "reached or exceeded in at least 90% of FY2024 hours", with the side switch (added generation or added load) in the popover; no other statistic is offered for headroom.
- **Operator:** above, below, between, at least, at most. "Between" takes two values.
- **Value and unit:** a number typed by the member in MW (hours for the count). **No default:** nothing is screened until a value is typed; an empty field screens nothing, and an invalid field says under itself what to type and screens nothing. Full-width digits count as digits.

"+ Add condition" adds a row (at most three). A line **All conditions** (default) or **Any condition** appears from the second condition. A condition is removed by its own ghost icon button.

**Not offered, by the Validator's ruling:** any percentile or position among stations ("top 10%", "highest N", "above the area's median"); any share of capacity or utilisation; any reference to a station's deviation from others. The words "unusual", "anomalous", "outlier", "alert", "violating", "overloaded", "at risk", "critical" and "peak" appear nowhere in the control, its tag, its tooltips or its export. "Unusual stations" is not defined by the project and stays out of the product (a member who wants a condition states one).

## What the map does

Drawn by the rule of `spec-shell-control.md` section 5, "How a mark is drawn": the fill of a station that meets the condition is never touched; stations with a value that do not meet it fade to 35% on the ground; stations with **no value for the statistic** keep their hatch, are neither faded nor counted, and are counted separately in the legend. A thin `ink` ring only where the unit is wide enough, never a pass or fail colour; **at national zoom no ring is drawn at all, and the screen shows only as the fade of the stations that are not within it**, so the rings of thousands of stations never run together. Optional toggle in the popover, **Show only the substations within the screen**, off by default. Nothing is ordered; hover is the station's ordinary hover; the draw order is the register order.

## The tag

**One dismissible tag in the scope bar** (the filter token; a tag is the one place a pill shape is allowed, `spec-inspector-structure.md`, pill rule), and its close removes the screen. It carries two lines in the label role:

1. "{n} of {w} substations with a value are within the screen" with the scope named when it is not Japan ("in {scope}"). **{w} is the number of register stations for which the statistic has a value, in the breadcrumb's scope, computed in code from the served figures; it is never 5,968 unless every station has a value.** **A station is in {w} only when its outcome is decided.** Under All conditions, a station is decided when it has a value for every condition's statistic (it then meets all of them or it does not). Under Any condition, a station is decided when it meets at least one condition on a value, or when it has a value for every condition and meets none. A station that is not decided (some statistic has no value and no condition it has a value for is met) is not in {w}, stays hatched on the map and goes into the legend's no-value count. {n} counts the decided stations that meet the condition under the mode chosen, and is never typed.
2. **The condition in words, beside the tag**, with its direction, statistic, X and unit: "Estimated net flow above 3 MW at 3 May 11:00" ("estimated" is kept; "highest hourly value in the estimate" is never "peak"). **The page's own words "Hourly values are not validated." sit on the same line for every statistic**, not only the annual highest and lowest. A headroom condition also carries its statistic ("reached or exceeded in at least 90% of FY2024 hours"), its side and the headroom card's caveat line with its link, as the card words them.

The number of stations with no value for the statistic is shown in the legend, in the legend's existing words ("{k} of 5,968 have no value"), not in the tag. A screen that includes "at the selected hour" recomputes on every hour and the tag says the hour; a whole-year statistic does not move with the time bar and the tag does not name an hour. A per-area count is shown only in the fixed north-to-south order of the areas and never ordered by count.

## No list in this control

This control has no result list: the member opens a station by clicking it on the map. **Export:** a ghost button "Export the substations within the screen" in the popover writes one row per station within the screen in **register-key order**; the same condition line, {n}, {w} and the no-value count sit at the top, with the words "estimates, hourly values not validated". Measured flows do not enter the export (decision 0039). The disclosure gate of each request applies as to every export.

## URL, phone and scope

The conditions are kept in the URL (`?screen=`), so a link reopens the same screen. The screen follows the breadcrumb for the tag's denominators but draws the whole map. On a phone the popover is a bottom sheet over the map's lower part, the tag wraps and is never truncated or moved into a menu, **sits in the sheet's selection head in the flow, directly under the scope head and above the time row (never a card laid over the sheet), with the Screen button fully visible and 44 px beside it while no screen is set; once a screen is set, the tag is the one screening row, a 44 px row that opens the popover on a tap and carries the remove mark at its end, and it replaces the button, so the peek holds one screening row and not two (the selection head gives way before the tag if the peek would exceed 45% of the main area or leave the map under 200 px)**, and the **Screen** button sits in the toolbar area the phone band allows (`spec-shell-control.md` section 8); if it has none, it is the first item of the sheet's overflow menu.

## Slots (the product manager's copy rows)

`screen.button`, `screen.title`, `screen.quantity.{net,pv,demand,headroom}`, `screen.stat.{hour,highest,lowest,percentile,hours_above}`, `screen.op.{above,below,between,at_least,at_most}`, `screen.value.placeholder`, `screen.add`, `screen.match.{all,any}`, `screen.hide_others`, `screen.tag` ("{n} of {w} substations with a value are within the screen"), `screen.tag.scope`, `screen.condition` (the sentence in words), `screen.legend.novalue`, `screen.export`, `screen.export.header`. Wording is the product manager's and the Validator rules the rows that carry a claim.

## Acceptance (Playwright, en and ja, 1440 and 390, light and dark)

1. The popover offers exactly the four quantities, the statistics above and the five operators, with no default value; with no value typed the map and the tag are unchanged and nothing is counted.
2. For a screen with a known fixture, {n} and {w} equal the counts computed from the served per-station values, {w} excludes stations with no value, and the no-value count is in the legend and in neither the tag nor {w}. **A second fixture covers Any condition with two conditions:** a station that meets one condition on a value is in {w} and in {n} even though it has no value for the other; a station with a value for both that meets neither is in {w} and not in {n}; a station with no value for one and not meeting the other is in neither, stays hatched and is in the legend's no-value count.
3. The fill colour of a station within the screen equals its colour with no screen set; stations with a value that are not within it are faded to 35%; stations with no value are hatched and unchanged; the ink pixels added by rings and fade are at most 10% of the canvas at national zoom, as the mark rule measures.
4. The control, the tag and the tooltips carry no result list; the export rows are in register-key order.
5. A whole-year statistic does not change when the time bar moves; "at the selected hour" does, and the tag then names the hour.
6. The tag's second line states direction, statistic, X and unit, and "Hourly values are not validated." is on the same line for every statistic; a headroom condition also shows its statistic, side and the card's caveat with its link.
7. At 390 the tag is fully readable (wrapped, not clipped), the targets are 44 px, and the popover is a sheet. With a screen set at 375 × 812 the peek is no taller than the middle snap and the map is at least 200 px tall.
8. Walked by the designer, headed, at 1440 and 390, with the tool named in the verdict.

## Open

- The Validator ruled on 2026-11-17: the three-condition limit stands, and the Any condition denominator is the decided-stations rule above.
- Platform: whether the per-station annual highest, lowest, percentile and hours-above values are served, or whether the front end computes them from the hourly series (a build question, not a design one).
- The product manager: the copy rows, including the Japanese words for "hours above" and "percentile of its own hours".
