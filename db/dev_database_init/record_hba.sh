#!/usr/bin/env bash
# The client authentication of the warehouse of record on ESI (db/dev_database.py, the profile record; RUNBOOK.md, "Warehouse of record on
# ESI"). db/dev_database.py copies this file into the new container's /docker-entrypoint-initdb.d as 10_record_hba.sh, so the postgres
# image's entrypoint sources it at the first start, before the roles, restore.sh, check.sql and record_check.sql, while its temporary server
# listens on the socket alone. It rewrites the pg_hba.conf that initdb and the entrypoint wrote: the local socket's lines stay as they were
# (the init files and `docker exec ... psql` connect through it); over TCP the roles dbt_runner (dbt's prod target), pgdt_migrator
# (Flyway's, decision 0064), pgdt_engine (the published estimate's login, db/migrate_080) and dbt_dev_runner (dbt's dev target,
# db/migrate_081) alone may connect, each by scram-sha-256 with one line of the same scope, in that order, then terraform_rw and terraform_ro
# (the Terraform state's roles, infra/terraform/state_database.sql; decision 0088) to the database terraform_state alone, and every other role is
# rejected, the superuser included. A line for a role that does not exist yet is valid: pgdt_migrator, pgdt_engine and dbt_dev_runner
# are made through Flyway, after the restore. The image's own TCP lines (trust from 127.0.0.1 and ::1, and
# scram-sha-256 for every role from anywhere) go: the record publishes 127.0.0.1:15432, which every account of the server can reach. The
# server reads the file when it starts after the init files, and record_check.sql reads it back (pg_hba_file_rules) and fails the start
# unless it is so. A record made before a role's line was added here gets it from `archive_warehouse.py record admit-tcp-roles`
# (db/dev_database.py, admit_tcp_roles), which inserts the same lines (TCP_ROLE_LINES) before the reject.
pgdt_hba="$PGDATA/pg_hba.conf"
pgdt_local="$(grep -E '^[[:space:]]*local[[:space:]]' "$pgdt_hba" || true)"
if [ -z "$pgdt_local" ]; then
    echo "pgdt-db record check failed: $pgdt_hba has no local line to keep" >&2
    exit 1
fi
{
    echo "# The warehouse of record (db/dev_database_init/record_hba.sh): the local socket as the image made it; over TCP dbt_runner, pgdt_migrator, pgdt_engine and dbt_dev_runner, and terraform_rw and terraform_ro to terraform_state, alone"
    printf '%s\n' "$pgdt_local"
    echo "host all dbt_runner all scram-sha-256"
    echo "host all pgdt_migrator all scram-sha-256"
    echo "host all pgdt_engine all scram-sha-256"
    echo "host all dbt_dev_runner all scram-sha-256"
    echo "host terraform_state terraform_rw all scram-sha-256"
    echo "host terraform_state terraform_ro all scram-sha-256"
    echo "host all all all reject"
} > "$pgdt_hba"
unset pgdt_hba pgdt_local
