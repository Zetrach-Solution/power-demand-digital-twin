# Web defect triage (epic #1398)

The GitHub issues are the backlog; this file is only the triage that feeds them. It is deleted once every row has its issue.

Severity scale:

- **S1**: a page breaks or shows wrong data.
- **S2**: a main task is blocked, or an accessibility failure.
- **S3**: degraded, with a workaround.
- **S4**: cosmetic, or a dependency chore.

A row is a failing or flaky end-to-end test, or a report that was read. `Test` names the spec and line that reproduces the row, or says that it was not reproducible here.

## The rows

| Severity | Page | Symptom | Test | Issue |
|---|---|---|---|---|
| S2 | Map, basemap on | Some place-name colour pairs are below the 4.5:1 that WCAG 1.4.3 asks for. No third-party labels remain: the raster fallback is GSI's blank map. The page tokens (`tokens.css`) pass but for one pair: in the dark page theme, `--map-label-water` on `--bg` is short, because `tokens.css` defines no dark `--bg`. The map, though, runs in the Control frame, and there `control.css` sets `--map-label-water`, `--map-water`, `--map-land` and `--bg`. No root carries the theme, so in the dark frame `--map-label` and `--map-label-halo` keep their light values. Water names fall short in the light frame, and land labels in the dark frame. Each short pair is listed in `OPEN` in the test. The Designer has to choose the frame's values. | `web/src/lib/basemapStyle.test.ts` (the contrast table) | #304 |
| S2 | Map, time card at phone width | A drag on the month bar's start handle at the whole year set a window on the year's last day, so the opening-hour button then moved the cursor to that window's start, 31 March 2025, not to the opening hour. The sheet's time row (`web/src/regions/PhoneTimeRow.tsx`) draws its 44 px way back to the whole year only while a window is set, and takes that width from the month bar beside it. At 375 px the track narrows from about 79 px to about 27 px. The handle's first move set a window, the track narrowed under the pointer, and the pointer, read against the new box, lay past the year's end. Fixed: a drag maps the pointer through the track's box as it was when the press began (`hourAtX`, `web/src/regions/TimeWindow.tsx`). | `web/e2e/openingHour.spec.ts:10` (phone, en and ja; it failed at line 40) | #1409 |
| S3 | Map, time card at phone width | With a window set, the month bar's track is about 27 px wide at 375 px (about 42 px at 390 px), and the two handles' 44 px targets cover nearly all of it, so a press on the track reaches a handle. A double-click does not return to the whole year, and a second drag moves a handle instead of brushing a new window. The row's reset icon and the handles still work, so a member can reset, then brush. The cause is the row's width, not the gesture. One line at 375 px cannot hold the bar at about 79 px together with the play button, the two day buttons, the hour, the reset icon and the gaps. A fix needs the Designer's ruling on the peek row (section 8 of `docs/design/spec-shell-control.md`; ruling 3 of power-grid-dt-history#1538): the bar on its own line, which makes the peek about 52 px taller, or the way back outside the row. Holding the reset's slot empty at the whole year was tried and rejected: it keeps the bar at 27 px all the time. Open: the phone case of `linking.spec.ts` is expected to stay red until then. The 390 px case of `timeMode.spec.ts` may pass by about 1 px of clearance, which is a margin, not a fix. | `web/e2e/linking.spec.ts:359` (phone; it fails at the double-click, line 378); `web/e2e/timeMode.spec.ts:88` (at 390 px in the desktop project, en and ja; the second brush, line 126) | #1409 |
| S3 | Map, time card at phone width (specs) | The specs pressed the bar at fixed fractions that land on a handle's 44 px target at phone width even at the whole year. `openingHour.spec.ts` started its brush at 0.2, inside the start handle's target. `linking.spec.ts` did the same in its reset loop, which also double-clicked at 0.9, inside the end handle's target. This is a test defect. The shared helpers `brushYear` and `resetByDoubleClick` (`web/e2e/helpers.ts`) now start a brush from whichever end is clear of a handle, and double-click the widest stretch clear of both. Each fails with a message where the handles cover the track, as in the row above. | `web/e2e/openingHour.spec.ts:27`, `web/e2e/linking.spec.ts:382` | #1409 |
| S3 | Map, headroom layer | `headroom.spec.ts` flaked once; the test's name was not kept, so the flaky test is unknown. This is a test defect, not a defect a member sees. | none: not reproducible here | #255 |
| S4 | All pages (dependencies) | Web major upgrades. React 19, i18next 27 and ESLint 10 are on main (`web/package.json`). Nobody has checked whether any other major in the report is still behind: the npm registry was not reachable in this job. | none: not reproducible here | #340 |
| S4 | Map, place names | Ward names drawn twice (the project lead's feedback tracker, 2026-11-19). The code now names each place once: the name layer draws municipality names only inside the Northern Territories, where the basemap names none (`web/src/lib/placeNames.ts`), and `web/src/lib/placeNames.test.ts` checks it. Nobody has seen it on the map since then. | none: not reproducible here | to file |
| S4 | none (source) | `web/src/data/types.ts` line 241: a TODO in a doc comment for a claim lookup that `GridData` does not declare. The comment has no member to describe. No member sees it. | none: not reproducible here | to file |

## The run's counts

Vitest (`npm --prefix web run test`), copied from the reporter:

```
 Test Files  80 passed (80)
      Tests  535 passed (535)
```

Playwright: the first full run is `e2e.yml` run 50742583214 on main (2026-12-21), in 8 shards. Shards 1, 3 and 7 failed, and the other five passed. The failures were 5 cases in 3 tests, all on the time card's month bar at widths up to 390 px; they are the three #1409 rows above. Each shard's passed and skipped counts are in its reporter output and its HTML report (artifacts `e2e-report-50742583214-1-{1,3,7}`). The job that triaged them could not reach GitHub, so those counts are not copied here yet.
