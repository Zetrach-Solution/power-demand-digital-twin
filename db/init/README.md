# `db/init/`: building the database from nothing

**PostgreSQL runs these in numeric order when it starts an empty database.**
`docker-compose.yml` mounts this folder at `/docker-entrypoint-initdb.d`, and the files
run **only when the data directory is empty** (an existing volume is not touched).

| file | content |
|---|---|
| `01_extensions.sql` | extensions (PostGIS and others) |
| `02_schemas.sql` | the schemas |
| `03_roles.sql` | roles and privileges; the starting point for least privilege in production |
| `04_metadata_catalog.sql` | the table and column dictionary |
| `05`, `06`, `08_tables_*.sql` | the tables of each tier (public_data / lab_data / digital twin) |
| `09_rls_policies.sql` | row-level access control |
| `demo_data.sql` | a little seed data for a smoke test |

**There is no proprietary tier**: PGDT's raw data is open data only (#728), so no file builds a `proprietary`
schema, its tables or grants on it. The value `proprietary` stays among the sensitivity classes the dictionary
accepts (`04_metadata_catalog.sql`, decision 0020): it is a label, not a schema.

This is not the job of `db/migrate_*.sql`. **init builds the structure from nothing; a migration changes a structure that exists.**

## History (2026-07-30)

These files lived in `C:/srv/lab_database/init`, **outside the repository and without version control**.
Moving to another host would have left no way to rebuild the database structure, so they were brought here.
They hold no sensitive data (the INSERTs are dictionary rows and the demo seed only).

The table and column comments these files write into the catalog are in Japanese and stay as written: they
are values in every database built so far, and only a migration may change them.
