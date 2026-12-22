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
| S2 | Map, time card at phone width | A drag on the month bar's start handle at the whole year set a window on the year's last day, so the opening-hour button then moved the cursor to that window's start, 31 March 2025, not to the opening hour. The sheet's time row (`web/src/regions/PhoneTimeRow.tsx`) draws its 44 px way back to the whole year only while a window is set, and takes that width from the month bar beside it. At 375 px the track narrows from about 79 px to about 27 px. The handle's first move set a window, the track narrowed under the pointer, and the pointer, read against the new box, lay past the year's end. Fixed: a drag maps the pointer through the track's box as it was when the press began (`hourAtX`, `web/src/regions/TimeWindow.tsx`). | `web/e2e/openingHour.spec.ts:10` (phone, en and ja; it failed at line 40) | #1409 |
| S3 | Map, time card at phone width (specs) | The specs pressed the bar at fixed fractions that land on a handle's 44 px target at phone width even at the whole year. `openingHour.spec.ts` started its brush at 0.2, inside the start handle's target. `linking.spec.ts` did the same in its reset loop, which also double-clicked at 0.9, inside the end handle's target. This is a test defect. On a phone the track is now the time panel's, at full width (#1461); the shared helper `resetByDoubleClick` (`web/e2e/helpers.ts`) double-clicks the widest stretch clear of both handles. | `web/e2e/openingHour.spec.ts:27`, `web/e2e/linking.spec.ts:382` | #1409 |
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

Playwright: the first full run is `e2e.yml` run 50742583214 on main (2026-12-21), in 8 shards. Shards 1, 3 and 7 failed, and the other five passed. The failures were 5 cases in 3 tests, all on the time card's month bar at widths up to 390 px; they were the #1409 rows above and the phone row's narrow track, fixed by #1461. Each shard's passed and skipped counts are in its reporter output and its HTML report (artifacts `e2e-report-50742583214-1-{1,3,7}`). The job that triaged them could not reach GitHub, so those counts are not copied here yet.
