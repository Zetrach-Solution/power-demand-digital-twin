# docs/design: the product designer's specification

Owned by the product designer (`governance/policies/roles.yaml`; role charter `docs/charter/roles/product-designer.md`). The product
engineer implements it in `web/` and in the onloop canvas; a token in code that contradicts it is a defect the designer files.

| File | What it is | Status (2026-10-22) |
|---|---|---|
| `information-architecture.md` | the shell, modules and routes, the four regions, the linked-state contract and its acceptance tests, plugins | draft for grid-0.6.0 |
| `design-system.md` | principles, tokens and their meaning, type (self-hosted webfonts), spacing, components, motion, accessibility | **the Control look, chosen 2026-11-13** |
| `spec-shell-control.md` | the frame, the rail and its reserved slots, the breadcrumb, the scope bar, the map toolbar and lenses, the inspector's sections, the time panel, the status bar, tokens, contrast, acceptance ([Zetrach-Solution/power-grid-dt-history#1370](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1370) stage 1) | spec for the build, 2026-11-13 |
| `spec-inspector-density.md` | the inspector's controls and density: 28 to 32 px controls, segmented controls, ghost buttons, no capsules; Esri Calcite followed ([Zetrach-Solution/power-grid-dt-history#1370](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1370) step 3) | spec for the build, 2026-11-16 |
| `spec-one-fact-one-place.md` | the laptop frame: one fact in one place, the net-flow page without headroom, the headroom page as its own module, resizable panels ([#328](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/328)) | spec for the build, 2026-11-19 |
| `spec-screening.md` | screening: the member types a condition about a station's estimate and the map shows who meets it ([#317](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/317)) | spec for the build, 2026-11-17 |
| `spec-monitoring.md` | Monitoring as a sixth rail entry: Status first screen, validation coverage grid, area card, Data freshness; what pipeline-health status may and may not carry ([#318](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/318)) | spec for the build, 2026-11-17 |
| `spec-inspector-structure.md` | the inspector's one frame at every scope: fixed header, fixed key figures, four tabs (Profile, Headroom, Data, Method), the pill rule ([#319](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/319)) | spec for the build, 2026-11-17 |
| `tokens.reference.css` | values of every token, light and dark, in the product engineer's token format | final; becomes `web/src/styles/tokens.css` |
| `pv-in-the-shell.md` | how the national PV view becomes a module of the same product | proposal for grid-0.6.0 |
| `headroom-module.md` | the indicative-headroom module, with wireframes in `wireframes/headroom_*` | proposal; wording and claim owned by others |
| `spec-time-mode.md` | the time control: a grain (Hour, Day, Month) and a window set by a brush; Range mean retired ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) 2B, [#320](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/320)) | spec for the build, 2026-11-17 |
| `spec-navigation-by-task.md` | five task entries, in-page tabs, redirects ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) 5B) | spec for the build, 2026-11-06 |
| `spec-method-page.md` | the method page, its sections and the versioned PDF ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) point 4) | spec for the build, 2026-11-06 |
| `spec-accuracy-panel.md` | the accuracy panel at area level: Validation tab, one card per area, the special areas ([Zetrach-Solution/power-grid-dt-history#799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/799) item 18) | spec for the build, 2026-11-10 |
| `spec-station-grid.md` | the register as a data grid: filters, sort, show on map, export ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) 6B) | spec for the build, 2026-11-06 |
| `spec-legend-and-finding-strip.md` | legend of marks in view, one line finding strip above the map ([#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) 1B, 3B) | spec for the build, 2026-11-06 |
| `spec-place-name-layer.md` | place names drawn above the service-area fills, from GSI vector tiles ([#304](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/304) follow-up) | spec, 2026-11-11 |
| `rubric.md` | the review rubric and the integrity checks | in use |
| `wireframes/` | greyscale wireframe boards drawn before the Control shell: they show the structure of a module and its regions, not the frame (`spec-shell-control.md` is the frame); the single frames are in `PGDT_state/design/frames/` | structure only |
| `shell-control/` | the frame of the shell, light and dark (synthetic; reserved rail slots drawn dashed) | spec figure |
| `archive/` | superseded material, kept for history (the three looks of 2026-10) | archive |

**Audience in the frames:** the earlier shell wireframes draw the internal top bar, which has a run chip. A member build has no run chip and shows no run, estimate version or build id (decision 0033, kept by 0038); the member frames (`wireframes/headroom_member_*`) show that. Since decision 0038 a member sees the same content as an internal build (both headroom directions, tier, basis marker, designation); the run and version are the only difference.

**Everything in the images is synthetic**: invented polygons, sine curves and placeholder labels. No estimate is shown, and no real
per-substation data goes into this folder. Real-data walks, videos and screenshots stay under `PGDT_state/design/`.

**Not decided here:** wording, claims and figures (the product manager, the glossary, `docs/key_numbers.json`); the state store, router and
component code (the product engineer); the API (Platform); the look (the project lead).

The frames are rendered by scripts kept under `PGDT_state/design/tools/`, from the Fontsource npm packages (OFL-1.1) pinned in the
designer's scratch folder; the webfont reaches the product only through the product engineer's lockfile.
