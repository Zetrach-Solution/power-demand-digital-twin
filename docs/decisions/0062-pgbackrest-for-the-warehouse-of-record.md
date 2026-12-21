# 0062. pgBackRest for the warehouse of record: WAL archiving, point-in-time recovery and a monthly restore drill

- Date: 2026-12-06
- Decided by: the project lead, in the Lead session (the Lead's decisions of 2026-12-06 on issue #506); recorded by an agent job
- Status: accepted when this pull request merges
- Amends: nothing. It carries out decision 0055's later step (gap S4) and the `backups` row of decision 0059.

## Context

The warehouse of record (`pgdt-db` of the ESI account `pgdt-svc`) is the only irreplaceable state. Its only backup is the nightly
`pg_dump` in 7-Zip: a recovery point of 24 hours, a recovery time never measured, and no judge of its freshness on ESI. The standard for
a database of record is a physical backup tool with WAL archiving, point-in-time recovery, retention by the tool and an automated
restore test. Decision 0055 names pgBackRest as that tool; decision 0059 puts it in the registry (concern `backups`, ring `trial`).

## Decision

1. **Tool and place.** pgBackRest (MIT licence) runs inside the Postgres container of the warehouse, from a derived image
   (`db/pgbackrest/Dockerfile`, on `pgdt-postgis-h3:16-3.4-h3.4.2.2`). The repository is a local named volume, `pgdt-db-pgbackrest`,
   at `/var/lib/pgbackrest`, encrypted with `aes-256-cbc`; the key comes from the container's environment, by name, from the `.env`
   that `PGDT_BACKUP_ENV_FILE` names. It is on the same host as the data, so it protects against a bad write, a dropped table and a
   corrupted volume, but not against loss of the host: that stays the off-site copy's job (point 5).
2. **Schedule and retention.** A full backup on Saturday at 20:00 Tokyo time, a differential on Sunday to Friday at 00:30, an
   incremental at 08:30, 14:30 and 20:30 (not Saturday 20:30), a `check` every hour at :20 with the freshness judge after it, and
   `expire` with each backup. Retention is the tool's own: two fulls, with their differentials, incrementals and WAL. `archive_timeout`
   is 300 seconds, so the recovery point is about five minutes. The timers are written disabled; the Lead enables them after the first
   full.
3. **The change on the container.** `archive_warehouse.py record upgrade` swaps the container, never the volume: the old container is
   renamed aside and kept, the new one is made from the new image with the repository volume and four settings (`wal_level=replica`,
   `archive_mode=on`, the `archive_command`, `archive_timeout=300`), and `--undo` renames them back. The data volume is not touched in
   either direction.
4. **Judge and drill.** `governance/check_backup_fresh.py --pgbackrest` fails on a missing stanza, no backup, a stale newest backup, a
   stale full, an unencrypted repository, an archive that failed after it last succeeded, or `archive_mode` not on. A monthly drill
   (`db/pub/restore_drill.py --pgbackrest`) restores to a point 15 minutes before its start into a throwaway with no network and the
   repository mounted read-only, checks it against the live warehouse, and prints the measured RTO and RPO.
   2026-12-21 (#1355): the drill runs weekly, Sunday 06:00, and is the development database's source: with `--devdb-dump` it dumps
   the copy it has just judged whole for the development account (RUNBOOK, "Development database on ESI").
5. **The 7-Zip dump stays** as the off-site feed and the logical copy until E24 gives the off-site copy a physical form. The off-site
   recovery point stays one day. The dump is no longer the backup of record.
6. **Next:** restic for the small stores (`pgdt_pub`, Keycloak, the Airflow database), in a later slice.

### What retires when

| what | retires | when |
|---|---|---|
| nightly 7-Zip dump of the warehouse (`db/archive_warehouse.py`) | stays | as the off-site feed and logical copy until E24 |
| the dump's retention (7 daily, 12 monthly) | stays | with the dump; it is the long-term copy, the repository keeps two fulls |
| the Windows warehouse's backup chain | with the Windows host | when the move to ESI is final |
| the dumps of `pgdt_pub`, Keycloak and the Airflow database | replaced by restic | in the slice that follows this one |
| `db/archive_offsite.py` | replaced by the tool's off-site repository | with E24 |

## Mainstream equivalent

pgBackRest with WAL archiving, a repository with its own retention and a scheduled restore test is the ordinary practice for a
PostgreSQL database of record; Barman and WAL-G are the alternatives and do the same.

## Consequences

- `pg_wal` grows while the archive does not work; `archive-push-queue-max=64GiB` drops WAL past that bound, which breaks point-in-time
  recovery until the next full backup. The hourly check reports both.
- The repository volume is made by `record upgrade`, never removed by code; `expire` prunes its contents.
- Not here: restic, the off-site copy and its key escrow (E24, E19), an immutable or separate-account repository, metrics and alert rules
  (E28), and any change on the Windows host.
- The container swap and the first backup are applied by the Lead on ESI development first, then on the warehouse of record, outside
  01:45-07:00 Tokyo time with the writing DAGs paused (RUNBOOK, "Point-in-time recovery of the warehouse (pgBackRest)").
