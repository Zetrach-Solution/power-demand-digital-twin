# Contract changelog

Every entry is a promise to whoever consumes these artifacts. Rules in
`COMPATIBILITY.md`.

## ODCS 1.1.0 — 2026-12-18

`indicative_headroom` adds `operating_capacity_mw`, right after `capacity_mw` and with its values: the conformed name of
`dim_substation`. `capacity_mw` is deprecated (`deprecated` and `replacedBy` in its custom properties) and is removed, as a
major version, in the next data-platform release. `station_register` stays at 1.0.0; its `operating_capacity_mw`
description now names its authoritative column (documentation only).

## ODCS 1.0.0 — 2026-12-15

First machine-readable contract of each published dataset, in the Open Data Contract
Standard (ODCS) v3: `odcs/<dataset>.odcs.yaml`, one per dataset the members' API serves.
Each restates the dataset's dbt definition (columns, types, keys, units, descriptions),
its owner, its availability objective and the tests that hold its quality, and a unit
test fails when it drifts from that definition.

## 1.0.0 — 2026-08-01

First stated contract. Until now the shape of a delivered value existed only as
whatever the map builder happened to emit, which meant it could change without
anyone noticing — including us.

- `publish.yaml`: one delivered value
- **`evidence_class` is required and has no default.** Measured, estimated and
  simulated are different kinds of claim; a consumer that cannot tell them apart
  will use a projection as if it were a reconstruction.
- `tier` carries how far validation actually reaches for that station
- `confidence` may be absent. Absent is honest — most areas have no interval yet.
  Reporting zero uncertainty because none was computed would be worse than silence.
