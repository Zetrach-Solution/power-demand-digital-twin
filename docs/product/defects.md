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
| S3 | Map, headroom layer | `headroom.spec.ts` flaked once; the test's name was not kept, so the flaky test is unknown. This is a test defect, not a defect a member sees. | none: not reproducible here | #255 |
| S4 | All pages (dependencies) | Web major upgrades. React 19, i18next 27 and ESLint 10 are on main (`web/package.json`). Nobody has checked whether any other major in the report is still behind: the npm registry was not reachable in this job. | none: not reproducible here | #340 |
| S4 | none (source) | `web/src/data/types.ts` line 241: a TODO in a doc comment for a claim lookup that `GridData` does not declare. The comment has no member to describe. No member sees it. | none: not reproducible here | to file |

## The run's counts

Vitest (`npm --prefix web run test`), copied from the reporter:

```
 Test Files  80 passed (80)
      Tests  535 passed (535)
```

Playwright: the first full run is `e2e.yml` run 50742583214 on main (2026-12-21), in 8 shards. Shards 1, 3 and 7 failed, and the other five passed. The failures were 5 cases in 3 tests, all on the time card's month bar at widths up to 390 px; they were the month bar's defects fixed by #1409 and the phone row's narrow track, fixed by #1461. Each shard's passed and skipped counts are in its reporter output and its HTML report (artifacts `e2e-report-50742583214-1-{1,3,7}`). The job that triaged them could not reach GitHub, so those counts are not copied here yet.
