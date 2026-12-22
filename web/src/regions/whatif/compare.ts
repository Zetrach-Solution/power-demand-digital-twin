import type { ScenarioKpiRow } from "@/data/types";

// How a run's KPI rows pair into the compare view's rows. A module of its own, without the form's bounds, so the fixture's result file (src/data/fixture.ts) pairs
// them with the same function under the end-to-end runner too; dt/api/scenario_export.py pairs them alike (tests/fixtures/scenario_compare_cases.json).

/** The KPIs the compare view shows, in this order. Those with a `_base` row are drawn base, scenario and change; the others are the scenario's value alone. */
export const KPIS = [
  "reverse_flow_hours",
  "overload_hours",
  "overload_energy_kwh",
  "added_energy_kwh",
  "curtailed_energy_kwh",
  "charged_energy_kwh",
  "discharged_energy_kwh",
] as const;

export interface CompareRow {
  kpi: (typeof KPIS)[number];
  base: number | null;
  scenario: number;
}

/**
 * One station's compare rows from a run's KPI rows. A modification's own KPI is named `<position>.<type>.<kpi>` (pddt_scenarios.engine): it is read under its
 * bare name unless the scenario serves that name itself.
 */
export function compareRows(rows: ScenarioKpiRow[], station: string): CompareRow[] {
  const own = new Map<string, number>();
  const bare = new Map<string, number>();
  for (const r of rows) {
    if (r.station_id !== station) continue;
    const m = /^\d+\.[a-z_]+\.(.+)$/.exec(r.kpi);
    if (m) {
      if (!own.has(m[1]!)) own.set(m[1]!, r.value);
    } else bare.set(r.kpi, r.value);
  }
  const value = (k: string) => bare.get(k) ?? own.get(k);
  return KPIS.flatMap((kpi) => {
    const scenario = value(kpi);
    return scenario === undefined ? [] : [{ kpi, base: value(`${kpi}_base`) ?? null, scenario }];
  });
}
