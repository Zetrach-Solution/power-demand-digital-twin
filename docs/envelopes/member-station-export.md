---
id: member-station-export
status: accepted
classes: [claims, leaves_the_project]
paths:
  - dt/api/station_list_export.py
  - dt/api/app.py
  - dt/api/routes/exports.py
  - dt/api/store.py
  - dt/api/openapi.yaml
  - docs/product/copy/workbench.md
  - docs/product/copy/workbench-controls.md
  - docs/product/copy/register-sources.md
  - docs/product/proposals/station-level-export.md
  - docs/proposals/2026-11-08_member_station_export.md
  - web/src/components/StationExport.tsx
  - web/src/lib/stationExport.ts
  - web/src/lib/stationExport.test.ts
  - web/e2e/stationExport.spec.ts
  - web/src/data/schema.d.ts
  - tests/unit/test_api_station_list_export.py
  - tests/unit/test_api_contract_agreement.py
---

# Envelope: the member station-list export

## Scope

The station-list export for signed-in members: `GET /v1/export/stations` and `GET /v1/export/stations/count`, the file's columns and header, the size limit, the audit line, its copy rows, and the web side's panel and download button. It is the work that [#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281) (requirement) and [Zetrach-Solution/power-grid-dt-history#1345](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1345) (first build) set out. Because the file is handed to the member to keep, it is decision 0027 class 6 (anything that leaves the project), and this envelope names that class (decision 0043).

## Limits

A covered change holds to all of these:

- **Members only.** The routes answer only signed-in members, behind the gateway, and nothing in the change serves them without login.
- **Data stays private until ESI phase 4 ends.** The change makes no public tier, mirror or bulk public file.
- **Columns.** The file carries only the columns the Validator ruled member-safe (issue [#281](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/281), comment 6791191589, and the disclosure check on [Zetrach-Solution/power-grid-dt-history#1345](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1345), comment 6813793834): `station_key`, `station_name`, `area`, `municipality`, `operating_capacity_mw`, `headroom_load_mw`, `headroom_generation_mw`, `headroom_note` and `caveat`, plus the service area the build already serves to members in the GeoJSON form. It carries no held-back designation, no tier, no layer, no run id, no basis column and no measured value. A further column comes only after a new Validator ruling.
- **Disclosure policy.** `governance/policies/disclosure.yaml` is not in `paths`: a change to the disclosure policy or to the size limit goes to the project lead.
- **Terms.** The terms line is "for the member's own use, not to be redistributed" until the project lead decides the licence.
- **Figures.** No figure in the file header or the copy is typed by hand: it comes from `docs/key_numbers.json` through `{kn:}`, or from the build.
- **Audit.** The audit line records the member's subject. The routes answer 503 until the audit location passes its preflight.
- **Copy and page text.** The only copy rows that may change are the station-list export's rows and its button and panel labels. No row or page text that states accuracy, coverage, trust or validation changes under this envelope, in `docs/product/copy/` or in `web/`.
- **Copy pins.** Every copy pin under `web/` points at a merged commit, and the rows it serves are rows already approved there.
- **The Validator.** Every covered pull request has the Validator's READY at its head. The gate refuses a class 6 change without one (decision 0043).

The files listed in `paths` are covered only for changes inside this scope. A change to a listed file that falls outside the scope is not covered, and it goes to the project lead. `dt/api/app.py`, `dt/api/store.py`, `dt/api/openapi.yaml`, the copy files and `web/src/data/schema.d.ts` carry more than the export. The web side is named file by file: a file the station-list export shares with another feature (for example `web/src/lib/export.ts`) is not listed, so a change to it goes to the project lead.

## Excludes

These stay with the project lead:

- making any part public, or sending files to anyone outside the members;
- a column that reads validation or examiner data, or that reveals a held-back state, a tier or a run;
- a change to `governance/policies/disclosure.yaml` or to the size limit;
- changing the licence or the terms line;
- anything in decision 0042 §3 or 0043.
