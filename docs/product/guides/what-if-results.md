# What-if results reference

This page explains how to read the KPIs that a What-if run returns, whether you read them in the What-if tab, the result file or the
API's KPI route. It covers the KPIs and how to read them; how to submit a run is in the API contract, `dt/api/openapi.yaml`
(`ScenarioSpec`). `tests/unit/test_what_if_guide.py` checks this page against the scenario engine: each worked request below is run as
the run job runs a station. The test fails if the engine emits a KPI that has no row here, or if a row here is never emitted.

## How a result is built

- **Base case and scenario delta.** A run starts from a base case: the published estimate's model version and a weather year. Your
  project is a list of parts (added PV, added load, added storage). The result is the scenario delta, the difference the parts make
  to the base case, with its KPIs. A result is always read against its base case and is never a forecast.
- **One station per row.** Each KPI row belongs to one substation (`station_id`). In a multi-site screening the same parts run at each
  listed substation on its own base case, and each substation gets its own set of rows. KPIs from different substations are never
  summed or compared.
- **The operating margin.** The constraint KPIs compare the hourly net flow with the operating margin, a share
  (`pddt_scenarios.base_case.OPERATING_MARGIN`) of the substation's operating capacity. The margin applies in both directions: forward,
  towards the load, and reverse, towards the higher voltage. Net flow is positive towards the load and below zero towards the higher
  voltage.
- **`_base` against the scenario.** A name that ends in `_base` is the same KPI without what the run adds. At scenario level it is the
  base case itself. In a part's own row it is the frame the part is given: the base case plus the parts listed before it. The name
  without `_base` is the result with the run's parts (scenario level) or with this part added (part level). The change is the
  scenario value minus the `_base` value.
- **Order matters.** The parts are applied in the order you list them, each one to the base case as changed by the parts before it.
  Curtailment is last in, first out, so a later PV or flexible load is curtailed first.
- **Screening, not a study.** Every figure is a screening estimate on the substation's thermal limit. It is not a connection study and
  does not say whether a project can connect.

## How to read a KPI name

A name takes one of these forms:

- **A top-level KPI**, such as `overload_hours`, describes the whole scenario at the substation: all of its parts together.
- **A part's KPI**, `<position>.<type>.<kpi>`, such as `0.add_pv.curtailed_energy_kwh`, describes one part. `<position>` is the part's
  place in the spec's `modifications` list, counted from 0. `<type>` is that part's `type` (`add_pv`, `add_load` or `add_storage`). In a
  multi-site run the positions count the parts listed for each substation.
- **A sensitivity row**, `<input>.<point>.<kpi>`, such as `sweep.<percent>.overload_hours` or `profile.other.overload_hours`, is the
  same project run again with one input moved. `<kpi>` is one of the top-level KPIs in `pddt_scenarios.engine.SWEEP_KPIS` that the run has.
- **A storage sizing hint**, `storage_hint.<kpi>`, describes the battery that would keep the run's year at or under the operating margin
  on the load side.

In the table, `<i>` stands for any position, `<percent>` for any point of the input's list and `<kpi>` for any KPI in `SWEEP_KPIS`.
Hours are counts of hours in the weather year, energy is in kWh, power is in kW, and a share is a fraction from 0 to 1.

## Reference

The "Copy row" column gives the row of [`docs/product/copy/headroom.md`](../copy/headroom.md) that labels the KPI on screen, or "none"
when the tab does not show it as a row of its own.

| KPI | Meaning | Unit | Sign or direction | Emitted by | Copy row |
|---|---|---|---|---|---|
| `reverse_flow_hours`, `reverse_flow_hours_base` | Hours of net flow below zero, with the project and in the base case | hours | Higher is more hours below zero | every run | "What-if, kpi, reverse_flow_hours" |
| `overload_hours`, `overload_hours_base` | Hours whose forward net flow is above the operating margin | hours | Higher is more overload | every run | "What-if, kpi, overload_hours" |
| `overload_energy_kwh`, `overload_energy_kwh_base` | Forward net flow above the operating margin, summed over the year | kWh | At least 0; higher is more overload | every run | "What-if, kpi, overload_energy_kwh" |
| `curtailed_energy_kwh` | Every added PV's curtailed energy, summed | kWh | At least 0; 0 with no PV curtailed | every run | "What-if, kpi, curtailed_energy_kwh" |
| `load_curtailed_energy_kwh` | Every flexible load's curtailed energy, summed | kWh | At least 0 | a run with a flexible load | none |
| `<i>.add_pv.reverse_flow_hours`, `<i>.add_pv.reverse_flow_hours_base` | Hours of net flow below zero after this PV, and on the frame it is given | hours | Higher is more hours below zero | added PV | none |
| `<i>.add_pv.added_energy_kwh` | The PV's annual energy before curtailment | kWh | At least 0 | added PV | "What-if, kpi, added_energy_kwh" |
| `<i>.add_pv.curtailed_energy_kwh` | The PV's energy curtailed at the reverse operating margin | kWh | At least 0 | added PV | "What-if, kpi, curtailed_energy_kwh" |
| `<i>.add_pv.curtailed_hours` | Hours in which any of the PV is curtailed | hours | At least 0 | added PV | "What-if, flexible, hours" |
| `<i>.add_pv.curtailed_share` | Curtailed energy over the PV's annual energy | fraction | 0 to 1; higher is more curtailed | added PV | "What-if, pv, share" |
| `<i>.add_pv.firm_size_kw` | Firm size: the largest PV of this shape that the margin never curtails on its frame | kW | At least 0 | added PV, where its frame has PV | "What-if, pv, firm size" |
| `<i>.add_pv.storage_backed_firm_size_kw` | Storage-backed firm size: the largest PV of this shape that the run's storage keeps from curtailment | kW | At least the firm size | added PV, in a run with added storage | "What-if, pv, storage-backed firm size" |
| `<i>.add_load.overload_hours`, `<i>.add_load.overload_hours_base` | Overload hours after this load, and on the frame it is given | hours | Higher is more overload | added load | none |
| `<i>.add_load.overload_energy_kwh`, `<i>.add_load.overload_energy_kwh_base` | Overload energy after this load, and on the frame it is given | kWh | At least 0 | added load | none |
| `<i>.add_load.added_energy_kwh` | The load's annual energy before curtailment | kWh | At least 0 | added load | "What-if, kpi, added_energy_kwh" |
| `<i>.add_load.firm_size_kw` | Firm size: the largest load of this profile that adds no hour above the margin on its frame | kW | At least 0 | added load | "What-if, flexible, firm size" |
| `<i>.add_load.non_firm_share_needed` | The least non-firm share at which a flexible load of this size adds no overload hour | fraction | 0 to 1; 0 when the load is within its firm size | added load | "What-if, flexible, share needed" |
| `<i>.add_load.load_curtailed_hours` | Hours in which part of the load is curtailed | hours | At least 0 | flexible connection | "What-if, flexible, hours" |
| `<i>.add_load.load_curtailed_energy_kwh` | The load's energy curtailed at the forward margin, at most its non-firm share | kWh | At least 0 | flexible connection | "What-if, flexible, energy" |
| `<i>.add_load.load_curtailed_share` | Curtailed energy over the load's annual energy | fraction | 0 to 1 | flexible connection | "What-if, flexible, share" |
| `<i>.add_load.storage_backed_firm_size_kw` | Storage-backed firm size: the largest load of this profile that the run's storage keeps from adding an hour above the margin | kW | At least the firm size | added load, in a run with added storage | "What-if, flexible, storage-backed firm size" |
| `<i>.add_storage.reverse_flow_hours`, `<i>.add_storage.reverse_flow_hours_base` | Hours of net flow below zero after this store, and on the frame it is given | hours | Higher is more hours below zero | added storage | none |
| `<i>.add_storage.overload_hours`, `<i>.add_storage.overload_hours_base` | Overload hours after this store, and on the frame it is given | hours | Higher is more overload | added storage | none |
| `<i>.add_storage.overload_energy_kwh`, `<i>.add_storage.overload_energy_kwh_base` | Overload energy after this store, and on the frame it is given | kWh | At least 0 | added storage | none |
| `<i>.add_storage.charged_energy_kwh` | Energy taken from the grid to charge, before the loss | kWh | At least 0; 0 in curtailment capture | added storage | "What-if, kpi, charged_energy_kwh" |
| `<i>.add_storage.discharged_energy_kwh` | Energy the store gives back | kWh | At least 0 | added storage | "What-if, kpi, discharged_energy_kwh" |
| `<i>.add_storage.energy_capacity_kwh` | The store's energy capacity: its power times its duration | kWh | At least 0 | added storage | none |
| `<i>.add_storage.captured_energy_kwh` | Curtailed PV energy the store charges, before the loss | kWh | At least 0 | curtailment capture (`capture`) | "What-if, kpi, captured_energy_kwh" |
| `<i>.add_storage.captured_share` | Captured energy over the curtailed PV energy of its frame | fraction | 0 to 1; 0 when nothing is curtailed | curtailment capture (`capture`) | "What-if, kpi, captured_share" |
| `<i>.add_storage.schedule_clipped_energy_kwh` | Energy of the storage operating schedule that the state of charge refused | kWh | At least 0; 0 when the store can follow the plan | storage operating schedule (`schedule`) | "What-if, kpi, schedule_clipped_energy_kwh" |
| `sweep.<percent>.<kpi>` | Sensitivity curve: the project with every part's size at each point of `pddt_scenarios.engine.SWEEP_PERCENT`, in percent of the size entered | the KPI's | As the KPI | every run with a part | "What-if, curve" |
| `efficiency.<percent>.<kpi>` | Efficiency sensitivity: every store at each round-trip efficiency of `pddt_scenarios.engine.EFFICIENCY_PERCENT` | the KPI's | As the KPI | added storage | "What-if, efficiency sensitivity" |
| `duration.<percent>.<kpi>` | Every store's duration at each point of `pddt_scenarios.engine.DURATION_PERCENT`, in percent of its own | the KPI's | As the KPI | added storage | "What-if, tornado, input, duration" |
| `profile.other.<kpi>` | Every flat or demand-shaped load with the other of the two profiles | the KPI's | As the KPI | added load with a `flat` or `demand` profile | "What-if, tornado, input, profile" |
| `non_firm.<percent>.<kpi>` | Every flexible load's non-firm share at each point of `pddt_scenarios.engine.NON_FIRM_PERCENT` | the KPI's | As the KPI | flexible connection | "What-if, tornado, input, non_firm" |
| `storage_hint.power_kw` | Storage sizing hint: the power that discharges the largest hourly excess above the margin | kW | At least 0; 0 with no overload | every run where the year can recharge the store | "What-if, storage hint, power" |
| `storage_hint.energy_kwh` | Storage sizing hint: the smallest energy at which that store never runs short | kWh | At least 0 | every run where the year can recharge the store | "What-if, storage hint, energy" |
| `storage_hint.round_trip_efficiency` | The round-trip efficiency the hint is sized at (`pddt_scenarios.sizing.EFFICIENCY`) | fraction | 0 to 1 | every run | "What-if, storage hint, efficiency" |
| `storage_hint.recharge_short_kwh` | The energy that the year's hours under the margin cannot recharge: no store meets the rule, and no size is given | kWh | Above 0 | a run whose year cannot recharge the store | "What-if, storage hint, short" |

Arbitrage dispatch (`dispatch: "arbitrage"`) adds `<i>.add_storage.arbitrage_revenue_yen`,
`<i>.add_storage.arbitrage_revenue_unconstrained_yen`, `<i>.add_storage.arbitrage_revenue_lost_to_margin_yen` and
`<i>.add_storage.arbitrage_hours_limited`. Their rows are the next slice of this page, after the price source of arbitrage dispatch changes.
Until then, read them in `packages/scenario-engine/README.md`.

## Worked requests

Each request below is a complete `ScenarioSpec`. The station identifiers are placeholders. Replace them with the register keys
you are screening, and set the sizes to your project's.

**Added PV alone** ([`pv.json`](what-if-examples/pv.json)). It returns the top-level KPIs, the `0.add_pv.` rows, the sensitivity
curve and the storage sizing hint.

```json
{
  "base_case": {"model_name": "estimate", "weather_year": 2024},
  "modifications": [
    {"type": "add_pv", "station_id": "EXAMPLE/STATION_1", "size_kw": 1000}
  ]
}
```

**A flexible load with a non-firm share** ([`flexible-load.json`](what-if-examples/flexible-load.json)). It adds the
`load_curtailed_` rows and the `non_firm.` sensitivity.

```json
{
  "base_case": {"model_name": "estimate", "weather_year": 2024},
  "modifications": [
    {
      "type": "add_load",
      "station_id": "EXAMPLE/STATION_1",
      "size_kw": 1500,
      "profile": "demand",
      "connection": "flexible",
      "non_firm_share": 0.5
    }
  ]
}
```

**PV plus curtailment capture** ([`pv-capture-storage.json`](what-if-examples/pv-capture-storage.json)). The store is listed after
the PV and charges only from the PV's curtailment, so it reports `1.add_storage.captured_energy_kwh` and `captured_share`. Because
the run holds storage, the PV also reports `0.add_pv.storage_backed_firm_size_kw`.

```json
{
  "base_case": {"model_name": "estimate", "weather_year": 2024},
  "modifications": [
    {"type": "add_pv", "station_id": "EXAMPLE/STATION_1", "size_kw": 3000},
    {
      "type": "add_storage",
      "station_id": "EXAMPLE/STATION_1",
      "power_kw": 500,
      "duration_h": 4,
      "round_trip_efficiency": 0.9,
      "dispatch": "capture"
    }
  ]
}
```

**Peak-shaving storage** ([`peak-shave-storage.json`](what-if-examples/peak-shave-storage.json)). The store discharges the
forward flow above the margin and recharges from the grid below it. Read `overload_hours` against `overload_hours_base`.

```json
{
  "base_case": {"model_name": "estimate", "weather_year": 2024},
  "modifications": [
    {
      "type": "add_storage",
      "station_id": "EXAMPLE/STATION_1",
      "power_kw": 500,
      "duration_h": 2,
      "round_trip_efficiency": 0.9,
      "dispatch": "peak_shave"
    }
  ]
}
```

**A combined project** ([`combined.json`](what-if-examples/combined.json)): PV, then a load, then a store in the default dispatch.
Each part reports under its own position, `0.add_pv.`, `1.add_load.` and `2.add_storage.`, and the top-level KPIs are the three
together.

```json
{
  "base_case": {"model_name": "estimate", "weather_year": 2024},
  "modifications": [
    {"type": "add_pv", "station_id": "EXAMPLE/STATION_1", "size_kw": 800},
    {"type": "add_load", "station_id": "EXAMPLE/STATION_1", "size_kw": 600, "profile": "flat"},
    {"type": "add_storage", "station_id": "EXAMPLE/STATION_1", "power_kw": 400, "duration_h": 4}
  ]
}
```

**Multi-site screening of one load** ([`multi-site-load.json`](what-if-examples/multi-site-load.json)). The same load at two
substations. Each substation gets its own rows, and each substation's load is `0.add_load.` at that substation.

```json
{
  "base_case": {"model_name": "estimate", "weather_year": 2024},
  "modifications": [
    {"type": "add_load", "station_id": "EXAMPLE/STATION_1", "size_kw": 1000, "profile": "flat"},
    {"type": "add_load", "station_id": "EXAMPLE/STATION_2", "size_kw": 1000, "profile": "flat"}
  ]
}
```

**A storage operating schedule** ([`schedule-storage.json`](what-if-examples/schedule-storage.json)). A store with
`dispatch: "schedule"` and `schedule_kw`, its own flow from the grid with one value for each hour of the weather year (charge
positive). The file is too long to show here. It reports `0.add_storage.schedule_clipped_energy_kwh`.
