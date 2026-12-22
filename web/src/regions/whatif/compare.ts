import type { ScenarioKpiRow, ScenarioRunListed } from "@/data/types";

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

/** The base case a listed run's spec names, as GET /v1/scenarios/runs serves it; null when it names none. */
export type BaseCase = ScenarioRunListed["base_case"];

/** One run of a scenario comparison: its KPI rows and the base case it was screened on. */
export interface ComparedRun {
  kpis: ScenarioKpiRow[];
  base_case: BaseCase;
}

/** One KPI of a scenario comparison (#1488). A side the run lacks is null, and so is the difference: never zero. */
export interface CompareRunsRow {
  kpi: (typeof KPIS)[number];
  base: number | null;
  first: number | null;
  second: number | null;
  difference: number | null;
}

/** True when two runs name one base case: the same model, alias (the spec's default when none is written) and weather year. A missing one is not the same. */
export function sameBaseCase(a: BaseCase, b: BaseCase): boolean {
  if (!a || !b) return false;
  return (
    a.model_name === b.model_name &&
    (a.alias ?? "champion") === (b.alias ?? "champion") &&
    a.weather_year === b.weather_year
  );
}

/**
 * Two runs at one station side by side (a scenario comparison, #1488): per KPI of `KPIS` either run serves, the year without the project (the first run's
 * `<kpi>_base`), each run's value and the second's difference from the first. Null when the runs name different base cases: their years without the project
 * are not one, so nothing is set side by side. A station neither run names has no rows.
 */
export function compareRuns(first: ComparedRun, second: ComparedRun, station: string): CompareRunsRow[] | null {
  if (!sameBaseCase(first.base_case, second.base_case)) return null;
  const a = new Map(compareRows(first.kpis, station).map((r) => [r.kpi, r]));
  const b = new Map(compareRows(second.kpis, station).map((r) => [r.kpi, r]));
  return KPIS.flatMap((kpi) => {
    const x = a.get(kpi)?.scenario ?? null;
    const y = b.get(kpi)?.scenario ?? null;
    if (x === null && y === null) return [];
    return [
      { kpi, base: a.get(kpi)?.base ?? null, first: x, second: y, difference: x === null || y === null ? null : y - x },
    ];
  });
}
