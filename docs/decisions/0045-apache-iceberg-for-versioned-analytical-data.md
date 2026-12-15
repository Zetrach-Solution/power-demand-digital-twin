# 0045. Apache Iceberg for versioned analytical data

- Date: 2026-11-18
- Decided by: project lead (Lead session, 2026-11-18 JST; recorded below)
- Status: accepted when the project lead approves the pull request that carries this record; extended by 0060 (the catalog, the object store, the write and read paths)

## Context

Two problems this project has already had come from keeping versioned analytical data in shared PostgreSQL tables. A run id added to a shared estimate table pollutes every consumer that groups without filtering by run (the map's weekly series among them; CLAUDE.md, "Changing the map"). The Paper A baseline is kept as a whole frozen database container, because there is no cheaper way to pin a state of the tables.

## Mainstream equivalent

An open table format over Parquet files, which gives tables snapshots, tags, time travel, schema evolution and atomic writes, readable by many engines. Apache Iceberg is the most widely supported one: DuckDB, Spark, Trino, AWS Athena, Snowflake and Databricks read it. Delta Lake, which the roadmap also names, offers the same features but its broad engine support centres on Spark and Databricks; Iceberg is chosen because it is engine-neutral and has an open REST catalogue.

## Decision

1. **Iceberg holds the project's versioned analytical data.** First the hourly estimate of every run, kept side by side; then the frozen baseline as a tag, the scenario outputs of later analysis modules, and the raw source files.
2. **PostgreSQL stays the serving and transactional store.** The publication database behind the API, the register, identity and PostGIS work stay where they are.
3. **Work starts after the December demo** and goes through the platform engineer ([#326](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/326)). The first slice moves one consumer to read a pinned snapshot and expresses golden's reference as a snapshot id; the contracts that change are named in that pull request and the full contracts run after it.

## Consequences

- A consumer reads a named snapshot, so a new run cannot change what it reads by accident.
- The frozen baseline can become a tag instead of a separate container, once the first slice has shown it reproduces the same values.
- Versions stay in tags and changelogs, never in names (decision 0026); an Iceberg tag is such a tag.

## Evidence

- The project lead, Lead session, 2026-11-18 JST: adopt Iceberg, the mainstream solution, for the registry-of-versions idea they had wanted for the data. Paraphrased in English.
- Issue [#326](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/326).
