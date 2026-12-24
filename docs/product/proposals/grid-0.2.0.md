# Proposal: grid-0.2.0 and the migration of the national explorer

Product manager, 2026-10-16. **Approved by the lead on 10-16.** Slice 1 covers every area (lead, 10-16, replacing Kansai first). It applies the project lead's decision D51
(10-16): grid-0.1.0 remains the foundation, and the national explorer's functions that clients
actually care about, and would pay for, are migrated onto it, quickly.

The foundation stays grid-0.1.0's: the 500 m mesh as the unit of aggregation, run on the data
platform (Airflow, dbt, MLflow). The functions of the national explorer (build of 08-05) that
clients care about and would pay for move onto it. Redundant screens and contradictory numbers
are dropped. The next release, **grid-0.2.0**, is the hourly layer. Part (b) of grid-0.1.1 folds
into it; part (a) ships as it is.

**Sources:**
- **Code:** a read-only inventory of the explorer's generators (`pipelines/build_explorer.py`,
  `dt/foundation/build_national_studio.py`, `pipelines/build_flagship.py`). File and line
  references are to `main` on 10-16.
- **The client panel's two verdicts, of 10-16, relayed by the lead.** The panel is simulated and
  never attributed. It names six member archetypes:
  - **A**, utility and generation planners;
  - **B**, gas, retail and market players;
  - **C**, automotive and EV;
  - **D**, storage, EMS and equipment vendors;
  - **E**, housing and construction;
  - **F**, data and scenario analysts.

## Three rules that decide most rows

1. **No validation truth on a client page.** Any function that draws a measured series or a
   measured value per substation stays out of the client product: the explorer's accuracy-check tab,
   the "measured mean" and "APE" columns of its register, and the accuracy badges on its map. All
   of these read `validation.*` truth. Validation reaches clients only as the one validation
   account (`docs/product/claims/validation-account.md`, in review) and as a grade per value
   derived from the validator's results. Truth remains on the internal page, which is not
   served.
2. **One estimate, filtered by its run id.** Every hourly value comes from the FY2024 estimate
   (preliminary): the view `lab_data.estimated_demand_fy2024` (`docs/DATA_CONTRACT.md`; it puts Kyushu's January to
   March rows in the right year) with `run_id = 'stage2_pvaware_fy2024_<area>'`, the run ids listed
   under [Unreleased] in `docs/changelog/estimate.md`. It is not `estimate-0.6.5` (corrected 2026-10-16: the
   Validator found the stored values differ, and no version is named yet).
   The explorer's studio does not read it. It reads `canonical.station_features` (product
   `v5_blind`), an older product, and that is the source of one contradiction. Its functions
   move; its source does not.
3. **No number typed into a page.** The explorer types its accuracy figures into the page, and
   the tabs disagree. For example, monthly error appears as three different ranges on three tabs,
   and spatial correlation as two ranges. A figure moves only with a key in
   `docs/key_numbers.json`. Otherwise it is labelled a preliminary calculation, or it is
   dropped.

## Inventory

KEEP: moves as it is, onto the grid stack. MERGE: its function moves, rebuilt on the grid page.
DROP: does not move.

### The explorer's tabs

| Screen and function | Verdict | Who wants it, and why | Source in the current stack | Claims and validation it needs |
|---|---|---|---|---|
| **Overview tab:** a hero line, three big numbers, four "verification axes" | DROP | Nobody. Its wording ("solved blind", "firewall enforced in code") is one of the three conflicting validation stories, and its figures are typed in | — | Replaced by the "About this map" footer (grid-0.1.1) and the validation account |
| **Map tab:** substation markers by annual mean net, gross and PV | MERGE into the hourly layer | A, B, C, D: where reverse flow sits | the FY2024 estimate by run id; the grid's substation set | Values are preliminary calculations; the validation account on the page |
| Map: the net flow / total demand / PV presets | MERGE as the hourly layer's three quantities | A, B, C, D, E | the FY2024 estimate (`demand_net_mw`, `demand_gross_mw`, `pv_mw`) | As above |
| Map: PV headroom / hosting capacity preset | DROP for now | A, C, D ask for it, but the lens calls the values utility-published when most are screening estimates | `canonical.hosting_capacity` is blocked (backlog) | A claims ruling before it returns |
| Map: transmission lines | MERGE, later slice | D, for equipment siting | `lab_data.transmission_line` | Topology only. The "upstream substation" label is assigned from `node_type`, so platform checks the database for generators stored as substations first |
| Map: utility-area polygons; search by name | KEEP | A, B, C, D, E: "where does my area end", "find my site" (panel rank 5) | `public_data.admin_boundaries`; the register | None |
| Map: accuracy badges, measured-backed rings | DROP | — | They read `validation.*` truth | Replaced by a grade per value |
| Map: KPI strip | DROP | — | Typed and computed figures | — |
| **Integrated analysis tab:** an iframe of the studio | MERGE (see the studio below) | — | — | — |
| **Register tab:** list with filters | KEEP, re-sorted | A, D, F: "which substations, in my area, as a list I can cite" | `canonical.haihen_roster`, `dbt_prod.source_catalog` | Sorted by what a client asks (area, then net flow or PV), not by internal number |
| Register: "measured mean" and "APE" columns | DROP | — | They read validation truth | Replaced by a shape-error grade from the validator (panel rank 4); a claims change |
| Register: CSV download | MERGE into data-platform export | B, D, E, F: "export, stable ids, licence" (panel rank 2) | data-platform | Stable ids; a licence, which is the project lead's decision |
| Register: service area × voltage pivot | DROP | Nobody asked for it | — | — |
| Register: source registry | KEEP | F: provenance | `dbt_prod.source_catalog` | None |
| **Accuracy check tab:** per-station actual vs estimate, accuracy table | DROP from the client product | — | Validation truth (`validation.tepco_bank_fy2024_full`, `validation.flow_lt_truth`) | Stays on the internal page. Clients get the validation account and the grade |
| **Consistency tab:** our area totals against published statistics | KEEP | A, B, F: "does it add up to what the utility publishes" | Published statistics, compared after the estimate (`dt/validate/coverage_reconcile.py`); never an input | The figures come from `capture_fy2024` in key_numbers, not typed. The PV row is relabelled: it is not pv1 |
| Consistency: typed ranges | DROP | — | — | — |
| **Method tab** | DROP as a tab | — | — | One methods note, linked from the validation account. The tab's own figures disagree with the other tabs |
| **Data governance tab** | DROP | F, as a lineage need | — | data-platform-0.1.0's lineage and freshness pages replace it |
| Header: a season toggle that is hidden | DROP | — | — | — |

### The studio and the 3D twin

| Screen and function | Verdict | Who wants it, and why | Source in the current stack | Claims and validation it needs |
|---|---|---|---|---|
| **Studio: hourly net flow by area, below zero in blue** (the studio labels it reverse flow; the new view says net flow below zero, Lead 2026-10-16). It aggregates by 1 km mesh, service area, municipality or prefecture | KEEP as the lead view (panel keep list) | A, B, C, D, E: "when and where does it reverse" | the FY2024 estimate by run id, aggregated through the grid's crosswalks (substation, municipality, utility area). The studio's own source is replaced | Preliminary calculations; the validation account. Aggregates to any boundary: decision 0019 |
| Studio: time slider and playback; daily max, min and mean over the year | KEEP | A, B, C | As above | As above |
| Studio: box-select statistics | MERGE as "any area" aggregation | B, E: "draw my site and get the sum" | Grid cells | As above |
| Studio: census, land-use and population overlays | DROP for now | E, possibly later | `public_data.*` | — |
| Studio: weather fields downloaded at build time | DROP | Nobody asked | An outside download at build time | — |
| Studio: Chinese words in the Japanese copy (for reverse flow, cross-area comparison, caliber and others) | DROP: rewritten in the glossary's terms | The panel names this as a reason to end a meeting on sight | — | Glossary rows first |
| **3D twin:** columns, arcs, a weekly animation | DROP | A showpiece. Its "over capacity" count reads as congestion, and it compares against operating capacity while labelled as nameplate | — | — |
| 3D twin: the 168-hour profile of a clicked substation | MERGE into the substation card, as the full year | A, D | the FY2024 estimate | As the card |

### The substation card (panel keep list)

| Function | Verdict | Who | Source | Claims and validation |
|---|---|---|---|---|
| The explorer's card: overview, profile (one week), PV and headroom, validation section | MERGE into the grid card | A, C, D, E | the FY2024 estimate: the full FY2024 hourly series of the selected substation | Planned: the validation section becomes the tier in words from `canonical.demand.valid_tier`. As built, no per-substation tier is shown (D54; see the correction under "What the card says"). No measured series is shown |
| grid-0.1.1 part (b)'s card (name or code, area, municipality, "not yet validated", basis line) | KEEP, folded in | A, C, E | As grid-0.1.1 | As grid-0.1.1 |

## Slices

Each slice is one release, reviewed at a Friday review. The first is grid-0.2.0. The later ones
are named when they are released. D-numbers in this file are explained in
the decision list, kept in the private repository pgdt-ops at `docs/product/decision-items.md`.

> **As shipped (2026-10-17).** Slices 1 and 2 shipped together as grid-0.2.0, with the register
> and its consistency check from slice 3; the grade did not ship. Read the table below as the plan,
> and `docs/changelog/grid.md` as what shipped. Three differences: the card shows the whole year
> and typical days by month, with no picker for a single date; the per-area validation-tier counts
> are in the card's area lines; the lead view has one unit, the estimated service area. The rest
> moved to `docs/product/proposals/grid-0.3.0.md`.

| Slice | What a client sees | Why it is worth a meeting | Aims for | Needs before it is shown |
|---|---|---|---|---|
| **1: grid-0.2.0** | **For every area:** click a substation and see its FY2024 hourly net flow, total demand and PV. The card shows a year-long daily view (max, min, mean) and any day's 24 hours. Net flow below zero is shown in its own colour. The card says whether a station's series is its own, shared with another substation, or not available; the page states per area the validation-tier counts, the calibration area in Tokyo and the as-of note in the three reloaded areas (corrected 2026-10-16; see below). The page carries the validation account's page line. Includes grid-0.1.1 part (b)'s card | The question five of six archetypes ask, for each member's own area | The Friday review of 10-23, beside data-platform-0.1.0 and never at its expense. If it does not fit, the next review | The validation account approved (claims). The three open validation items (direction memo §4) stated on the page |
| 2 | The hourly lead view: net flow over all ten areas by service area, municipality or 500 m cell, with a time slider and net flow below zero in blue. Utility borders and search | The member's own area and time | A Friday review after slice 1 | Slice 1's claims, extended to all areas |
| 3 | The register, re-sorted, with a shape-error grade; the consistency check against published statistics, read from key_numbers | A citable list, and "does it add up" | A later Friday review | The validator's grade (claims) |
| 4 | Export with stable ids and a licence, through data-platform; transmission topology | Data and equipment members | A later Friday review | The licence (project lead); the upstream-substation database check |

**Slice 2, as cut (Lead, 2026-10-17).** The hourly lead view ships in grid-0.2.0 with what Platform
builds:
- the estimated service area as the only aggregation unit;
- one hour slider with playback, showing a single hour or the daily mean;
- blue for net flow below zero;
- search by name.

Deferred to the grid-0.3.0 candidates (`docs/product/proposals/grid-0.3.0.md`):
- the municipality, prefecture and 500 m cell units, which wait for the crosswalk counts;
- the custom-area total;
- the daily statistic options;
- the relative series panel.

Their copy stays in `docs/product/copy/hourly-lead-view.md`, marked "not wired until shipped".

**Why every area, not Kansai first** (lead, 10-16, from a client point). Kansai serves the
panel's members least. It is also where the country's norm2 key collisions all are, and it has
not been scored again since its 10-14 reload. One area chosen for our convenience would answer
nobody's question. Coverage is stated to the panel only when an openable build exists.

**What the card says, in words, for every station.** Each line is a glossary term first.

> **Corrected 2026-10-16, as built ([Zetrach-Solution/power-grid-dt-history#286](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/286), [Zetrach-Solution/power-grid-dt-history#301](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/301)).** Under D54's interim ruling no page shows a
> per-substation validation tier, and the series-basis words are held back per station. The card
> says only whether a station's series is its own ("Own series"), shared with another substation,
> or not available. The validation tier, the calibration area and the as-of note are stated per area,
> in the card's area line. The list below is the plan as approved, kept as written.
- **Validation tier:** "compared with measurements", "checked against the area total" or
  "not yet validated" (`canonical.demand.valid_tier`).
- **Series basis:** "Based on measured flow", "Measured shape, estimated level" or
  "Model estimate", from the station's estimation-method tier.
- **Tokyo (TEPCO):** "Calibration area: calibrated against measurements, not a blind
  estimate". This is why a Tokyo station that
  matches its measurement is not evidence for other areas (validation account).
- **Kansai, Chubu and Hokuriku:** an as-of note: their flows were reloaded on 2026-10-13 and 10-14, and the
  tier shown is from before the reload (D48, open). It is removed when they are scored again.
- **Kansai key collisions:** a station sharing a norm2 key with others is labelled
  "Series shared with another substation", or shows "Series not available". One station's curve is never shown under another's name. The
  validator's note on the series basis says which; if it is not settled by build time, those
  stations show "Series not available".

JA UI copy (the card labels, from the glossary: not yet validated, series basis, calibration
area, key collision):

<!-- cjk-ok-begin: ja-ui -->
```text
未検証
系列の根拠: 実測に基づく / 波形は実測、水準は推計 / モデル推計
標定区域:実測で標定済み。盲検の推計ではありません
他の配変と系列を共有
系列なし
```
<!-- cjk-ok-end -->

## Owners

| Work | Owner |
|---|---|
| The architecture for the hourly layer on the grid stack (the spike in progress) | platform, coordinated through the lead |
| The hourly layer and the card | platform |
| The validation account, and the tier in words | product manager writes; validator checks; project lead approves (claims) |
| The grade per value (slice 3) | validator |
| Export, ids and licence (slice 4) | control plane and platform; the licence is the project lead's decision |
| Copy in both languages, glossary rows first | product manager |
