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
| S2 | Map, basemap on | The basemap's place names are drawn at a contrast of 1.6 to 3.3:1 against the 4.5:1 that WCAG 1.4.3 asks for. The names come from the third party's raster tiles. `BASEMAP_PAINT` (`web/src/components/MapView.tsx`, issue 1291) draws the raster opaque and raises its contrast, but it cannot restyle the labels, and nobody has measured the labels since that change. | none: not reproducible here | #304 |
| S2 | Map, time card at phone width | A drag on the month bar's start handle at the whole year set a window on the year's last day, so the opening-hour button then moved the cursor to that window's start, 31 March 2025, not to the opening hour. The cause is shared with the next two rows: the sheet's time row (`web/src/regions/PhoneTimeRow.tsx`) drew its 44 px way back to the whole year only while a window was set, and took that width from the month bar beside it. At 375 px the bar's track fell from about 79 px to about 27 px under the pointer, so the handle followed the pointer to the year's end. Fixed: the way back's slot is held empty at the whole year (#1409). | `web/e2e/openingHour.spec.ts:10` (phone, en and ja; it failed at line 40) | #1409 |
| S2 | Map, time card at phone width | With a window set, a double-click on the month bar did not return to the whole year. Same cause: the narrowed track was about 27 px, and the handles' 44 px targets covered it, so the double-click landed on a handle. The row's reset icon still worked. | `web/e2e/linking.spec.ts:359` (phone; it failed at the double-click, now line 378) | #1409 |
| S2 | Map, time card at phone width | With a window set, a second drag across the month bar moved the window's end handle and did not brush a new window. Same cause: the bar had narrowed and the press landed on the end handle's target. | `web/e2e/timeMode.spec.ts:88` (at 390 px in the desktop project, en and ja; it failed at the slider's value, now line 130) | #1409 |
| S3 | Map, time card at phone width (specs) | The specs pressed the bar at fixed fractions that lie on a handle's 44 px target at phone width even after the fix: `openingHour.spec.ts` started its brush at 0.2, inside the start handle's target, and `linking.spec.ts` did the same in its reset loop, which also double-clicked at 0.9, inside the end handle's target at the whole year. This is a test defect. The shared helpers `brushYear` and `resetByDoubleClick` (`web/e2e/helpers.ts`) now start a brush from whichever end is clear of a handle, and double-click the widest stretch clear of both. Each fails with a message if the handles cover the bar, as they did before the fix. | `web/e2e/openingHour.spec.ts:27`, `web/e2e/linking.spec.ts:382` | #1409 |
| S3 | Map, headroom layer | `headroom.spec.ts` flaked once; the test's name was not kept, so the flaky test is unknown. This is a test defect, not a defect a member sees. | none: not reproducible here | #255 |
| S4 | All pages (dependencies) | Web major upgrades. React 19, i18next 27 and ESLint 10 are on main (`web/package.json`). Nobody has checked whether any other major in the report is still behind: the npm registry was not reachable in this job. | none: not reproducible here | #340 |
| S4 | Map, place names | Ward names drawn twice (the project lead's feedback tracker, 2026-11-19). The code now names each place once: the name layer draws municipality names only inside the Northern Territories, where the basemap names none (`web/src/lib/placeNames.ts`), and `web/src/lib/placeNames.test.ts` checks it. Nobody has seen it on the map since then. | none: not reproducible here | to file |
| S4 | none (source) | `web/src/data/types.ts` line 241: a TODO in a doc comment for a claim lookup that `GridData` does not declare. The comment has no member to describe. No member sees it. | none: not reproducible here | to file |

## The run's counts

Vitest (`npm --prefix web run test`), copied from the reporter:

```
 Test Files  80 passed (80)
      Tests  534 passed (534)
```

Playwright: the first full run is `e2e.yml` run 50742583214 on main (2026-12-21), in 8 shards. Shards 1, 3 and 7 failed, and the other five passed. The failures were 5 cases in 3 tests, all on the time card's month bar at widths up to 390 px; they are the four #1409 rows above. Each shard's passed and skipped counts are in its reporter output and its HTML report (artifacts `e2e-report-50742583214-1-{1,3,7}`). The job that triaged them could not reach GitHub, so those counts are not copied here yet.
