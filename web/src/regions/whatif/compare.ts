import type { ScenarioKpiRow, ScenarioRunListed, ScenarioSpec } from "@/data/types";

// How a run's KPI rows pair into the compare view's rows. A module of its own, without the form's bounds, so the fixture's result file (src/data/fixture.ts) pairs
// them with the same function under the end-to-end runner too; dt/api/scenario_export.py pairs them alike (tests/fixtures/scenario_compare_cases.json).

/**
 * The KPIs the compare view shows, in this order. Those with a `_base` row are drawn base, scenario and change; the others are the scenario's value alone. A
 * schedule store's clipped energy (#1968, pddt_scenarios.d3_added_storage in its `schedule` mode) follows the storage KPIs, and an arbitrage store's revenue
 * rows (#2048, its `arbitrage` mode: yen, then the hours the margin cut its plan) come last: only a run with one has them, never a zero.
 */
export const KPIS = [
  "reverse_flow_hours",
  "overload_hours",
  "overload_energy_kwh",
  "added_energy_kwh",
  "curtailed_energy_kwh",
  "charged_energy_kwh",
  "discharged_energy_kwh",
  "schedule_clipped_energy_kwh",
  "arbitrage_revenue_yen",
  "arbitrage_revenue_unconstrained_yen",
  "arbitrage_revenue_lost_to_margin_yen",
  "arbitrage_hours_limited",
] as const;

/**
 * The sensitivity curve's sizes in percent of the size entered, and the scenario KPIs kept at each, as pddt_scenarios.engine.sweep names them:
 * `sweep.<percent>.<kpi>`. Neither the compare rows nor the part rows read them, nor the storage sizing hint's `storage_hint.<kpi>`
 * (tests/fixtures/scenario_compare_cases.json).
 */
export const SWEEP_PERCENT = [25, 50, 75, 150, 200, 300, 400] as const;
export const SWEEP_KPIS = [
  "reverse_flow_hours",
  "overload_hours",
  "overload_energy_kwh",
  "curtailed_energy_kwh",
] as const;

/**
 * The scenario-level KPI a flexible load's curtailed energy sums under, and the sweep keeps beside `SWEEP_KPIS` (pddt_scenarios.engine.LOAD_CURTAILED): only
 * a run with a flexible load has it. Never a compare row nor a part row: a load's own curtailment is its connection rows (`loadConnectionsOf`).
 */
export const LOAD_CURTAILED = "load_curtailed_energy_kwh";

/** An added PV's or added load's storage-backed firm size (pddt_scenarios.engine.STORAGE_BACKED, #1809): only a run with storage has it. A connection row. */
export const STORAGE_BACKED = "storage_backed_firm_size_kw";

/**
 * A capture store's own KPIs (#1846, pddt_scenarios.d3_added_storage in its `capture` mode): the curtailed PV energy it charges in kWh and that energy's
 * share of the curtailed PV, a fraction. Part rows only, after the storage KPIs: a capture store always follows an added PV, so its run is combined.
 * A run without them has no row, never a zero.
 */
export const CAPTURE_KPIS = ["captured_energy_kwh", "captured_share"] as const;

type RowKpi = (typeof KPIS)[number];
type Kpi = RowKpi | (typeof CAPTURE_KPIS)[number];
/** The part rows' KPIs in the order shown: the tab's, then a capture store's. */
const PART_ORDER: readonly Kpi[] = [...KPIS, ...CAPTURE_KPIS];
type Modification = NonNullable<ScenarioSpec["modifications"]>[number];
type Kind = Modification["type"];
type Connection = Extract<Modification, { type: "add_load" }>["connection"];

/**
 * One added load's connection figures in a succeeded run (#1681), as pddt_scenarios.d2_added_load names them: its position in the order entered (from 0),
 * its connection, its firm size in kW, and with a flexible connection the hours, energy in kWh and share of its energy curtailed (null for a firm one).
 * An added PV (#1801, pddt_scenarios.d1_added_pv) has no connection (null): its firm size, then the hours and share of its energy curtailed (#1840), its
 * energy null as the run's "Curtailed energy" row already prints it; a run from before #1840 has its sizes alone. In a run with storage, either has
 * its storage-backed firm size in kW (#1809, pddt_scenarios.sizing.storage_backed_firm_size); absent otherwise.
 */
export interface LoadConnection {
  position: number;
  type: "add_load" | "add_pv";
  connection: Connection | null;
  firmSizeKw: number;
  storageBackedKw?: number;
  curtailedHours: number | null;
  curtailedKwh: number | null;
  curtailedShare: number | null;
}

/**
 * The added loads' and added PVs' firm-size and connection figures at the station, in the order entered: each part's own `<position>.<type>.<kpi>` rows,
 * or for a run of one part the bare rows the fixture serves. A part without a firm size (a run from before #1681, or #1801 for PV) has none.
 * dt/api/scenario_export.connection_rows is its twin in the result file (tests/fixtures/scenario_compare_cases.json).
 */
export function loadConnectionsOf(
  rows: ScenarioKpiRow[],
  station: string,
  modifications: Modification[],
): LoadConnection[] {
  const at = new Map(rows.filter((r) => r.station_id === station).map((r) => [r.kpi, r.value]));
  const one = modifications.length === 1;
  return modifications.flatMap((m, position) => {
    if ((m.type !== "add_load" && m.type !== "add_pv") || m.station_id !== station) return [];
    const kpi = (k: string) => at.get(`${position}.${m.type}.${k}`) ?? (one ? at.get(k) : undefined) ?? null;
    const firmSizeKw = kpi("firm_size_kw");
    if (firmSizeKw === null) return [];
    // The API leaves the default connection, firm, unwritten; an added PV has none.
    const connection = m.type === "add_load" ? ((m.connection as Connection | undefined) ?? "firm") : null;
    const flexible = connection === "flexible";
    // An added PV's curtailed energy is already the run's "Curtailed energy" row, so its connection rows carry the hours and the share alone (#1840).
    const pv = m.type === "add_pv";
    return [
      {
        position,
        type: m.type,
        connection,
        firmSizeKw,
        storageBackedKw: kpi(STORAGE_BACKED) ?? undefined,
        curtailedHours: pv ? kpi("curtailed_hours") : flexible ? kpi("load_curtailed_hours") : null,
        curtailedKwh: flexible ? kpi(LOAD_CURTAILED) : null,
        curtailedShare: pv ? kpi("curtailed_share") : flexible ? kpi("load_curtailed_share") : null,
      },
    ];
  });
}

/** Each connection figure's "What-if, flexible" copy row, in the order shown. */
export const CONNECTION_KPI_ROW = {
  firm_size_kw: "What-if, flexible, firm size",
  [STORAGE_BACKED]: "What-if, flexible, storage-backed firm size",
  load_curtailed_hours: "What-if, flexible, hours",
  load_curtailed_energy_kwh: "What-if, flexible, energy",
  load_curtailed_share: "What-if, flexible, share",
} as const;
/** An added PV's connection figures by pddt_scenarios.d1_added_pv's names and their copy rows: its sizes, then its curtailed hours and share (#1840). */
const PV_KPI_ROW = {
  firm_size_kw: "What-if, pv, firm size",
  [STORAGE_BACKED]: "What-if, pv, storage-backed firm size",
  curtailed_hours: "What-if, flexible, hours",
  curtailed_share: "What-if, pv, share",
} as const;
type ConnectionKpi = keyof typeof CONNECTION_KPI_ROW | keyof typeof PV_KPI_ROW;

/** A connection figure's copy row by its part's type: an added PV's have their own (#1801, #1809, #1840), every other figure its "What-if, flexible" row. */
export const connectionKpiRow = (type: LoadConnection["type"], kpi: ConnectionKpi): string =>
  (type === "add_pv" ? (PV_KPI_ROW as Record<string, string>)[kpi] : undefined) ??
  (CONNECTION_KPI_ROW as Record<string, string>)[kpi]!;

/**
 * A part's connection figures as named rows, `firm_size_kw`, the storage-backed firm size when the run holds storage, then the curtailment rows it has: a
 * flexible load's `load_curtailed_*`, an added PV's `curtailed_hours` and `curtailed_share`, as the result file's `part<n>.<kpi>` reads them.
 */
export function connectionKpis(l: LoadConnection): { kpi: ConnectionKpi; value: number }[] {
  const pv = l.type === "add_pv";
  const all: [ConnectionKpi, number | null][] = [
    ["firm_size_kw", l.firmSizeKw],
    [STORAGE_BACKED, l.storageBackedKw ?? null],
    [pv ? "curtailed_hours" : "load_curtailed_hours", l.curtailedHours],
    [LOAD_CURTAILED, l.curtailedKwh],
    [pv ? "curtailed_share" : "load_curtailed_share", l.curtailedShare],
  ];
  return all.flatMap(([kpi, value]) => (value === null ? [] : [{ kpi, value }]));
}

/**
 * A part's own KPIs a combined project shows: the flow KPIs are the scenario's, one connection's, so a part's own flow KPIs are not drawn. A capture store's
 * (`CAPTURE_KPIS`) come last.
 */
export const PART_KPIS: readonly Kpi[] = PART_ORDER.slice(3);

export interface CompareRow {
  kpi: RowKpi;
  base: number | null;
  scenario: number;
}

/** One part's own KPI in a combined project (#1493): its position in the order entered (from 0), its kind, the KPI and its value. */
export interface PartRow {
  position: number;
  type: Kind;
  kpi: Kpi;
  scenario: number;
}

interface Own {
  position: number;
  type: Kind;
  kpi: string;
  value: number;
}

/** The station's scenario-level KPIs by name and its parts' own, named `<position>.<type>.<kpi>` (pddt_scenarios.engine); combined when a part past the first has one. */
function split(rows: ScenarioKpiRow[], station: string) {
  const bare = new Map<string, number>();
  const own: Own[] = [];
  for (const r of rows) {
    if (r.station_id !== station) continue;
    const m = /^(\d+)\.([a-z_]+)\.(.+)$/.exec(r.kpi);
    if (m) own.push({ position: Number(m[1]), type: m[2] as Kind, kpi: m[3]!, value: r.value });
    else bare.set(r.kpi, r.value);
  }
  return { bare, own, combined: own.some((o) => o.position > 0) };
}

/**
 * One station's compare rows from a run's KPI rows. A run of one part reads that part's own KPI under its bare name unless the scenario serves that name itself;
 * a combined project (two or more parts) keeps the scenario's KPIs alone here, and its parts' own are its part rows (`partRows`).
 */
export function compareRows(rows: ScenarioKpiRow[], station: string): CompareRow[] {
  const { bare, own, combined } = split(rows, station);
  if (!combined) for (const o of own) if (!bare.has(o.kpi)) bare.set(o.kpi, o.value);
  return KPIS.flatMap((kpi) => {
    const scenario = bare.get(kpi);
    return scenario === undefined ? [] : [{ kpi, base: bare.get(`${kpi}_base`) ?? null, scenario }];
  });
}

/** A combined project's part rows at the station, by position and then the KPI order; none for a run of one part, whose own KPIs are its compare rows. */
export function partRows(rows: ScenarioKpiRow[], station: string): PartRow[] {
  const { own, combined } = split(rows, station);
  if (!combined) return [];
  return own
    .flatMap((o) => (PART_KPIS.includes(o.kpi as Kpi) ? [{ ...o, kpi: o.kpi as Kpi }] : []))
    .sort((a, b) => a.position - b.position || PART_ORDER.indexOf(a.kpi) - PART_ORDER.indexOf(b.kpi))
    .map(({ position, type, kpi, value }) => ({ position, type, kpi, scenario: value }));
}

/** The base case a listed run's spec names, as GET /v1/scenarios/runs serves it; null when it names none. */
export type BaseCase = ScenarioRunListed["base_case"];

/** One run of a scenario comparison: its KPI rows and the base case it was screened on. */
export interface ComparedRun {
  kpis: ScenarioKpiRow[];
  base_case: BaseCase;
}

/**
 * One KPI of a scenario comparison (#1488): `values` holds the first run's, then each other run's; `differences` each other run's less the first's, in the
 * same order. A side a run lacks is null, and so is its difference: never zero.
 */
export interface CompareRunsRow {
  kpi: (typeof KPIS)[number];
  base: number | null;
  values: (number | null)[];
  differences: (number | null)[];
}

/** One part's own KPI of a scenario comparison (#1493), the parts paired by position, kind and KPI. A part a run lacks is null on that side, never zero. */
export interface CompareRunsPartRow {
  position: number;
  type: Kind;
  kpi: Kpi;
  values: (number | null)[];
  differences: (number | null)[];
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

/** Each other run's value less the first's; null where either is. */
const differencesOf = ([x, ...rest]: (number | null)[]) =>
  rest.map((y) => (x === undefined || x === null || y === null ? null : y - x));

/** True when every other run names the first's base case. */
const oneBaseCase = (first: ComparedRun, others: ComparedRun[]) =>
  others.length > 0 && others.every((o) => sameBaseCase(first.base_case, o.base_case));

/**
 * The first run and one or two others at one station side by side (a scenario comparison, #1488): per KPI of `KPIS` any run serves, the year without the
 * project (the first run's `<kpi>_base`), each run's value and each other run's difference from the first. Null unless every run names the first's base
 * case: their years without the project are not one, so nothing is set side by side. A station no run names has no rows.
 */
export function compareRuns(first: ComparedRun, others: ComparedRun[], station: string): CompareRunsRow[] | null {
  if (!oneBaseCase(first, others)) return null;
  const [a, ...rest] = [first, ...others].map((r) => new Map(compareRows(r.kpis, station).map((c) => [c.kpi, c])));
  return KPIS.flatMap((kpi) => {
    const values = [a!, ...rest].map((m) => m.get(kpi)?.scenario ?? null);
    if (values.every((v) => v === null)) return [];
    return [{ kpi, base: a!.get(kpi)?.base ?? null, values, differences: differencesOf(values) }];
  });
}

/** The part rows of the first run and one or two others at one station side by side, by position, kind and the KPI order; null as `compareRuns` is. */
export function compareRunParts(
  first: ComparedRun,
  others: ComparedRun[],
  station: string,
): CompareRunsPartRow[] | null {
  if (!oneBaseCase(first, others)) return null;
  const key = (p: Omit<PartRow, "scenario">) => `${p.position}\u0000${p.type}\u0000${p.kpi}`;
  const maps = [first, ...others].map((r) => new Map(partRows(r.kpis, station).map((p) => [key(p), p])));
  return [...new Map(maps.flatMap((m) => [...m])).values()]
    .sort(
      (p, q) =>
        p.position - q.position ||
        p.type.localeCompare(q.type) ||
        PART_ORDER.indexOf(p.kpi) - PART_ORDER.indexOf(q.kpi),
    )
    .map(({ position, type, kpi }) => {
      const values = maps.map((m) => m.get(key({ position, type, kpi }))?.scenario ?? null);
      return { position, type, kpi, values, differences: differencesOf(values) };
    });
}
