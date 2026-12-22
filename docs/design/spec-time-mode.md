# Spec: the time control, a grain and a window ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) option 2B, rewritten by [#320](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/320))

Owner: product designer. Builder: product engineer. Rewritten 2026-11-17 for [#320](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/320): the drag across the year chart no longer averages anything; it sets a **window** (a zoom), and playback loops inside it. "Range mean" is retired, with its strings, its mode and its range chip. Frame: `docs/design/wireframes/ux_options_1136.png`, point 2 (synthetic data only). The charting library is the PE's and the designer's joint choice ([#321](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/321)); this spec holds for any library that gives a range brush.

## What is wrong in the earlier design

Dragging across the year chart set a range, and the map then showed a mean over it and stopped following the cursor. A mean over an arbitrary range needs its own denominators and claim (which stations count, whether a share is of stations or of hours), and the mode hid the cursor. A member who wants to look closely at three weeks needs a zoom, not an average.

## The change

The time control has **two independent things**, and the member sees both:

| Thing | What it is | Set by | Read by |
|---|---|---|---|
| **Grain** (Hour, Day, Month) | what the map and the cards show at the cursor: the hourly value, the mean of the cursor's day, the mean of the cursor's month | the segmented control | the map, the strip, the cards |
| **Window** | the span of time the charts show and playback loops inside; the whole of FY2024 by default | a drag on the year chart (a brush), its handles, the Profile control, the reset | the charts, playback, the cursor limits |

**Nothing is averaged over the window.** The map reads the cursor and the grain only, never the window. There is no range statistic in the product; a member who wants a day or a month takes the Day or Month grain, whose claim is below.

### Behaviour

1. **Grain control**: a three-option segmented control (radio group, not tabs) at the right of the title row of the time panel: `Hour | Day | Month`. Hour is selected on load. **Day** is the mean over the 24 hours of the calendar day that holds the cursor hour; **Month** is the mean over the calendar month that holds it. In Day and Month the arrow keys step one day or one month, and Page Up and Page Down step one day in every grain.
2. **The brush**: dragging across the year chart sets the window; the chart then shows that span. The window's two handles sit on **an overview track under the axis** (24 px high on desktop, handles 12 px wide with a 44 px touch target below 1100 px), which always shows the whole year with the window as a filled span; they can be dragged and a keyboard can move them (one hour per arrow key, one day with Shift), and a single tap on the track moves the nearer end to the tapped hour (WCAG 2.2 SC 2.5.7). The window label shows the dates with the year once at the end ("23 Jun – 10 Jul 2024"), and the hour on an end that is not at midnight; it is in the time panel's header row, never below the chart, so it is visible without scrolling at 1536 by 864. Until Day and Month are built the grain is drawn as a plain caption, not a one-segment control; on a phone a reset icon (44 px, "Show the whole year") shows in the peek only while the window is not the whole year. The smallest window is 24 hours (a designer's choice, reversible by the owner). Dragging does not change the grain and does not stop the slider. **The cursor stays where it is when it lies inside the window; otherwise it moves to the window's nearest end** and the map follows.
3. **Playback loops inside the window**: from the window's end it returns to its start. With the whole year as the window it loops the year. Play is inactive while Day or Month is the grain (it cannot run, as before).
4. **The window is shown where it is set**: a label in the time panel's title row, "Window: 1 May – 9 May", and one ghost button, "Show the whole year", at its right; the label is absent while the window is the whole year. Escape on the chart, a double-click on it and the button all return to the whole year. **The map does not show the window**: the strip and the map chip read the cursor's grain only ("Hour: 3 May 11:00", "Day mean: 3 May", "Month mean: May"), because the map's value does not depend on the window, and a screenshot of the map stays true without it.
5. **Resolution follows the window** (a build rule, so that a zoomed chart never invents data): up to 8 days the chart draws the hourly series; beyond that it draws the daily band of the year band chart (daily minimum to maximum as a tinted band, daily median as a line). **Wherever a chart draws daily or monthly means it says so on the chart ("Daily mean", "Monthly mean")**; the band chart says "Daily minimum to maximum, median".
6. **The Profile control and the window are one state, not two.** Profile's `Day | Week | Year` (`spec-inspector-structure.md`) is a **shortcut that sets the window**: Day is the calendar day that holds the cursor, Week the calendar week (Monday to Sunday) that holds it, Year the whole of FY2024. **The window wins**: the Profile charts always draw the current window and nothing else. The control shows a segment as selected only while the window equals that preset; after a brush to any other span **none of the three is selected** and the charts say the window in their own caption. Choosing a segment sets the window and nothing else (not the grain, not the cursor, which is clamped by item 2). Because there is one state, the two cannot disagree.
7. **Headroom map**: the headroom map is annual and has no time cursor. It shows no grain control and no mode chip; the window and its charts work as above.
8. **URL**: the window is `window` present or absent in the URL state (`from,to` in hours); the grain is kept as it is. The earlier `range` parameter is removed; whether an old link needs an alias is a build question, not a design one.

### The claim the Day and Month grains rest on (the Validator, 2026-11-17)

Day and Month are the means of the hourly estimates over the calendar day or month that holds the cursor hour, and they make one claim: **all hours of the period; a station counts only if it has a finite value in every hour of it.** A share below zero over a period is the share of stations whose period mean is below zero, and it is not a share of hours below zero. The count of stations behind a Day or Month figure is served or computed, never typed, and sits beside the figure with its denominator. (The old range-mean share rule retires with Range mean; its rules 1 to 4 become this rule for the two grains, and its station floor lapsed with the ruling of 2026-11-13.)

### Store

`window: [from, to]` is the whole year by default; `grain: "hour" | "day" | "month"`; the Profile control is derived from the window (`window` equal to a preset or not), never stored. A Day or Month span is computed from the cursor hour and the grain, never stored. `setWindow` clamps the cursor into the window; the playing flag is cleared by entering Day or Month, not by a window change. `range` is removed from the store.

### Strings (served from the database, not in the bundle; English here, Japanese in the copy rows of the build PR)

| Key | EN |
|---|---|
| Time mode, label | Time mode |
| Time mode, hour | Hour |
| Window, label | Window: {from} – {to} |
| Window, reset | Show the whole year |
| Window, year chart hint | Drag across the year chart to zoom |
| Chart, daily mean | Daily mean |
| Chart, monthly mean | Monthly mean |
| Chart, band | Daily minimum to maximum, median |
| Map chip, hour | Hour: {date} {hh}:00 |

The rows "Time mode, range", "Time mode, range disabled", "Map chip, range" and the Range mean strings of the earlier design are deleted in the same change, as are the range chip and its clear button. The PM puts "window" and "zoom" through the glossary before they enter prose (a term goes into the table before it goes into prose); the glossary row for "range" is revised or retired with them.

### Acceptance (Playwright, ja and en, 1440 and 390)

1. On load: Hour selected, slider live, the window is the whole year and no window label shows, map chip showing the Hour string.
2. Drag on the year chart: the grain is unchanged, the slider stays live, the window label and the reset button show, the map value is unchanged (the map reads the cursor, not the window), `data-window` is set; the cursor is clamped into the window if it was outside.
3. Playback inside a window loops from its end to its start and never leaves it; with the whole year it loops the year.
4. Profile: after a brush none of Day, Week, Year is selected and the charts' caption states the window; choosing Week sets the window to the calendar week that holds the cursor and selects Week; the Profile charts and the time bar's chart show the same span at every moment.
5. A window of 8 days or less draws hourly values; a longer one draws the band and says "Daily minimum to maximum, median"; a chart that draws means carries "Daily mean" or "Monthly mean".
6. Choose Day or Month: the map shows the day's or month's mean over the same hours as the series means and the chip says "mean"; the count of stations behind it is shown with its denominator; play is inactive.
7. Escape, double-click and the reset button each return the window to the whole year; reload with `window` in the URL reopens the same window.
8. No string, test id or DOM node contains "Range mean" or a range chip after the change.
9. Headroom map: no grain control, no chip, the year-chart note present.
10. Phone: the grain control and window label fit at 390 without covering the legend; the pinned cursor bar keeps its 44 px targets.
11. Perception statement with screenshots, as for every walk.

### Not in this change

No second map, no new analysis, no change to the colour scale, no mean over a window. If a range statistic is ever wanted it needs the Validator's words first: "Mean of the hourly estimates from {from} to {to} ({h} hours), over the {n} counted substations with a value in every hour of the range", and a share reads "Share of those {n} substations whose mean over the range is below zero".

## Label wording and phone placement (2026-11-16, kept)

- **The control has three segments: Hour | Day | Month.**
- **"Mean" sits where a mean value is read**: the map chip ("Day mean: 3 May", "Month mean: May"), each segment's tooltip and aria-label, and a one-line caption under the control naming the active grain. One label set at every width. If "Day mean" and "Month mean" are measured to fit one line at 390 in both languages, the control may carry them. The strings are PM copy rows.
- **On a phone** the control lives in the time panel when the sheet is expanded, full sheet width, under the year chart; the peek shows only play, the thin chart and the date, as the mock does. The window label and its reset button sit under the chart in the expanded panel.
