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
| S3 | Map, headroom layer | `headroom.spec.ts` flaked once; the test's name was not kept, so the flaky test is unknown. This is a test defect, not a defect a member sees. | none: not reproducible here | #255 |
| S4 | All pages (dependencies) | Web major upgrades. React 19, i18next 27 and ESLint 10 are on main (`web/package.json`). Nobody has checked whether any other major in the report is still behind: the npm registry was not reachable in this job. | none: not reproducible here | #340 |
| S4 | Map, place names | Ward names drawn twice (the project lead's feedback tracker, 2026-11-19). The code now names each place once: the name layer draws municipality names only inside the Northern Territories, where the basemap names none (`web/src/lib/placeNames.ts`), and `web/src/lib/placeNames.test.ts` checks it. Nobody has seen it on the map since then. | none: not reproducible here | to file |
| S4 | none (source) | `web/src/data/types.ts` line 241: a TODO in a doc comment for a claim lookup that `GridData` does not declare. The comment has no member to describe. No member sees it. | none: not reproducible here | to file |

## The run's counts

The Playwright suite did not run in this job: the headless Chromium could not be installed. `playwright install --with-deps --only-shell chromium` stopped at apt (`Unable to connect to security.ubuntu.com:https`, exit code 100). Then `playwright install --only-shell chromium` stopped at the download (`Failed to download Chrome Headless Shell 160.0.8195.19 (playwright chromium-headless-shell v1259)`). The task's stop rule applies, so this list has no Playwright rows and no expected-fail spec.

Vitest (`npm --prefix web run test`), copied from the reporter:

```
 Test Files  80 passed (80)
      Tests  533 passed (533)
```

Playwright: not run (passed, failed, flaky and skipped are unknown).
