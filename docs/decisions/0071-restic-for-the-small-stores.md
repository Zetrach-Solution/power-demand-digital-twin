# 0071. restic for the small stores, piloted on the Airflow metadata database

- Date: 2026-12-11
- Decided by: the Lead, in issue #530 (part of #491), carrying out decisions 0059 and 0062; recorded by an agent job
- Status: accepted when this pull request merges
- Amends: nothing. It carries out decision 0062's point 6 and the `backups` row of decision 0059 for the small stores.

## Context

Decision 0059 names pgBackRest for the warehouse and restic for the small stores; decision 0062 brought pgBackRest to the warehouse of
record. Each small store (Airflow's metadata database, the publication database, Keycloak) is still a nightly `pg_dump` in a 7-Zip
archive, kept by `db/archive_warehouse.py`'s `to_drop` rule. On ESI nothing judges the Airflow metadata database's backup, and nothing
drills it. restic gives the small stores what pgBackRest gives the warehouse: retention, an integrity check and a restore drill done by the
tool, not by this repository's code.

## Decision

1. **Tool.** restic (BSD-2-Clause), the release binary of `restic/restic`, installed into `~/.local/bin` by
   `orchestration/host/install_user_env.sh` for the roles `svc` and `prd`, checked against its pinned sha256 from the release's
   `SHA256SUMS`.
2. **One repository per account**, local: `~/pgdt/backups/restic`. Each store is a kind: its snapshots carry the tag `<kind>` and
   hold one file, `<kind>.dump`.
3. **No plain dump on disk.** restic runs the dump command itself (`backup --stdin-from-command --stdin-filename <kind>.dump --tag <kind>`)
   and reads its standard output; a dump that exits non-zero leaves no snapshot. A restore streams it back the same way (`dump latest`).
4. **Retention by the tool**: `forget --tag <kind> --keep-daily 7 --keep-monthly 12 --prune` after each backup, the numbers of
   `db/archive_warehouse.py`'s own constants `KEEP_DAILY` and `KEEP_MONTHS`.
5. **Integrity**: `check --read-data-subset=10%` weekly, Sunday 05:00 Tokyo time.
6. **The key** is the backups' existing key, `BACKUP_ENCRYPT_PASSWORD` of the `.env` the host setting `PGDT_BACKUP_ENV_FILE` names. No
   new secret. It reaches restic only as `RESTIC_PASSWORD` in the child's environment, never on a command line and never printed.
7. **One wrapper**, `db/restic_store.py`, for every small store: `init`, `backup`, `forget`, `check`, `snapshots`, `dump_into`.
   `db/archive_warehouse.py restic <kind>` backs up and forgets; `governance/check_backup_fresh.py --restic <kind>` judges freshness
   (MAX_AGE, 26 hours); `db/pub/restore_drill.py --restic <kind>` restores into a labelled throwaway with no network and counts every
   table on both sides.
8. **The pilot** is Airflow's metadata database on `pgdt-svc`: the unit `pgdt-airflow-db-restic` daily at 03:45, after the 7-Zip run of
   03:15, and `pgdt-restic-check`. The deploy enables every restic backup and check timer by its `[Install]` (#1992); the drill stays disabled.

### What retires when

| what | retires | when |
|---|---|---|
| the Airflow metadata database's 7-Zip dump (`pgdt-airflow-db-backup`, 03:15) | replaced by restic | in a follow-up, after two clean monthly restic drills |
| the 7-Zip dumps of `pgdt_pub` and Keycloak on `pgdt-prd` | replaced by restic | in slice 2, then the same two clean drills |
| the 7-Zip writers and their `to_drop` retention for the small stores | removed | after slice 2's stores have moved |
| the 7-Zip dump of the warehouse | stays | as decision 0062 point 5 says, until E24 |

## Mainstream equivalent

restic, Borg and Kopia are the ordinary deduplicating, encrypted backup tools for files and dump streams; streaming `pg_dump` into one of
them, with the tool's own retention and a scheduled check and restore, is common practice for small PostgreSQL databases.

## Consequences

- The repository is on the same server as the data, as pgBackRest's is: it protects against a bad write and a lost volume, not against
  loss of the host. The off-site copy (E24) and key escrow (E19) are not here.
- During the pilot the Airflow metadata database is backed up twice each night, by 7-Zip at 03:15 and by restic at 03:45. The 7-Zip
  archive stays the backup of record and the off-site feed until it retires.
- The restic units ping nothing; each account's judge `*-restic-fresh` pings one Healthchecks check (`pgdt-restic-svc`, `pgdt-restic-prd`) and fails on a stale or missing snapshot or a failed restic unit (#1992).
  resticprofile's own `send-after` / `send-after-fail` hooks, each judged by its check's Healthchecks timeout, were not used. They need
  one check per unit, six where the judges use two, out of the free plan's 20. A URL shared by an account's three units would mask a
  failure, since a later success ping marks the check up again. The judge also reads the outcome, the repository's snapshots, as
  `pgdt-warehouse-pitr-check` does for pgBackRest.
