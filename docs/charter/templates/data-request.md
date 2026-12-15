# Template: data-request ticket

*Copy into a new Linear ticket. Labels: `type` › `data-request`, `role` › `platform`,
and the `source` of the experiment brief it serves.*

---

**Title:** [data] name of the dataset

## What
The dataset, and the fields that matter.

## Why
The experiment brief it serves, and what the quick look found. Formal ingestion is
requested only after a quick look found a signal.

## Source dossier
- Location, and how it was found
- Format
- Terms of use
- Coverage: utilities, years, granularity
- Vintage: when it was published, and whether the publisher revises it

## Classification
Public observation, validation truth, or examiner statistic, and who confirmed it.
Anything that is not public observation stays on the validation side outside the
calibration area.

## Needed by
A date, and what waits on it.

## Done-check
The table exists with its DDL in `db/`; it is classified in
`metadata.table_catalog`; the content hash of the source file is recorded; the
contracts pass; connected as the estimation role, the table can be read.
