# Design system: the grid workbench

*Product designer. **Look: Control, light and dark, chosen by the project lead, by eye, on 2026-11-13** (relayed by the Lead); the shell, the rail, the inspector and the
tokens are specified in `spec-shell-control.md`. The Product Engineer implements it in `web/` and in the onloop canvas; a token in code that contradicts it is a defect.
Structure is in `information-architecture.md`; the review rubric is in `rubric.md`; the values of every token are in `tokens.reference.css`.
No figure typed here is a published figure; no screen text here is copy (labels in the images are placeholders the product manager replaces).*

## 1. Principles

1. **Colour means state, not decoration.** The ISA-101 restraint the explorer already follows. Chrome is neutral; colour appears
   only where it says something: the sign of net flow, the selection, a notice, an outcome. If a colour can be removed without
   losing meaning, it is removed.
2. **The workbench has one shape.** Every analysis module has the same four regions in the same places. A new module adds content to
   regions; it never adds a region, a header style or a navigation of its own.
3. **One voice per element.** A control looks the same wherever it appears (a layer row in the map module is a layer row in the PV
   module). A second style for the same job is a defect.
4. **State is visible.** Every panel says what it shows (variable, unit, period or range, and on internal builds the run). The Time region never disappears:
   when a layer has no time axis it says so.
5. **Quiet honesty.** Caveats are present and short: one line that opens to the full text. They are never louder than the data, and
   never removed.
6. **Restraint over novelty.** Mainstream components (shadcn, Radix, Tailwind) in a standard configuration; a custom component only
   where the product contributes: the map, the time region, the series view.
7. **Graphics first, text second.** Information is added by structure, not by sentences: position, a meter, colour that carries a state, a
   layer that opens on a click. A card is one line by default and opens for more. A new fact gets a visual form before it gets a
   paragraph (the validation tier is a three-step meter with its name as text for screen readers, not a sentence).

## 2. The look: Control (chosen 2026-11-13)

**Decision.** The project lead chose Control, by eye, from three options rendered on real data, on 2026-11-13, in the Lead session. Reasons given: it reads as more
professional; the menu rail shows that a page is one function among several; its information is integrated and its frame is strong. The frame is deliberately strict so
that no function adds a floating element at will (`spec-shell-control.md` section 1).

Control is a console: docked chrome (top bar, scope bar, rail, inspector, time panel, status bar) around a full-canvas map, `surface` chrome on a `bg` ground, hairlines instead of
shadows, a 6 px radius, Inter with JetBrains Mono numerals and Noto Sans JP, and an amber accent. **Dark is the showpiece and the demo default; light is the second theme.**
Both share one layout and one token set.

**Resolved earlier and kept.** The accent never appears inside a data layer: the map's selection outline is `ink`, the cursor line is `ink`, net flow as a line is `ink`, and the accent is for
controls, the active state and (through the `seq` ramp built from it) the headroom magnitude scale only. Net flow on a map stays blue (below zero) to orange-red (above zero) through `mid`; the
accent's amber is distinct from `pos`.

## 3. Tokens

Names follow the Product Engineer's placeholders (the `@theme` of `web/src/styles/index.css`: `bg`, `surface`, `ink`, `mute`, `line`,
`accent`, `neg`, `pos`, `radius-card`, `shadow-float`, `font-sans`). Values are channel triplets (`H S% L%`), read as `hsl(var(--name))`;
an opacity modifier (`bg-surface/85`) mixes the colour with transparent.

| Token | Meaning | Used for | Never used for |
|---|---|---|---|
| `bg` | page ground | behind panels | text |
| `surface` | raised card, panel | panels, cards, inputs | map data |
| `surface-2` (new) | recessed field | stat block, selected row, table header, brush ground | emphasis |
| `ink` | primary text | headings, values | decoration |
| `mute` | secondary text | labels, units, captions, axis | values that matter |
| `line` | hairline | borders, dividers, gridlines | text |
| `accent` | the one interactive colour | selection, primary button, cursor, active tab, focus ring | state of the data |
| `accent-ink` (new) | text on accent | primary button label | — |
| `neg` | net flow below zero | the diverging scale, the sign of a value | an error, a warning, a link |
| `pos` | net flow above zero (forward flow) | the diverging scale | an error, a warning |
| `mid` (new) | zero on the diverging scale | the scale's centre | a blank cell (blank is a separate hatched fill) |
| `map-water` (new; replaces `sea`) | the map's water, the ground behind the basemap | behind the basemap | cards |
| `ok` (new) | a positive system outcome | saved, loaded | data |
| `accent-text`, `map-land`, `map-water`, `map-road`, `map-park`, `no-value`, `chip`, `chip-ink`, `var-pv`, `font-mono` (new) | the accent as text; the basemap's ground, water, roads and parks; a cell with no value (always hatched); a quiet chip; PV's line colour; the numerals face | see `spec-shell-control.md` section 10 | content that is not the thing named |
| `var-net`, `var-pv`, `var-demand` (new) | the colour of a *variable* wherever it is a line, in every module | net flow (`ink`), PV and total demand (`mute`, dashed) series; the same in the map module, the PV module and the series view | an area or a state |
| `series-1 … series-10` (new) | categorical series colours, checked for colour-vision types | several series or areas in one chart; the selected one full strength, others dimmed; with more than six on a chart, also label the lines | state |
| `seq-0 … seq-4` (new) | a one-hue sequential ramp built from `accent` | quantities with no sign (PV capacity) | net flow |
| `radius-card`, `radius-ctl` (new), `shadow-float`, `font-sans` | shape and depth | all components | — |

Rules:

- **Net flow always reads blue (below zero) to red (above zero) through the zero colour.** This is a data convention, not a theme.
  A look may tune the hues; none may change the order or reuse them for anything else. Error, warning and link never use `neg` or
  `pos`.
- **Sequential and diverging scales never share a hue family** in one view. PV capacity uses the `seq` ramp; net flow uses
  `neg`/`mid`/`pos`.
- **The scale is fixed by default: one colour means one number for the whole view** (Lead's ruling, 2026-10-22). The build computes the scale for the
  period (for example from the 95th percentile of the absolute net flow over the year) and serves it through the API; no module computes its own. A scale
  that follows the hour exists only as an explicit, labelled toggle in the Function region, off by default, and the legend names which scale is active.
  A colour whose meaning drifts with the cursor breaks "colour means state". The legend sits on the map it colours and states the basis of the scale in
  words; this document types no value.
- **Contrast.** Computed from the hex values in `tokens.reference.css` (WCAG 2.x ratio; text needs at least 4.5, large text and non-text at least 3). The full table for both
  themes is in `spec-shell-control.md` section 10. Every text pair passes 4.5. `line` is decoration: a control's boundary must also be marked by a fill or the focus ring, not by `line` alone.
  `pos` on `surface` in the light theme is 3.5, so it is used for the scale, lines and large figures, never for small body text.

## 4. Type

- **Family.** Inter (variable) for Latin, JetBrains Mono (variable) for numerals that are compared or shown large, and Noto Sans JP for Japanese, **self-hosted through the Fontsource npm packages** `@fontsource-variable/inter` 5.3.0, `@fontsource-variable/jetbrains-mono` 5.3.0 and `@fontsource/noto-sans-jp` 5.3.1 (all OFL-1.1 by their licence field). The Product Engineer imports it per weight, from the build, with the package pinned in the lockfile. No Google Fonts or any
  external host. 
- **Weight and payload.** Fontsource cuts each weight into unicode-range slices, so a page fetches only the glyph slices it draws. Measured on
  the mock-up's net-flow module (three weights): about 47 slice files, 460 to 630 KB depending on the family. Each weight adds roughly a third, so
  **use 400 and 600 only** (500 for the mono numerals). Record the real payload in the build's report.
- **Fallback stack.** `'Inter Variable', 'Noto Sans JP', system-ui, 'Hiragino Kaku Gothic ProN', 'Yu Gothic UI', Meiryo, sans-serif`.
- **Numerals are tabular everywhere a number is compared** (tables, the cursor readout, axes): `font-variant-numeric: tabular-nums`.
- **Scale for reading pages** (size / line height, px; Japanese body needs the taller line). Console surfaces (the frame in `spec-shell-control.md`) use the scale in that spec's section 10:

| Role | Size / line | Weight | Used for |
|---|---|---|---|
| display | 26 / 34 | 600 | the Overview heading, a single headline value |
| title | 17 / 24 | 600 | a panel's subject (the selected station), a page heading |
| heading | 15 / 22 | 600 | the top bar's product name, a card heading |
| body | 14 / 22 | 400 | reading pages, table cells |
| control | 13 / 20 | 600 | buttons, chips, inputs, rail items |
| caption | 12 / 18 | 400 | units, captions, axis, notices |
| overline | 10 / 14, +0.07 em | 600 | region labels ("FUNCTION", "TIME") |

- Reading pages (validation account, about) set body text at 14 / 24 in a column of about 40 full-width characters per line, never the full panel width.
- No italics for Japanese. No letter-spacing on Japanese body. No bold above 600. No all-caps for Japanese (overline is Latin only).
- Line breaks: allow the browser's default `line-break: strict`; never force a break in the middle of a word such as the fiscal-year heading
  (grid-0.5.1 split it across two lines at phone width: keep headings from wrapping by shortening the heading in the top bar on a phone).

## 5. Spacing, layout, shape

- **Base unit 4 px.** Steps: 4, 8, 12, 16, 24, 32, 48. Panel padding 12 (dense) or 16. Card gap 12. Page gutter 16 on a phone, 24 on a desktop.
- **Breakpoints:** phone up to 639 (bottom bar and a bottom-sheet inspector); tablet 640 to 1099; desktop from 1100 (full layout). Tested widths: 375, 1024, 1440.
  **Tablet split (measured on grid-0.6.0 walks):** the height is divided between map, Time region and Display once, not re-keyed on every
  height change (a keyboard or toolbar would rebuild the map). The map keeps at least 340 px at 1024x768 and 768x1024; the Time region
  is compact there (the Product Designer, #302): one line of the cursor bar (the grain, the time, play and the slider) over the thin
  month strip, with no year chart. A short tablet (about 1024x600) is outside the 340 px promise by design: its time panel is the
  one-row form, and it degrades without overlap.
- **Frame sizes (desktop defaults):** top bar 46, scope bar 50, rail 56 (48 on a tablet), inspector 392 (resizable 360 to 480), time panel 112, status bar 26. The map takes the rest.
  The splitter snaps the inspector to collapsed. Sizes are remembered in the browser, not in the URL. The frame and its eight places are in `spec-shell-control.md` section 1.
- **Tablet (640 to 1099):** the inspector becomes a drawer over the map (360 px), the rail shows icons only, the time panel stays.
- **Touch targets:** at least 44 by 44 on a phone, at least 32 high on a pointer device. (grid-0.5.1 had area chips at 27 and a slider
  track at 18.) The hour cursor's grab handle is at least 24 wide on a desktop and 44 on a phone.
- **Radius:** `radius-card` for panels and cards, `radius-ctl` for buttons, inputs, chips (chips are fully rounded). **Depth:** only the floating
  map controls and the station sheet carry `shadow-float`; panels are flat and separated by `line`.

## 6. Components

Every component below exists once. A module composes them; it does not restyle them.

**Shell** (the frame is specified in `spec-shell-control.md`; these are its components)
- *Top bar:* logo and name, the breadcrumb, search, then info, notifications (when they have content), language and account. Internal builds add the run chip.
- *Scope bar:* the scope name and hour, the three flow values, the headroom count, one line of context; the active layer's cell underlined.
- *Rail:* icon above a short label, the active item filled with `surface-2` and marked by a 2 px `accent` bar at its left edge; reserved slots are not drawn. On a phone it is the bottom bar.
- *Status bar:* the seven fixed contents of `spec-shell-control.md` section 9, including the caveat line and the basemap credit. It replaces the footer. No banner, no dot larger than 7 px.
- *Language control:* a two-option segmented control, on every page including the PV module.

**Panels**
- *Panel header:* overline label left, a small action right. *Splitter:* a 4 px hit area with a visible grip on hover and keyboard focus,
  resizable with arrow keys. *Collapse:* each side panel collapses to a 32 px strip with its icon.

**Map region**
- *Toolbar* (top left): the layer switch, the lens control and, on the headroom layer at station scope, the side switch. *Legend card* (bottom left): title with layer and unit, the lens line, ramp, end labels, the no-value swatch with its count. One legend per view.
- *Zoom control*, *selection outline* (2.4 px, `ink`), *selection callout* (name and headline value), *hover tooltip* (name, value and time, one line each). The basemap credit is one line in the status bar, never a block that covers the map. Nothing else floats over the map (`spec-shell-control.md` section 7).
- Cell borders are hairlines that thin out at national zoom; a polygon is never outlined heavier than the selection.

**Time region**
- *Play* (round, `accent`), *resolution* (segmented: hour, day), *cursor readout* (title weight, tabular), *brush strip* (a mini series of the
  selected variable over the period with the range as a tinted box and the cursor as a line), *landmark ticks* from the API.
- When the active layers have no time axis it shows an inline empty state saying so and why. It is never hidden.

**Function region**
- *Layer row* (radio or check, name, small unit), *chip* (filter value), *select*, *primary button*, *series row* (visibility, name, unit, remove),
  *"add series"* action. An analysis picker with a parameters area below it and one primary button.

**Display region**
- *Series card:* subject and sub-line (variable, unit, and on internal builds the run), the chart with the shared cursor line, a readout row (values at the cursor).
- *Ranking row:* name, a bar in the layer's own colour, value. *Table:* sticky header, right-aligned tabular numbers, rows 28 high.
- *Station card:* heading, one line of facts, the typical-day chart first; caveats and sources folded beneath (section 7).

**Feedback**
- *Empty state:* what will appear and how to cause it, in a dashed box. *Loading:* a skeleton of the final shape in `surface-2`, never a spinner
  alone, and the previous frame stays under it. *Error:* names what failed and offers one action; never a blank panel.
- *Caveat fold:* one `notice` line that opens to the full text, same behaviour everywhere (station card, register, validation).
- *Badge:* the validation tier, the basis marker and the held-back designation, on member and internal builds alike (decision 0038). Neutral fill; it never uses `neg` or `pos`.

## 7. Motion

Motion is feedback, never ornament. **Defaults:**

| What | Duration | Curve |
|---|---|---|
| hover, press, focus ring | 100 ms | ease-out |
| a panel opens, collapses, resizes by command | 200 ms | ease-out |
| map fill change when the cursor moves | none while playing; 120 ms fade on a single jump | linear |
| chart cursor | follows the pointer exactly; no easing | — |
| route change | 150 ms cross-fade of the module area only; the shell does not move | ease-in-out |

- **Play must hold the display rate.** A frame that cannot be drawn in time is skipped, not queued. The review measures the frame rate on a
  GPU-backed browser; a number from software rendering says nothing about the product (grid-0.5.1: about 1.7 frames/s in software rendering,
  60 with GPU flags).
- `prefers-reduced-motion`: no fades or slides; Play still works because it is the user's command.
- No parallax, no bounce, no decorative animation, no auto-playing media. grid has no audio or video, and none should be added without a task
  that needs it.

## 8. Accessibility floor

- Text contrast as in section 3. Focus is visible: a 2 px `accent` ring with 2 px offset on every interactive element, never removed.
- **Everything reachable by pointer is reachable by keyboard.** The map's areas are reached through search, the register and the series rows;
  the cursor moves with arrow keys when the Time region has focus (test L13 in the IA).
- Ids are unique on a page. Hover-only information has a focus equivalent. Colour is never the only carrier: the sign of net flow also appears as a signed value.
- The language attribute follows the language control.

## 9. One basemap (Lead's ruling, 2026-10-22; written as built)

The whole product uses **one basemap source**: a self-hosted PMTiles file (OpenStreetMap data in Protomaps' tile schema), drawn in a style of ours whose every colour is a `--map-*` token (`map-land`, `map-water`, `map-road`, `map-park`, and the label and coast tokens), in a light and a dark theme (`web/src/lib/basemapStyle.ts`). Every module, the PV module included, uses it. The file is served from our own host or the loopback, and the style names no third-party host. Where a build names no file (`VITE_BASEMAP_PMTILES_URL`), the Geospatial Information Authority's blank map (白地図, `xyz/blank`, zoom 5 to 14: boundaries and coastlines, no names) is the fallback, with the place-name layer naming the municipalities over it, and an empty `VITE_BASEMAP_URL` draws the background only (the end-to-end builds).

- **Credit:** one short mark at the map's bottom right with an info button for the other credits and the terms. The licence needs "OpenStreetMap contributors"; Protomaps' name sits beside it.
- **Place names:** below zoom 6 the map names only the ten utility areas (`spec-place-name-layer.md`, "National scale"); the basemap's own place names start at zoom 6.
- **National scale:** the land fill below zoom 7 is its own token (`landNational`), easing to `land` by zoom 8, and the dark theme draws the coastline there.

## 9a. The national opening view (as built)

The opening view fits Japan's extent with the same margin on every load. Where the canvas has room to spare, which is where the extent is limited by the width, the stations are lifted clear of what lies at the map's foot, the legend pill; the lift is taken only when it costs no scale (the zoom stays within 0.005 of the unlifted fit). Where the canvas is tight, the margin is the fixed one.

## 9b. Colour rules for values (added 2026-10-24)

- **Sequential, not rainbow.** A magnitude uses one sequential ramp (`seq-0..4`); a signed quantity uses the diverging ramp (`neg`, `mid`, `pos`). A multi-hue rainbow is not used for values. The benchmark portal's rainbow-style bands work only because the numbers sit on the swatches (they put red beside green), which is not a model to copy.
- **Stepped or continuous is a build decision, the labelling is ours.** Whatever the number of steps (5 to 8 is the range we expect), the legend states the statistic and unit, shows the end values, and never relies on colour alone.
- **Band edges are build values.** They are served with the data (the fixed-scale rule) and never typed into the front end. Edges are finer where a decision is made (low values) and coarser above.
- **Open top band:** label it "and above" or state the cap in the legend; do not leave an end silent.
- **Bottom band, zero, no value are three states.** The lowest band means "a value exists and is small"; zero is a value; no value is hatched, with a reason on selection. Under colour-vision simulation all three must stay distinct.
- **Non-colour cues, one meaning each:** hatch = no value; heavy ring = selected. A cue is named in the legend and is at least 3:1 against the map.
- **Input for the headroom legend** (from the benchmark note `PGDT_state/design/references/hosting_capacity/NOTES.md`): eight irregular bands from under 0.3 to above 5 MW on a rainbow ramp. For our legend: a sequential ramp, the 90-percent statistic in the title, an explicit bottom-band meaning, a deliberate open top, band edges served with the data.

## 9c. The caveat pattern (added 2026-10-24)

- **Beside the value, one line, on purpose.** The limit sits next to the number it limits (the project's honesty point); the benchmark portals put theirs in a gate or an About panel, away from the number.
- **One line, then the claim reference.** The line is the product manager's copy row; the full text sits behind a reference (a "claim" link or disclosure) and is the same text in the export. The designer does not write either.
- **Length and place:** the line wraps to two lines at most at 390 and sits directly under the value (card) or directly beside it (table); it never moves to a banner or a footer for a value-bearing view. The shell's footer line remains the one global statement.
- **Never decorative.** No icon-only warning; no colour that implies a status the caveat does not claim.
- **Audience:** member and internal builds use different rows (copy keys); the pattern is the same.

## 9d. The data-as-of pattern (added 2026-10-24)

- Every pop-up in the benchmark portals carries a refresh date. For us each value that a person may act on shows **when it was built and for which run**, in the same place every time: a muted row under the value on the station card ("data as of" plus the built date), and the same two fields as columns in the export.
- Member builds show the built date and no run or version label (the Lead's 2026-10-23 ruling); internal builds show both.
- The footer's status row covers the whole view; the per-card row is for a value that can be read out of context (a card, an export row, a screenshot).
- Date format follows the language's convention and is part of the glossary; the row's label is a copy key.

## 10. What this document does not decide

- Wording on screen (the product manager and the glossary), and every claim and figure (`key_numbers.json`, the validation account).
- The state store, the router and the components' code (the Product Engineer), the API (Platform).
- The look: the project lead's, by eye (chosen 2026-11-13, section 2).

## 11. Files

`tokens.reference.css` · `spec-shell-control.md` · `shell-control/` · `wireframes/` · `information-architecture.md` · `pv-in-the-shell.md` · `rubric.md`.
A token in `web/` that contradicts this specification is a defect, and the designer files it.
