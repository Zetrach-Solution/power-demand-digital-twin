# Copy: the data console (data-platform-0.1.3)

Product manager, 2026-10-19, for Control Plane. This is the wording for data-platform-0.1.3, after the client panel's
pre-check (10-19). The data console is English only today (Lead, 10-19); the JA rows are kept for a later language
switch. The data console is the data team's pages (glossary: data console). Control Plane places the text as given, and any change to the wording comes back
here first. The freshness page's own rows are in `freshness.md`. Every term is in `docs/GLOSSARY.md`.

**Rules the text follows.**
- No task, table, file or column names in front of a reader, and no decision or ticket numbers.
- A failure line gives the cause only where it is known; otherwise it says what did not change.
- "Certified PV capacity", never "PV capacity" alone: the PV sources are FIT certified capacity, which includes
  approved facilities not yet built (glossary: certified capacity). The grid page has said so since grid-0.2.0.

## 1. The catalogue's home page (`/dbt/`, the overview)

It replaces dbt's generic welcome text. English only, like the rest of the dbt site.

| Key | EN |
|---|---|
| Overview, heading | The project's data catalogue |
| Overview, text | This catalogue lists the tables the project's pipeline builds, what each one holds and where it comes from. Open a table to read its columns, or its lineage graph to trace it back to its sources. It is part of the data console, the data team's site, and an internal preview: not for publication. Nothing in it is a published figure. The estimate itself, and its map, are on the grid pages. |

## 2. The catalogue's PV descriptions

Each description replaces the one in the dbt sources and models. The meaning is unchanged; only the name of the
capacity is corrected.

| Key | EN |
|---|---|
| Residential PV per 1 km mesh (source) | Certified residential PV capacity (FIT, published by municipality) per 1 km mesh, placed within each municipality by dasymetric allocation. |
| Commercial PV per 1 km mesh (source) | Certified commercial PV capacity (FIT, published per facility) per 1 km mesh, placed by the facility's geocoded address. |
| PV per 500 m cell (source) | Certified PV capacity per 500 m cell. |
| PV per substation, grid roll-up (source) | Certified PV capacity per substation by area-weighted allocation over the grid, for the substations that have a roll-up row. |
| Substation PV (model) | Certified PV capacity (kW) behind each distribution substation. |
| Substation PV, residential column | Certified residential PV capacity behind the substation, in kW, rounded to 0.1 kW, allocated from the 1 km mesh by the substation's estimated service area. |
| Substation PV, commercial column | Certified commercial PV capacity behind the substation, in kW, rounded to 0.1 kW, allocated from the 1 km mesh by the substation's estimated service area. |
| Substation PV, total column | Certified residential plus commercial PV capacity behind the substation, in kW, rounded to 0.1 kW. Summed before rounding, so it can differ from the two rounded columns by 0.1 kW. |

"Strangler of …" leaves the model's description: it is a build note, and it belongs in a comment.

## 4. The freshness page's left-column footnote

It names an internal table today.

| Key | EN |
|---|---|
| Footnote, left column | Source of the left column: the project's public-data tables, as loaded, read at the time shown above. |

JA UI copy (kept for a later language switch; the freshness page, like the rest of the console, renders English today):

```text
| Footnote, left column | 左の列の出典:本プロジェクトの公開データのテーブルに取り込んだ内容を、上に示した時刻に読み取ったものです。 |
```

## 6. The catalogue's stated key per table (data-platform-0.2.0, item 3)

Product manager, 2026-10-21, for Control Plane, which puts each line in the table's `meta` as `key` and pins it to this
file. The columns are the key as each table's definition or builder declares it, as Control Plane read them. Whether
each key holds across the last two releases is the Validator's check (scope item 3); these lines state the key, not
that it is stable. English only, like the rest of the dbt site.

- **One line per table**, in the form "Key: <columns>. <one clause on what a row is>." A view with no declared key says
  so plainly.
- **The substation key members see is the register code.** Where a table is keyed by `station_id`, the line says it is
  the project's internal id, so it is never read as a member key (the station-count ladder,
  `docs/DATA_CONTRACT.md` section 2). Where the table also carries `station_key`, the line names it as the register
  code and says it is empty where there is no register counterpart.

| Key | EN |
|---|---|
| Key, canonical.mesh_substation_allocation | Key: mesh_code. One row per 1 km mesh cell, with the substation its PV is allocated to. |
| Key, canonical.substation_pv | Key: utility and station_id. One row per substation; station_id is the project's internal substation id, not the register code members see. |
| Key, public_data.pv_mesh_1km | Key: mesh_1km. One row per 1 km mesh cell. |
| Key, public_data.pv_com_mesh_1km | Key: mesh_1km. One row per 1 km mesh cell. |
| Key, public_data.pv_capacity_commercial_cells | Key: fiscal_year and mesh_1km. One row per fiscal year and 1 km mesh cell. |
| Key, public_data.fit_area_pv | Key: snapshot_end, table_code, area_label_ja, measure, quantity and size_band. One row per quarter-end, table, area, measure, quantity and size band. |
| Key, public_data.jepx_spot | Key: delivery_date, slot and area. One row per delivery date, 30-minute slot and price area; the area system holds the system price. |
| Key, public_data.flow_estimation_input | No declared key. It is a view, and the database declares no columns that identify its rows. |
| Key, grid.cell_500m | Key: mesh_code. One row per 500 m cell. |
| Key, grid.crosswalk_substation | Key: mesh_code, utility and station_id. One row per 500 m cell and substation whose service area overlaps it; station_id is the project's internal substation id, not the register code members see, which is station_key, empty where a substation has no register counterpart. |
| Key, grid.crosswalk_municipality | Key: mesh_code and municipality_code. One row per 500 m cell and municipality that overlaps it. |
| Key, grid.crosswalk_utility_area | Key: mesh_code. One row per 500 m cell, with its utility area. |
| Key, grid.pv_capacity_cell | Key: mesh_code. One row per 500 m cell. |
| Key, grid.substation_pv_area_weighted | Key: utility and station_id. One row per substation; station_id is the project's internal substation id, not the register code members see, which is station_key, empty where a substation has no register counterpart. |
| Key, grid.pv_rollup_report | Key: item. One row per named total behind the roll-up, with its residential and commercial capacity. |
| Key, grid.pv_rollup_movement | Key: class. One row per class of 1 km mesh, with the capacity the roll-up moved to a different substation. |
| Key, grid.pv_cell_weight | Key: utility_area and mesh_code. One row per 500 m cell in each utility area. |
