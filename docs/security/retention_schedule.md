# Retention schedule

The retention schedule (docs/GLOSSARY.md) of every store that holds a member's data: how long each record is kept, what starts its period,
the legal basis, and the code that enforces it. The periods are the project lead's ruling of 2026-12-24 on #1314: a member's personal data is
deleted or anonymised 1 year after the member leaves, and admin and audit events are kept 1 year, the latest 90 days directly queryable, both by
scheduled deletion and never by hand (decision 0055). Industry pattern: a documented retention schedule with automated enforcement (ISO/IEC
27001:2022 A.8.10; APPI Article 22; PCI DSS 10.5.1).

The table below is generated: `python dbt/catalogue_facts.py --write` rewrites it from the `retention` meta of the tables in
`dbt/models/published/metadata.yml` and the `retention_schedule` of `dbt/catalogue_facts.yml`, and `--check` fails while it differs. A store
whose "Enforced by" says "none yet" names the follow-up that will enforce it. The access log's row is enforced daily by the DAG
`pgdt_record_retention` (RUNBOOK.md, "Record retention").

<!-- retention-schedule:begin: written by dbt/catalogue_facts.py --write; do not edit by hand -->
| Store | Record | Period | Trigger | Legal basis | Enforced by |
|---|---|---|---|---|---|
| pgdt_pub | metadata.access_log | 365 days | the row's age | The project lead's ruling of 2026-12-24 on #1314: audit events are kept 1 year, by scheduled deletion (ISO/IEC 27001:2022 A.8.10; PCI DSS 10.5.1) | dt/publish/retention.py |
| pgdt_pub | scenario.scenario_run | 365 days after the member leaves | the member leaves: recorded only in the identity provider, which pgdt_pub cannot read | The project lead's ruling of 2026-12-24 on #1314 (APPI Article 22; ISO/IEC 27001:2022 A.8.10) | none yet: (f) the Lead approves a trigger pgdt_pub can read (the member's leaving passed from the identity provider, or a period with no request), then the runs are anonymised by it; until then nothing is anonymised |
| identity provider (conf/gateway/realm-pgdt.json) | users (username, email, first and last name) and their Organization memberships | 365 days after the member leaves | the member leaves: the user is disabled | The project lead's ruling of 2026-12-24 on #1314 (APPI Article 22; ISO/IEC 27001:2022 A.8.10) | none yet: (b) a Keycloak service-account client with only manage-users deletes users disabled for more than 365 days and their Organization memberships, through the admin API |
| identity provider (conf/gateway/realm-pgdt.json) | login events | 365 days, the latest 90 days directly queryable (the realm: 90 days) | the event's age | The project lead's ruling of 2026-12-24 on #1314 (PCI DSS 10.5.1; ISO/IEC 27001:2022 A.8.10) | none yet: (a) the realm sets eventsExpiration and adminEventsExpiration to 31536000 seconds (conf/gateway/**) |
| identity provider (conf/gateway/realm-pgdt.json) | admin events | 365 days, the latest 90 days directly queryable (the realm: none configured) | the event's age | The project lead's ruling of 2026-12-24 on #1314 (PCI DSS 10.5.1; ISO/IEC 27001:2022 A.8.10) | none yet: (a) the realm sets eventsExpiration and adminEventsExpiration to 31536000 seconds (conf/gateway/**) |
| the API's export audit file (PGDT_AUDIT_PATH, the volume pgdt-prd-audit on pgdt-prd) | one line per export | 365 days | the line's age | The project lead's ruling of 2026-12-24 on #1314 (PCI DSS 10.5.1; ISO/IEC 27001:2022 A.8.10) | none yet: (c) a timer of conf/deploy/systemd/prd prunes the file's lines older than 365 days |
| backup copies of pgdt_pub (the encrypted archives and the restic snapshots) | every row of the backed-up schemas, as it was when the copy was taken | the copies' own retention rule (db/pub/archive_pub.py, restic's forget policy) | the copy's age | Decision 0054 (the encrypted backup archives); decision 0055 (a deletion the rule selects needs no per-run approval) | none yet: (e) the Lead rules whether a copy may hold a row past its period until the copy expires, and whether a restore re-runs dt/publish/retention.py before it serves |

Declared tables with no personal field, so no row: tenancy.tenant.
<!-- retention-schedule:end -->
