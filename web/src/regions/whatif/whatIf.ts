import { ApiError } from "@/data/api";
import BOUNDS from "@/data/scenarioBounds.json";
import type { HeadroomKind, ScenarioBaseCase, ScenarioKpiRow, ScenarioRunAccepted, ScenarioSpec } from "@/data/types";

// The What-if tab's rules, apart from its drawing: the form's bounds, the spec it submits, the copy row of each refusal, and the rows of the compare view.
// The bounds are the API's own (src/data/scenarioBounds.json, made by `gen:api` from dt/api/openapi.yaml); the API's 422 stays the authority.

export type Modification = NonNullable<ScenarioSpec["modifications"]>[number];
export type Kind = Modification["type"];
export const KINDS: Kind[] = ["add_load", "add_storage", "add_pv"];
/** The form's number fields of each kind, in the order they are drawn. */
export const FIELDS = {
  add_load: ["size_kw"],
  add_storage: ["power_kw", "duration_h", "round_trip_efficiency"],
  add_pv: ["size_kw"],
} as const satisfies Record<Kind, readonly string[]>;
export type Field = (typeof FIELDS)[Kind][number];

interface Bound {
  minimum?: number;
  exclusiveMinimum?: number;
  maximum?: number;
  default?: number;
}
export const boundOf = (kind: Kind, field: Field): Bound =>
  ((BOUNDS as Record<Kind, Record<string, Bound>>)[kind] ?? {})[field] ?? {};

/** Null when the text is a number within the bound; otherwise the copy row that says the range, and its {min} and {max}. */
export function outOfRange(text: string, b: Bound): { row: string; min: number; max: number } | null {
  const v = text.trim() === "" ? Number.NaN : Number(text);
  const ok =
    Number.isFinite(v) &&
    (b.minimum === undefined || v >= b.minimum) &&
    (b.exclusiveMinimum === undefined || v > b.exclusiveMinimum) &&
    (b.maximum === undefined || v <= b.maximum);
  if (ok) return null;
  const exclusive = b.exclusiveMinimum !== undefined;
  return {
    row: exclusive ? "What-if, range, above" : "What-if, range",
    min: (exclusive ? b.exclusiveMinimum : b.minimum) ?? 0,
    max: b.maximum ?? Number.POSITIVE_INFINITY,
  };
}

export type Values = Record<Field, string>;
export type Profile = "flat" | "demand";

/** The spec of one modification at one station on the served base case. The member names no alias: the base case is the API's. */
export function specOf(
  base: ScenarioBaseCase,
  station_id: string,
  kind: Kind,
  v: Values,
  profile: Profile,
): ScenarioSpec {
  const m: Modification =
    kind === "add_load"
      ? { type: kind, station_id, size_kw: Number(v.size_kw), profile }
      : kind === "add_pv"
        ? { type: kind, station_id, size_kw: Number(v.size_kw) }
        : {
            type: kind,
            station_id,
            power_kw: Number(v.power_kw),
            duration_h: Number(v.duration_h),
            round_trip_efficiency: Number(v.round_trip_efficiency),
          };
  return { base_case: base, modifications: [m] };
}

/** The project's size in kW, the figure set against the headroom: a store's power. */
export const sizeKw = (kind: Kind, v: Values) => Number(kind === "add_storage" ? v.power_kw : v.size_kw);

/** The headroom the project is read against: load for added load, reverse flow for added PV, both for storage, which moves the flow either way. */
export const HEADROOM_KINDS: Record<Kind, HeadroomKind[]> = {
  add_load: ["load"],
  add_storage: ["load", "reverse"],
  add_pv: ["reverse"],
};

/** The write route answers an organisation's earlier run of the same spec with that run's own status: anything but a new run's `queued` is "already run". */
export const alreadyRun = (a: ScenarioRunAccepted) => a.status !== "queued";

/** The copy row for a refusal of the scenario routes; the API's own text is never shown. */
export function refusalRow(e: unknown): string {
  const status = e instanceof ApiError ? e.status : 0;
  if (status === 403) return "What-if, refused, organisation";
  if (status === 422) return "What-if, refused, invalid";
  if (status === 429) return "What-if, refused, quota";
  if (status === 409) return "What-if, refused, not ready";
  if (status === 503) return "What-if, refused, unavailable";
  return "What-if, refused, other";
}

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
