import type { TFunction } from "i18next";
import { ApiError } from "@/data/api";
import BOUNDS from "@/data/scenarioBounds.json";
import { orderProblems, type OrderProblem, type OrderRule } from "@/data/scenarioOrder";
import type { ProfileProblem } from "./customProfile";
import type {
  HeadroomKind,
  Lang,
  RegisterSource,
  ScenarioBaseCase,
  ScenarioKpiRow,
  ScenarioRunAccepted,
  ScenarioRunListed,
  ScenarioScreenKpi,
  ScenarioSpec,
  Unit,
} from "@/data/types";
import { builtDate } from "@/lib/caveat";
import { windowDuration } from "@/lib/derivedViews";
import { hourParts, longDate, nf } from "@/lib/time";
import { MW } from "@/lib/units";
import { yearStart } from "@/state/store";
import {
  LOAD_CURTAILED,
  STORAGE_BACKED,
  SWEEP_KPIS,
  compareRows,
  connectionKpiRow,
  connectionKpis,
  partRows,
  sameBaseCase,
  type CompareRow,
  type LoadConnection,
  type PartRow,
} from "./compare";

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
/** A flexible load's non-firm share (#1793): a number field the form draws in percent, under the connection, only for a flexible load. */
export const SHARE = "non_firm_share";
export type Field = (typeof FIELDS)[Kind][number] | typeof SHARE;
/** The number fields a part draws: its kind's, and a flexible load's non-firm share. */
export const fieldsOf = (p: Pick<Part, "kind" | "connection">): readonly Field[] =>
  p.kind === "add_load" && p.connection === "flexible" ? [...FIELDS.add_load, SHARE] : FIELDS[p.kind];

interface Bound {
  minimum?: number;
  exclusiveMinimum?: number;
  maximum?: number;
  default?: number;
}
const boundAsIs = (kind: Kind, field: Field): Bound =>
  ((BOUNDS as Record<Kind, Record<string, Bound>>)[kind] ?? {})[field] ?? {};
/** The fields the form takes in percent and the spec carries as a fraction (#1868): the non-firm share and a store's round-trip efficiency. */
export const PERCENT: readonly Field[] = [SHARE, "round_trip_efficiency"];
/** A field's bound as the form takes it: the API's, in percent for a `PERCENT` field where the API's is a fraction. */
export const boundOf = (kind: Kind, field: Field): Bound =>
  PERCENT.includes(field)
    ? Object.fromEntries(Object.entries(boundAsIs(kind, field)).map(([k, v]) => [k, v * 100]))
    : boundAsIs(kind, field);
/** A fraction the spec carries as the percent text the form shows; `toPrecision(12)` drops the float's tail (0.57 × 100), so the text divides back to it. */
const percentText = (fraction: number) => String(Number((fraction * 100).toPrecision(12)));

/**
 * Null when the text is a number within the bound; otherwise the copy row that says what is wrong, and the bound's {min} and {max}. `badInput` is the field's
 * `validity.badInput`: text the browser cannot read as a number, which it reports as an empty value (#1710).
 */
export function outOfRange(text: string, b: Bound, badInput = false): { row: string; min: number; max: number } | null {
  if (badInput)
    return {
      row: "What-if, not a number",
      min: b.minimum ?? b.exclusiveMinimum ?? 0,
      max: b.maximum ?? Number.POSITIVE_INFINITY,
    };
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
export interface ProfileUpload {
  name: string;
  header: boolean;
  rows: number;
  problems: ProfileProblem[];
  peakHour: number | null;
}
export type Profile = "flat" | "demand" | "custom";
/** Added storage's dispatch modes, as the API names them; the first is its default. */
export type Dispatch = Extract<Modification, { type: "add_storage" }>["dispatch"];
export const DISPATCHES: [Dispatch, ...Dispatch[]] = ["reverse_flow", "peak_shave", "capture", "schedule", "arbitrage"];
/**
 * The dispatch modes the form offers the storage part at `index`: `capture` (#1846) only where an added PV comes before it, as the spec refuses a capture
 * store with no add_pv before it.
 */
export const dispatchesOf = (parts: Pick<Part, "kind">[], index: number): Dispatch[] =>
  parts.slice(0, index).some((p) => p.kind === "add_pv") ? DISPATCHES : DISPATCHES.filter((d) => d !== "capture");
/**
 * The dispatch modes the select lists: those offered, and the part's own even when it is no longer offered, so the select shows what the request sends and
 * a member's choice is never changed silently (#1857); the order's blocker then names it.
 */
export const dispatchOptions = (offered: Dispatch[], current: Dispatch): Dispatch[] =>
  offered.includes(current) ? offered : DISPATCHES.filter((d) => d === current || offered.includes(d));
/** Added load's connections, as the API names them; the first, firm, is its default. */
export type Connection = Extract<Modification, { type: "add_load" }>["connection"];
export const CONNECTIONS: [Connection, ...Connection[]] = ["firm", "flexible"];
/**
 * One part of the project as the form holds it: its kind, its fields as typed, the fields whose text the browser cannot read as a number, for added load its
 * shape over the year (and, for a custom profile, the developer's own hourly values, `shape_kw`, carried unchanged) and its connection, for storage its
 * dispatch.
 */
export interface Part {
  kind: Kind;
  values: Values;
  unreadable: Partial<Record<Field, true>>;
  profile: Profile;
  /** The custom profile's hourly values (#1910): from the member's file, or as a re-opened run carries them. */
  shape_kw?: number[];
  /** A store's storage operating schedule (#1968), charge positive: from the member's file, or as a re-opened run carries it. */
  schedule_kw?: number[];
  /** An arbitrage store's price curve (#2048), in yen per kWh: from the member's file, or as a re-opened run carries it. */
  price_yen_per_kwh?: number[];
  /**
   * The member's file for the custom profile, the schedule or the price curve as read (#1930): its name, whether its first line was a header, its rows, and its problems or
   * peak hour.
   */
  upload?: ProfileUpload;
  dispatch: Dispatch;
  connection: Connection;
}

/**
 * The most parts the form takes (#1493): PV, storage and load, one of each, the hybrid projects the tab is for. A reversible bound of the form only, kept short
 * so the result stays readable on a phone; the API's MODIFICATIONS_MAX stays the authority and its 422 is shown as any refusal.
 */
export const PARTS_MAX = 3;

const efficiency = boundOf("add_storage", "round_trip_efficiency").default;
/** A new part: added load, flat, every field empty but the store's efficiency, at the API's default in percent. */
export const NEW_PART: Part = {
  kind: "add_load",
  values: {
    size_kw: "",
    power_kw: "",
    duration_h: "",
    round_trip_efficiency: efficiency === undefined ? "" : String(efficiency),
    [SHARE]: String(boundOf("add_load", SHARE).default ?? 100),
  },
  unreadable: {},
  profile: "flat",
  dispatch: DISPATCHES[0],
  connection: CONNECTIONS[0],
};

/**
 * A field's input as the part's change: its value and whether the browser can read its text (#1710). The input's `onChange`, `onInput` and `onBlur` all call
 * it, because React skips `onChange` while the value it tracks stays empty; within one event each call gives the same change.
 */
export function typed(part: Part, f: Field, el: { value: string; validity: { badInput: boolean } }): Partial<Part> {
  const unreadable = { ...part.unreadable };
  if (el.validity.badInput) unreadable[f] = true;
  else delete unreadable[f];
  return { values: { ...part.values, [f]: el.value }, unreadable };
}

/** The part's unreadable flags of the fields a new kind still draws: a field the form stops drawing loses its text. */
export const flagsKept = (part: Part, kind: Kind): Part["unreadable"] =>
  Object.fromEntries(Object.entries(part.unreadable).filter(([f]) => (FIELDS[kind] as readonly string[]).includes(f)));

/** A size as the field's text: empty where the modification carries none, as a template's does at a side with no headroom value (#2005). */
const sizeText = (kw: number | undefined) => (kw === undefined ? "" : String(kw));

/**
 * A listed run's modification back as the form's part, so a re-opened run shows the parts it ran; a template's too (#2005), which may carry no size and no
 * efficiency: the size is left empty and the efficiency keeps the new part's.
 */
export function partOf(m: Modification): Part {
  if (m.type === "add_storage")
    return {
      ...NEW_PART,
      kind: m.type,
      values: {
        ...NEW_PART.values,
        power_kw: sizeText(m.power_kw),
        duration_h: String(m.duration_h),
        ...((m.round_trip_efficiency as number | undefined) === undefined
          ? {}
          : { round_trip_efficiency: percentText(m.round_trip_efficiency) }),
      },
      // A run listed by the API carries no dispatch when it is the default.
      dispatch: (m.dispatch as Dispatch | undefined) ?? NEW_PART.dispatch,
      ...(m.schedule_kw ? { schedule_kw: m.schedule_kw } : {}),
      ...(m.price_yen_per_kwh ? { price_yen_per_kwh: m.price_yen_per_kwh } : {}),
    };
  return {
    ...NEW_PART,
    kind: m.type,
    values: {
      ...NEW_PART.values,
      size_kw: sizeText(m.size_kw),
      // A run listed by the API carries no share when it is the default, 1.
      ...(m.type === "add_load" && m.non_firm_share !== undefined ? { [SHARE]: percentText(m.non_firm_share) } : {}),
    },
    profile: m.type === "add_load" ? m.profile : "flat",
    ...(m.type === "add_load" && m.shape_kw ? { shape_kw: m.shape_kw } : {}),
    // A run listed by the API carries no connection when it is the default.
    connection: (m.type === "add_load" ? (m.connection as Connection | undefined) : undefined) ?? NEW_PART.connection,
  };
}

/**
 * A part as the modification the spec carries, at the station. A store's default dispatch and a load's default connection are left out, as the API's
 * canonical form and its list of runs leave them out, so the body is the one it was before the field existed; the generated type marks each field required
 * only because it has a default.
 */
function modificationOf(
  station_id: string,
  { kind, values: v, profile, shape_kw, schedule_kw, price_yen_per_kwh, dispatch, connection }: Part,
): Modification {
  if (kind === "add_load") {
    // The shape goes only with the custom profile, which the API refuses without it and the other profiles refuse with it.
    const load = {
      type: kind,
      station_id,
      size_kw: Number(v.size_kw),
      profile,
      ...(profile === "custom" ? { shape_kw } : {}),
    };
    if (connection === NEW_PART.connection) return load as Modification;
    // The share is sent as a fraction, only under 100 percent: a flexible load of the default share keeps the body it had before the share existed.
    const share = Number(v[SHARE]);
    return (share < 100 ? { ...load, connection, [SHARE]: share / 100 } : { ...load, connection }) as Modification;
  }
  if (kind === "add_pv") return { type: kind, station_id, size_kw: Number(v.size_kw) };
  const store = {
    type: kind,
    station_id,
    power_kw: Number(v.power_kw),
    duration_h: Number(v.duration_h),
    round_trip_efficiency: Number(v.round_trip_efficiency) / 100,
  };
  // The schedule goes only with its dispatch, which the API refuses without it and every other dispatch refuses with it (#1968).
  if (dispatch === "schedule") return { ...store, dispatch, schedule_kw } as Modification;
  // The price curve likewise goes only with the arbitrage dispatch (#2048).
  // A store left without one takes the run's one curve (#2118).
  if (dispatch === "arbitrage")
    return { ...store, dispatch, ...(price_yen_per_kwh ? { price_yen_per_kwh } : {}) } as Modification;
  return (dispatch === NEW_PART.dispatch ? store : { ...store, dispatch }) as Modification;
}

/**
 * The spec of the parts at each station on the served base case: at every station the same parts in the order shown, the engine applying each to the year the
 * parts before it leave and running each station on its own base case (decision 0081 point 1; multi-site screening, #1940). The member names no alias: the
 * base case is the API's. In an area screening (`area`) with arbitrage (#2118), the first arbitrage store's file (`sharedPriceOf`) is the run's one price
 * curve, the spec's `price_yen_per_kwh`, and no store carries its own: one curve for every substation, not a year of prices per station. With no file
 * (#2102) the spec carries no curve, and each store trades its substation's JEPX area price.
 */
export function specOf(base: ScenarioBaseCase, stations: readonly string[], parts: Part[], area = false): ScenarioSpec {
  const shared = sharedPriceOf(parts, area);
  const sent =
    shared < 0
      ? parts
      : parts.map((p) => (hourlyFileOf(p) === PRICE_FILE ? { ...p, price_yen_per_kwh: undefined } : p));
  const modifications = stations.flatMap((s) => sent.map((p) => modificationOf(s, p)));
  const curve = shared < 0 ? undefined : parts[shared]!.price_yen_per_kwh;
  return curve ? { base_case: base, modifications, price_yen_per_kwh: curve } : { base_case: base, modifications };
}

/**
 * The multi-site screening's bounds (#1940), the API's own (x-screening, in scenarioBounds.json): the stations one project is screened at, the hourly serving
 * bound, so every row still opens its hours; and the custom load profiles one spec carries. The API's 422 stays the authority.
 */
export const STATIONS_MAX = BOUNDS.screening.stations_max;
export const CUSTOM_PROFILES_MAX = BOUNDS.screening.custom_profiles_max;

/** The custom profile's file input, as a blocker names it: the spec's own field. */
export const PROFILE_FILE = "shape_kw" as const;
/** A storage operating schedule's file input (#1968), named alike. */
export const SCHEDULE_FILE = "schedule_kw" as const;
/** An arbitrage store's price curve file input (#2048), named alike. */
export const PRICE_FILE = "price_yen_per_kwh" as const;
export type HourlyFile = typeof PROFILE_FILE | typeof SCHEDULE_FILE | typeof PRICE_FILE;

/**
 * The hourly series a part sends from a file: a custom-profile load's `shape_kw`, a schedule store's `schedule_kw`, an arbitrage store's `price_yen_per_kwh`;
 * null for any other part.
 */
export const hourlyFileOf = (p: Pick<Part, "kind" | "profile" | "dispatch">): HourlyFile | null =>
  p.kind === "add_load" && p.profile === "custom"
    ? PROFILE_FILE
    : p.kind === "add_storage" && p.dispatch === "schedule"
      ? SCHEDULE_FILE
      : p.kind === "add_storage" && p.dispatch === "arbitrage"
        ? PRICE_FILE
        : null;

/** Which curve priced a station's first arbitrage store, as the stations route names it (#2102); null without an arbitrage store. */
export type PriceCurve = "uploaded" | "jepx" | "no_market_price_area" | null;

/**
 * The curve a station's result was priced on (#2102), as the assumptions and the stations table say it: "JEPX {area} FY{year}" for its area's JEPX price,
 * `area` the bundle's name of the station's utility; "Uploaded" for the member's own; "No market price area" where JEPX prices none. Null without an
 * arbitrage store. Each key is its own literal t() call (scripts/copyReads.ts).
 */
export const priceUsedOf = (
  s: { price_curve: PriceCurve; fiscal_year: number | null },
  area: string | undefined,
  t: TFunction,
): string | null =>
  s.price_curve === "jepx"
    ? t("What-if, price, used, market", { area: area ?? "", year: String(s.fiscal_year ?? "") })
    : s.price_curve === "uploaded"
      ? t("What-if, price, used, uploaded")
      : s.price_curve === "no_market_price_area"
        ? t("What-if, price, used, none")
        : null;

/**
 * The part whose price file is an area screening's one price curve (#2118): its first arbitrage store, whose file every arbitrage store of the run takes;
 * -1 outside an area screening or with no arbitrage store.
 */
export const sharedPriceOf = (parts: Pick<Part, "kind" | "profile" | "dispatch">[], area: boolean) =>
  area ? parts.findIndex((p) => hourlyFileOf(p) === PRICE_FILE) : -1;

/**
 * The hourly series the spec carries, which the API's CUSTOM_PROFILES_MAX bounds together: one per part with a file at each station; an arbitrage store
 * with no price file sends none (#2102).
 */
const profilesOf = (parts: Part[], stations: number) =>
  parts.filter((p) => hourlyFileOf(p) !== null && (hourlyFileOf(p) !== PRICE_FILE || p.price_yen_per_kwh)).length *
  stations;

/** The stations a run's modifications name, each once, in the order entered: the inspector's first, then those it was also screened at. */
export const stationsOf = (mods: readonly Modification[] | null | undefined) => [
  ...new Set((mods ?? []).map((m) => m.station_id)),
];

/**
 * What blocks the run: its part's place in the order (from 0) and either a field, the custom profile's or the schedule's file, or a rule of the order of parts
 * the API refuses (`orderProblems`).
 */
export type Blocker =
  | { position: number; field: Field }
  | { position: number; file: HourlyFile }
  | { position: number; profiles: number }
  | { position: number; area: HourlyFile }
  | OrderProblem;

/**
 * An area screening's stations (#2022): every counted unit of the focus's area (`rankingEligible`), the focus first, then the rest in the bundle's order; the
 * focus alone when the bundle does not hold it.
 */
export const areaStations = (units: readonly Pick<Unit, "key" | "area" | "rankingEligible">[], focus: string) => {
  const area = units.find((u) => u.key === focus)?.area;
  const rest = units.filter((u) => u.area === area && u.rankingEligible && u.key !== focus).map((u) => u.key);
  return [focus, ...rest];
};

/** The area a run's stations screened in full (#2022): the one area they share when every counted unit of it is among them; null for any other run. */
export const areaScreened = (
  units: readonly Pick<Unit, "key" | "area" | "rankingEligible">[],
  keys: readonly string[],
) => {
  const areas = new Set(keys.map((k) => units.find((u) => u.key === k)?.area));
  const [area] = areas;
  if (keys.length < 2 || areas.size !== 1 || area === undefined) return null;
  const ran = new Set(keys);
  return areaStations(units, keys[0]!).every((k) => ran.has(k)) ? area : null;
};

/** The screened rows shown (#2022): the first STATIONS_MAX in the API's order until "Show all", then every row. */
export const rowsShown = <T>(rows: readonly T[], whole: boolean): readonly T[] =>
  whole ? rows : rows.slice(0, STATIONS_MAX);

/** The orders a screening's table offers (the contract's ScenarioScreenOrder): a constraint KPI, the first part's firm size or its trading revenue. */
export type ScreenOrder = ScenarioScreenKpi | "firm_size_kw" | "arbitrage_revenue_yen";
const KPI_ORDERS: ScenarioScreenKpi[] = [
  "overload_hours",
  "overload_energy_kwh",
  "reverse_flow_hours",
  "curtailed_energy_kwh",
];
/** A run's first modification, as far as the screening's orders read it. */
export type FirstPart = { type: Modification["type"]; dispatch?: string | null } | undefined;

/**
 * The orders a screening offers, the first the one it opens on (#2022, #2073): the first store's trading revenue where the first part is an arbitrage
 * store, its firm size where it is an added load or PV, then the constraint KPIs. Nothing is sorted here: each is the API's order.
 */
export const screenOrders = (first: FirstPart): ScreenOrder[] =>
  first?.type === "add_storage" && first.dispatch === "arbitrage"
    ? ["arbitrage_revenue_yen", ...KPI_ORDERS]
    : first?.type === "add_load" || first?.type === "add_pv"
      ? ["firm_size_kw", ...KPI_ORDERS]
      : KPI_ORDERS;

/** What a screening's map layer colours by: the first part's firm size (#2034) or the first store's trading revenue (#2073). */
export type LayerMeasure = "firm" | "revenue";

/**
 * The headroom map's layer of a screening (#2034, #2073), indexed like `units`: a counted row's `value` is its colour; an uncounted row, a counted one with
 * no value, or by revenue one below zero, is `noValue` (hatched, never coloured); a unit outside the run is NaN and not `noValue` (neutral, as the area
 * filter draws it). `cap` is the largest coloured value, 0 when every one is 0 or there is none. Nothing is ordered.
 */
export const screeningFill = (
  units: readonly Pick<Unit, "key">[],
  rows: readonly { station_id: string; counted: boolean; value: number | null }[],
  measure: LayerMeasure,
) => {
  const byKey = new Map(rows.map((r) => [r.station_id, r]));
  const values = new Float32Array(units.length).fill(Number.NaN);
  const noValue = units.map(() => false);
  let cap = 0;
  units.forEach((u, i) => {
    const r = byKey.get(u.key);
    if (!r) return;
    if (!r.counted || r.value === null || (measure === "revenue" && r.value < 0)) noValue[i] = true;
    else {
      values[i] = r.value;
      cap = Math.max(cap, r.value);
    }
  });
  return { values, noValue, cap };
};

/**
 * True when the part sends a custom profile (#1930) or a storage operating schedule (#1968) it has no hours for: no file and none carried, or a file with
 * problems.
 */
export const profileBlocked = (p: Part) => {
  const file = hourlyFileOf(p);
  // A price file is optional (#2102): with none, the store trades its substation's JEPX area price; a file with problems still blocks.
  return file !== null && ((file !== PRICE_FILE && !p[file]) || (p.upload?.problems.length ?? 0) > 0);
};

/** The order of the parts as the spec carries it: each kind, and a store's dispatch. */
const orderOf = (parts: Part[]) =>
  parts.map((p) => ({ type: p.kind, dispatch: p.kind === "add_storage" ? p.dispatch : undefined }));

/**
 * Every field of every part that `outOfRange` refuses, an empty or unreadable one included, in the order the form draws them (#1632, #1710), and a custom
 * profile with no hours to send (`profileBlocked`, #1930); then every problem of the parts' order (`orderProblems`), so the form spares a member the API's
 * refusal (#1857); and, screened at `stations` stations (#1940), more custom profiles than one spec carries, at the first custom-profile part. In an area
 * screening (`area`, #2022) every custom profile and schedule is refused instead, as each would carry a year of hours per station; its arbitrage stores
 * share one price curve (#2118), the first one's file. A price file is optional (#2102): with none the store trades its area's JEPX price, so only a file
 * with problems blocks.
 */
export const blockers = (parts: Part[], stations = 1, area = false): Blocker[] => {
  const profiles = profilesOf(parts, stations);
  const first = parts.findIndex((p) => hourlyFileOf(p) !== null);
  const shared = sharedPriceOf(parts, area);
  return [
    ...parts.flatMap((p, position): Blocker[] => [
      ...fieldsOf(p)
        .filter((f) => outOfRange(p.values[f], boundOf(p.kind, f), p.unreadable[f]) !== null)
        .map((field) => ({ position, field })),
      ...(profileBlocked(p) && (!area || position === shared) ? [{ position, file: hourlyFileOf(p)! }] : []),
      ...(area && hourlyFileOf(p) !== null && hourlyFileOf(p) !== PRICE_FILE
        ? [{ position, area: hourlyFileOf(p)! }]
        : []),
    ]),
    ...(profiles > CUSTOM_PROFILES_MAX && !area ? [{ position: first, profiles }] : []),
    ...orderProblems(orderOf(parts)),
  ];
};

/** Each rule of the order of parts as its copy row names it, with the remedy. */
export const ORDER_ROW: Record<OrderRule, string> = {
  pv_after_store: "What-if, order, pv after store",
  capture_without_pv: "What-if, order, capture without pv",
  second_capture: "What-if, order, second capture",
};

/** The select a submit attempt focuses for a problem of the order: the added PV's kind, or the store's dispatch. */
export const orderControl = (rule: OrderRule): "kind" | "dispatch" => (rule === "pv_after_store" ? "kind" : "dispatch");

/** True when nothing blocks the run: the one rule that also names what blocks it (`blockers`). */
export const partsValid = (parts: Part[]) => blockers(parts).length === 0;

/** The project's size in kW, the figure set against the headroom: a store's power. */
export const sizeKw = (kind: Kind, v: Values) => Number(kind === "add_storage" ? v.power_kw : v.size_kw);

/** A modification as the list of the member's runs names it (#1478): its kind, its station and its size in kW as entered (a store's power). */
export const projectOf = (m: Modification) => ({
  kind: m.type,
  station: m.station_id,
  size: m.type === "add_storage" ? m.power_kw : m.size_kw,
});

/** The headroom the project is read against: load for added load, reverse flow for added PV, both for storage, which moves the flow either way. */
export const HEADROOM_KINDS: Record<Kind, HeadroomKind[]> = {
  add_load: ["load"],
  add_storage: ["load", "reverse"],
  add_pv: ["reverse"],
};

/** A side whose project total is above the substation's operating capacity (#1886): the total in kW and the capacity in MW. */
export interface BeyondCapacity {
  side: HeadroomKind;
  totalKw: number;
  capacityMw: number;
}

/** The copy row of each side's capacity notice, keyed by the side of the margin as the month-hour rows are. */
export const CAPACITY_ROW: Record<HeadroomKind, string> = {
  load: "What-if, capacity, forward",
  reverse: "What-if, capacity, reverse",
};

/** A part's size in kW as `sizeKw` reads it, a modification's as `projectOf` does; NaN for a size the form holds empty or unreadable. */
function kwOf(item: Part | Modification): { kind: Kind; kw: number } {
  if (!("values" in item)) return { kind: item.type, kw: projectOf(item).size };
  const field = item.kind === "add_storage" ? "power_kw" : "size_kw";
  const empty = item.unreadable[field] === true || item.values[field].trim() === "";
  return { kind: item.kind, kw: empty ? Number.NaN : sizeKw(item.kind, item.values) };
}

/**
 * The sides, load then reverse, whose summed size is above the substation's operating capacity itself, not its margin (#1886): each part counts on the sides
 * its kind bears on (`HEADROOM_KINDS`), a store's power on both. A pre-application screen against the rating, a notice that never blocks Run. None when the
 * capacity is unknown or a size is empty or unreadable.
 */
export function beyondCapacity(
  items: readonly (Part | Modification)[],
  capacityMw: number | null | undefined,
): BeyondCapacity[] {
  if (capacityMw === null || capacityMw === undefined) return [];
  const sized = items.map(kwOf);
  if (sized.some((s) => !Number.isFinite(s.kw))) return [];
  return (["load", "reverse"] as const).flatMap((side) => {
    const totalKw = sized.reduce((sum, s) => (HEADROOM_KINDS[s.kind].includes(side) ? sum + s.kw : sum), 0);
    return totalKw > capacityMw * 1000 ? [{ side, totalKw, capacityMw }] : [];
  });
}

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

/** A listed run's modifications at the station, in the order entered: the parts a re-opened run or a comparison reads there. */
export const projectsAt = (r: { modifications?: Modification[] | null }, station: string | null) =>
  (r.modifications ?? []).filter((m) => m.station_id === station);

/**
 * The run shown's parts at the station: as submitted or re-opened, else as the run's own status answer names them (a reload on ?run=, #1726); of a
 * multi-site screening (#1940), those at the station shown.
 */
export const shownParts = (
  submitted: Modification[] | null,
  run: { modifications?: Modification[] | null } | undefined,
  station: string | null,
) => projectsAt(submitted ? { modifications: submitted } : (run ?? {}), station);

/** True when "My scenarios" draws a run's comparison tick: a succeeded run with a project at the station. */
export const tickable = (r: ScenarioRunListed, station: string | null) =>
  r.status === "succeeded" && projectsAt(r, station).length > 0;

/** The most runs a scenario comparison sets side by side (#2062): the first ticked and up to two others. */
export const COMPARE_MAX = 3;

/** The picks after a run's tick: a ticked run is unticked, else it is added last and a tick past `COMPARE_MAX` drops the oldest. */
export const nextPicks = (picks: string[], runId: string): string[] =>
  picks.includes(runId) ? picks.filter((x) => x !== runId) : [...picks, runId].slice(-COMPARE_MAX);

/**
 * The run whose tick takes focus when a comparison ends and its view, the focused button with it, is gone (WCAG 2.4.3): the last pick if the list still
 * draws its tick, else the one before it, and so on; else null, the "My scenarios" heading.
 */
export function focusAfterCompare(picks: string[], listed: ScenarioRunListed[], station: string | null): string | null {
  const drawn = (id: string) => listed.some((r) => r.run_id === id && tickable(r, station));
  return [...picks].reverse().find(drawn) ?? null;
}

/**
 * The part whose kind takes focus when a part is added or removed and the focused button may be gone with it (WCAG 2.4.3, #1698): after an add, the new part,
 * at `before`, the count of parts before the change; after a remove at `position`, the part now there, else the one before it.
 */
export function focusAfterParts(change: "add" | "remove", position: number, before: number): number {
  return change === "add" ? before : Math.min(position, before - 2);
}

/**
 * One point of the sensitivity curve: the share of the size entered in percent, that size in kW, and the KPIs there (null where the run serves none): the
 * load's curtailed energy only for a run with a flexible load.
 */
export interface CurvePoint {
  percent: number;
  sizeKw: number;
  overloadHours: number | null;
  curtailedKwh: number | null;
  loadCurtailedKwh: number | null;
}

/**
 * The station's sensitivity curve from a run's KPI rows: 0 (the year without the project, the `_base` KPIs), the sweep's percents and 100 (the run's own),
 * ordered by size, times `sizeKw`, the size entered (a store's power, summed over the parts). Null when the run has no `sweep.` row there: an older run, or a
 * part of a type with no size to scale. A sweep step over the size bound is absent, so it is no point.
 */
export function curveOf(rows: ScenarioKpiRow[], station: string, sizeKw: number): CurvePoint[] | null {
  const at = new Map<number, Map<string, number>>();
  for (const r of rows) {
    const m = r.station_id === station ? /^sweep\.(\d+)\.(.+)$/.exec(r.kpi) : null;
    if (m) at.set(Number(m[1]), (at.get(Number(m[1])) ?? new Map()).set(m[2]!, r.value));
  }
  if (at.size === 0) return null;
  const own = new Map(compareRows(rows, station).map((c) => [c.kpi, c]));
  const entered = new Map<string, number>(SWEEP_KPIS.flatMap((k) => (own.has(k) ? [[k, own.get(k)!.scenario]] : [])));
  const loadCurtailed = rows.find((r) => r.station_id === station && r.kpi === LOAD_CURTAILED)?.value;
  if (loadCurtailed !== undefined) entered.set(LOAD_CURTAILED, loadCurtailed);
  at.set(100, entered);
  const point = (percent: number, kpis: Map<string, number>): CurvePoint => ({
    percent,
    sizeKw: (sizeKw * percent) / 100,
    overloadHours: kpis.get("overload_hours") ?? null,
    curtailedKwh: kpis.get("curtailed_energy_kwh") ?? null,
    loadCurtailedKwh: kpis.get(LOAD_CURTAILED) ?? null,
  });
  const base = own.get("overload_hours")?.base ?? null;
  return [
    {
      percent: 0,
      sizeKw: 0,
      overloadHours: base,
      curtailedKwh: own.has("curtailed_energy_kwh") ? 0 : null,
      loadCurtailedKwh: loadCurtailed === undefined ? null : 0,
    },
    ...[...at].sort(([a], [b]) => a - b).map(([p, kpis]) => point(p, kpis)),
  ];
}

/** The round-trip efficiencies of the efficiency sensitivity in percent (pddt_scenarios.engine.EFFICIENCY_PERCENT). */
export const EFFICIENCY_PERCENT = [80, 85, 90, 95, 100] as const;

/** One point of the efficiency sensitivity: the efficiency in percent, whether it is the one entered, and the KPIs there (null where the run serves none). */
export interface EfficiencyPoint {
  percent: number;
  entered: boolean;
  overloadHours: number | null;
  overloadKwh: number | null;
  reverseHours: number | null;
  curtailedKwh: number | null;
}

/**
 * The station's efficiency sensitivity from a run's KPI rows (`efficiency.<percent>.<kpi>`, pddt_scenarios.engine.one_at_a_time), one point per
 * `EFFICIENCY_PERCENT`. The engine skips the point every store was entered at, so that point is the run's own KPIs, marked as entered; stores entered at
 * different efficiencies, or between the points, have every point run and none marked. Null when the run has no
 * `efficiency.` row there (a run without storage, or one stored before the sensitivity) or `entered` is undefined; null too when the rows lack a point other
 * than the one entered, so a table never shows a gap.
 */
export function efficiencyOf(
  rows: ScenarioKpiRow[],
  station: string,
  entered: number | undefined,
): EfficiencyPoint[] | null {
  if (entered === undefined) return null;
  const at = new Map<number, Map<string, number>>();
  for (const r of rows) {
    const m = r.station_id === station ? /^efficiency\.(\d+)\.(.+)$/.exec(r.kpi) : null;
    if (m) at.set(Number(m[1]), (at.get(Number(m[1])) ?? new Map()).set(m[2]!, r.value));
  }
  if (at.size === 0) return null;
  const mark = Math.round(entered * 100);
  const own = new Map<string, number>(compareRows(rows, station).map((c) => [c.kpi, c.scenario]));
  const points: EfficiencyPoint[] = [];
  for (const percent of EFFICIENCY_PERCENT) {
    const isOwn = !at.has(percent) && percent === mark;
    const kpis = isOwn ? own : at.get(percent);
    if (!kpis) return null;
    points.push({
      percent,
      entered: isOwn,
      overloadHours: kpis.get("overload_hours") ?? null,
      overloadKwh: kpis.get("overload_energy_kwh") ?? null,
      reverseHours: kpis.get("reverse_flow_hours") ?? null,
      curtailedKwh: kpis.get("curtailed_energy_kwh") ?? null,
    });
  }
  return points;
}

/**
 * The tornado's inputs (#1821), each moved alone with the rest as entered, and the rows of its low and high point: the size curve's (`sweep.`,
 * pddt_scenarios.engine.sweep) and the one-at-a-time sensitivity's (pddt_scenarios.engine.ONE_AT_A_TIME). The profile has one other point, so its low is the
 * run's own value.
 */
export const TORNADO_INPUTS = [
  { input: "size", low: "sweep.50", high: "sweep.150" },
  { input: "efficiency", low: "efficiency.80", high: "efficiency.100" },
  { input: "duration", low: "duration.50", high: "duration.150" },
  { input: "profile", low: null, high: "profile.other" },
  { input: "non_firm", low: "non_firm.50", high: "non_firm.100" },
] as const;
export type TornadoInput = (typeof TORNADO_INPUTS)[number]["input"];

/** One bar of the tornado: the measure at the input's low and high point (null where the run has none), the run's own value, and the bar's width. */
export interface TornadoBar {
  input: TornadoInput;
  low: number | null;
  high: number | null;
  entered: number;
  swing: number;
}

export interface Tornado {
  measure: "overload_hours" | "curtailed_energy_kwh";
  bars: TornadoBar[];
}

/** Whether the engine skipped `point` as the one entered: every store at that efficiency, or every flexible load at that non-firm share. */
function enteredAt(point: string, mods: Modification[]): boolean {
  const m = /^(efficiency|non_firm)\.(\d+)$/.exec(point);
  if (!m) return false;
  const entered = mods.flatMap((p) =>
    m[1] === "efficiency"
      ? p.type === "add_storage"
        ? [p.round_trip_efficiency]
        : []
      : p.type === "add_load" && p.connection === "flexible"
        ? [p.non_firm_share ?? 1]
        : [],
  );
  return entered.length > 0 && entered.every((v) => Math.round(v * 100) === Number(m[2]));
}

/**
 * The tornado of a run at the station (#1821): one bar per input the run moved, from its low point to its high point, with the run's own value. The measure
 * is overload hours, or curtailed energy when every part is an added PV. A point the engine skipped as the one entered is the run's own value; one it left
 * out (its model refused it) is null. The bars are ordered by the width of their swing, widest first: an order of this station's inputs, never of stations.
 * Null below two bars: a run stored before the sensitivity, or a run of added PV alone.
 */
export function tornadoOf(rows: ScenarioKpiRow[], station: string, mods: Modification[]): Tornado | null {
  const measure = mods.length > 0 && mods.every((m) => m.type === "add_pv") ? "curtailed_energy_kwh" : "overload_hours";
  const entered = compareRows(rows, station).find((c) => c.kpi === measure)?.scenario;
  if (entered === undefined) return null;
  const value = new Map(rows.filter((r) => r.station_id === station).map((r) => [r.kpi, r.value]));
  const at = (point: string | null) =>
    point === null ? entered : (value.get(`${point}.${measure}`) ?? (enteredAt(point, mods) ? entered : null));
  const bars = TORNADO_INPUTS.flatMap(({ input, low, high }): TornadoBar[] => {
    if (![low, high].some((p) => p !== null && value.has(`${p}.${measure}`))) return [];
    const [l, h] = [at(low), at(high)];
    const span = [l, h, entered].filter((v): v is number => v !== null);
    return [{ input, low: l, high: h, entered, swing: Math.max(...span) - Math.min(...span) }];
  }).sort((a, b) => b.swing - a.swing);
  return bars.length < 2 ? null : { measure, bars };
}

const KW_PER_MW = 1000;

/** The storage sizing hint at a station in MW, MWh and hours, and whether it is beyond what a run takes as added storage; or the year's shortfall in MWh. */
export type StorageHint =
  | { powerMw: number; energyMwh: number; durationH: number; efficiency: number; beyondBounds: boolean }
  | { shortMwh: number };

/**
 * The station's storage sizing hint from a run's KPI rows, `storage_hint.<kpi>` as pddt_scenarios.sizing names them: the sizes, with the duration their
 * ratio (0 for no power) and `beyondBounds` against the API's own bounds on added storage's power and duration; or the shortfall when no store meets the rule.
 * Null when the run carries no hint there: a run from before the hint.
 */
export function storageHintOf(rows: ScenarioKpiRow[], station: string): StorageHint | null {
  const hint = new Map<string, number>();
  for (const r of rows) {
    const m = r.station_id === station ? /^storage_hint\.(.+)$/.exec(r.kpi) : null;
    if (m) hint.set(m[1]!, r.value);
  }
  const short = hint.get("recharge_short_kwh");
  if (short !== undefined) return { shortMwh: short / KW_PER_MW };
  const [power, energy, efficiency] = ["power_kw", "energy_kwh", "round_trip_efficiency"].map((k) => hint.get(k));
  if (power === undefined || energy === undefined || efficiency === undefined) return null;
  const durationH = power > 0 ? energy / power : 0;
  const over = (v: number, f: Field) => v > (boundOf("add_storage", f).maximum ?? Number.POSITIVE_INFINITY);
  return {
    powerMw: power / KW_PER_MW,
    energyMwh: energy / KW_PER_MW,
    durationH,
    efficiency,
    beyondBounds: over(power, "power_kw") || over(durationH, "duration_h"),
  };
}

/** A base case as the served route, a listed run or nothing yet names it. */
type BaseCase = ScenarioBaseCase | ScenarioRunListed["base_case"] | undefined;

/** A run's year at one station in MW: net flow without the project (the series route) and with it, and the operating margin's flow (null with no capacity). */
export interface HourlyYear {
  without: Float32Array;
  with: Float32Array;
  marginMw: number | null;
}

/**
 * The station's year with the project (#1564): the series route's net flow plus the run's hourly delta in kW, and the margin, `operating_margin` times the
 * operating capacity C in MW, as the answer and the headroom record serve them. Null unless the run's base case is the served one (`sameBaseCase`): a
 * delta on another base case is never added to this year (#1488), nor one screened on an earlier build of it (`current` false, the run's
 * `base_case_current`, #1742). A run that records no build (`current` null) is read as before.
 */
export function hourlyWithProject(
  base: { net: ArrayLike<number>; baseCase: BaseCase; capacityMw: number | null },
  delta: { net_flow_kw: ArrayLike<number>; operating_margin: number; baseCase: BaseCase; current: boolean | null },
): HourlyYear | null {
  if (delta.current === false || !sameBaseCase(base.baseCase ?? null, delta.baseCase ?? null)) return null;
  const without = Float32Array.from(base.net);
  return {
    without,
    with: Float32Array.from(without, (v, h) => v + (delta.net_flow_kw[h] ?? Number.NaN) / KW_PER_MW),
    marginMw: base.capacityMw === null ? null : delta.operating_margin * base.capacityMw,
  };
}

/**
 * The line an opened run shows above its result, and its printed report carries, when a newer build has been sealed since it was screened (#1742): "What-if,
 * base case refreshed", `{screened}` the run's build date and `{built}` the served build's. Null for a run on the newest build, one that records no build, or
 * while either date is unknown. The run's build id is never served: only its date.
 */
export function refreshedLine(
  run: Pick<ScenarioRunListed, "base_case_current" | "base_built_on"> | undefined,
  builtAt: string | undefined,
  t: TFunction,
  lang: Lang,
): string | null {
  if (run?.base_case_current !== false || !run.base_built_on || !builtAt) return null;
  return t("What-if, base case refreshed", {
    screened: longDate(run.base_built_on, lang),
    built: longDate(builtDate(builtAt), lang),
  });
}

/** One month of the year without and with the project: its first hour, and the highest and lowest net flow of each, NaN where it has no value. */
export interface MonthExtremes {
  firstHour: number;
  maxWithout: number;
  minWithout: number;
  maxWith: number;
  minWith: number;
}

/** The twelve months' highest and lowest net flow without and with the project, April first, as the fiscal year runs (hour 0 is the served year's `yearStart`). */
export function monthlyExtremes(without: ArrayLike<number>, withProject: ArrayLike<number>): MonthExtremes[] {
  const months: MonthExtremes[] = [];
  const keep = (a: number, b: number | undefined, pick: (x: number, y: number) => number) =>
    b === undefined || !Number.isFinite(b) ? a : Number.isNaN(a) ? b : pick(a, b);
  const start = yearStart();
  let month = -1;
  for (let h = 0; h < without.length; h++) {
    const m = new Date(start + h * 3_600_000).getUTCMonth();
    if (m !== month) {
      month = m;
      months.push({ firstHour: h, maxWithout: NaN, minWithout: NaN, maxWith: NaN, minWith: NaN });
    }
    const r = months[months.length - 1]!;
    r.maxWithout = keep(r.maxWithout, without[h], Math.max);
    r.minWithout = keep(r.minWithout, without[h], Math.min);
    r.maxWith = keep(r.maxWith, withProject[h], Math.max);
    r.minWith = keep(r.minWith, withProject[h], Math.min);
  }
  return months;
}

/** The side of the operating margin a year comes nearest to or goes past: forward (load) or reverse flow. */
export type MarginSide = "forward" | "reverse";

/** The limiting hour of a year with the project, in MW: its side, the hour, the flows there, the margin, the slack (negative past it), the first hour past it. */
export interface LimitingHour {
  side: MarginSide;
  hour: number;
  withMw: number;
  withoutMw: number;
  marginMw: number;
  slackMw: number;
  firstPastHour: number | null;
}

/**
 * The limiting hour (#1625): of every finite hour of the year with the project, the side and hour of the least slack to the operating margin, `marginMw -
 * with` forward and `with + marginMw` reverse, the earlier hour on a tie (forward before reverse in one hour); and the first hour whose slack on that side
 * is below zero, null when none is. Null with no margin or no finite hour. One thermal limit only: the count of hours past it stays the engine's KPI.
 */
export function limitingHour(year: HourlyYear): LimitingHour | null {
  const m = year.marginMw;
  if (m === null) return null;
  const slack = (side: MarginSide, v: number) => (side === "forward" ? m - v : v + m);
  let best: { side: MarginSide; hour: number; slackMw: number } | null = null;
  for (let h = 0; h < year.with.length; h++) {
    const v = year.with[h]!;
    if (!Number.isFinite(v)) continue;
    for (const side of ["forward", "reverse"] as const) {
      const s = slack(side, v);
      if (best === null || s < best.slackMw) best = { side, hour: h, slackMw: s };
    }
  }
  if (best === null) return null;
  let firstPastHour: number | null = null;
  for (let h = 0; h < year.with.length && firstPastHour === null; h++) {
    const v = year.with[h]!;
    if (Number.isFinite(v) && slack(best.side, v) < 0) firstPastHour = h;
  }
  return {
    ...best,
    withMw: year.with[best.hour]!,
    withoutMw: year.without[best.hour] ?? Number.NaN,
    marginMw: m,
    firstPastHour,
  };
}

/** The side as the headroom rows name it: the forward side is added load's, the reverse side added generation's. */
const SIDE_ROW = { forward: "Headroom, side, load", reverse: "Headroom, side, reverse flow" } as const;

/**
 * The limiting hour as label and value rows: the side of the margin, the date and hour, the flows there, the margin on that side, the distance to it left
 * or past, and the first hour past it or a line that says none is. Never called headroom: one thermal limit, screened.
 */
export function limitingRows(limit: LimitingHour, t: TFunction, lang: Lang): [string, string][] {
  const mw = (v: number) => `${nf(v, lang, 2)} ${MW}`;
  const at = (hour: number) => t("What-if, limiting, at", hourParts(hour, lang));
  const signed = limit.side === "forward" ? limit.marginMw : -limit.marginMw;
  return [
    [t("What-if, limiting, side"), t(SIDE_ROW[limit.side])],
    [t("What-if, limiting, hour"), at(limit.hour)],
    [t("What-if, limiting, without"), mw(limit.withoutMw)],
    [t("What-if, limiting, with"), mw(limit.withMw)],
    [t("What-if, hourly, margin"), mw(signed)],
    [
      t("What-if, limiting, distance"),
      t(limit.slackMw < 0 ? "What-if, limiting, past" : "What-if, limiting, left", {
        value: mw(Math.abs(limit.slackMw)),
      }),
    ],
    [
      t("What-if, limiting, first past"),
      limit.firstPastHour === null ? t("What-if, limiting, never past") : at(limit.firstPastHour),
    ],
  ];
}

/** A side of the month-by-hour grid, as its arrays are named: load (the forward side) and reverse flow. */
export type GridSide = "load" | "reverse";
export const GRID_SIDE: Record<MarginSide, GridSide> = { forward: "load", reverse: "reverse" };
/** Each side's row, as the month-by-hour switch and caption name it. */
export const SIDE_CELL = { load: "What-if, monthhour, forward", reverse: "What-if, monthhour, reverse" } as const;

/** The month-by-hour headroom in MW, 12 months from April by 24 hours of the day (JST), each side's least slack (NaN for a cell with no finite hour), and per cell the days past the margin. */
export interface MonthHourGrid {
  load: number[][];
  reverse: number[][];
  pastDays: Record<GridSide, number[][]>;
}

/** The month-by-hour cell of hour `h` of the year (hour 0 is `yearStart`, midnight JST): its month, April 0, and its hour of the day. */
const monthHourOf = (h: number): [number, number] => {
  const d = new Date(yearStart() + h * 3_600_000);
  return [(d.getUTCMonth() + 9) % 12, d.getUTCHours()];
};

/**
 * The month-by-hour headroom (#1659), the 576 profile of hosting-capacity maps: for each month, April first, and each hour of the day (hour 0 is `yearStart`,
 * midnight JST), the least slack of the year with the project, `limitingHour`'s own, `marginMw - with` for load and `with + marginMw` for reverse flow, and
 * the days whose slack there is below zero. A non-finite hour is skipped; a cell with none stays NaN, never zero. Null with no margin.
 */
export function monthHourHeadroom(year: HourlyYear): MonthHourGrid | null {
  const m = year.marginMw;
  if (m === null) return null;
  const cells = (fill: number) => Array.from({ length: 12 }, () => new Array<number>(24).fill(fill));
  const grid: MonthHourGrid = {
    load: cells(NaN),
    reverse: cells(NaN),
    pastDays: { load: cells(0), reverse: cells(0) },
  };
  for (let h = 0; h < year.with.length; h++) {
    const v = year.with[h]!;
    if (!Number.isFinite(v)) continue;
    const [month, hour] = monthHourOf(h);
    for (const [side, slack] of [
      ["load", m - v],
      ["reverse", v + m],
    ] as const) {
      const row = grid[side][month]!;
      if (!(slack >= row[hour]!)) row[hour] = slack; // NaN compares false, so the first finite hour sets the cell
      const past = grid.pastDays[side][month]!;
      if (slack < 0) past[hour] = past[hour]! + 1;
    }
  }
  return grid;
}

/** The month-by-hour curtailment of one profile: per cell (12 months from April by 24 hours of the day, JST), the energy curtailed in kWh and the hours with any. */
export interface MonthHourCurtailment {
  energyKwh: number[][];
  hours: number[][];
}

/**
 * The month-by-hour curtailment (#1713): one curtailment profile in kW, hour 0 first, summed into `monthHourHeadroom`'s cells, so the cells' energy is the
 * profile's sum (one hour of kW is that many kWh). An hour of 0 kW adds no hour to its cell. Null for a null profile (a run stored before the profiles).
 */
export function monthHourCurtailment(series: readonly number[] | null | undefined): MonthHourCurtailment | null {
  if (!series) return null;
  const cells = () => Array.from({ length: 12 }, () => new Array<number>(24).fill(0));
  const grid = { energyKwh: cells(), hours: cells() };
  series.forEach((kw, h) => {
    const [month, hour] = monthHourOf(h);
    const [energy, hours] = [grid.energyKwh[month]!, grid.hours[month]!];
    energy[hour] = energy[hour]! + kw;
    if (kw > 0) hours[hour] = hours[hour]! + 1;
  });
  return grid;
}

/** The hours a year at which the curtailment duration curve is read as a table, the year's most curtailed hour first. */
export const EXCEEDANCE_HOURS = [1, 10, 50, 100, 250, 500, 1000, 2000] as const;

/** One curtailment profile's duration curve (#1757): its hours highest first, its hours above 0 kW, and the kW reached in at least each mark's hours. */
export interface CurtailmentDuration {
  sorted: Float32Array;
  hours: number;
  marks: { hours: number; kw: number }[];
}

/**
 * The curtailment duration curve (#1757): one curtailment profile in kW over the base case's year, sorted highest first (`windowDuration`), read as
 * "curtailed by at least kw in hours hours a year" at `EXCEEDANCE_HOURS`, cut where a mark passes the profile's curtailed hours. Null for a null profile.
 */
export function curtailmentDuration(series: readonly number[] | null | undefined): CurtailmentDuration | null {
  if (!series) return null;
  const sorted = windowDuration(series, [0, series.length - 1]);
  let hours = 0;
  while (hours < sorted.length && sorted[hours]! > 0) hours++;
  const marks = EXCEEDANCE_HOURS.filter((n) => n <= hours).map((n) => ({ hours: n, kw: sorted[n - 1]! }));
  return { sorted, hours, marks };
}

/** The duration table's rows over the profiles shown: each mark any profile reaches, with each profile's kW there, null where it does not reach it. */
export const exceedanceRows = (curves: CurtailmentDuration[]) =>
  EXCEEDANCE_HOURS.filter((n) => curves.some((c) => n <= c.hours)).map((n) => ({
    hours: n,
    kw: curves.map((c) => c.marks.find((m) => m.hours === n)?.kw ?? null),
  }));

/** One row of a run's scenario assumptions: its label, its value, its unit (empty when the value carries its own) and where it comes from (empty for none). */
export interface Assumption {
  label: string;
  value: string;
  unit: string;
  source: string;
}

export const KIND_ROW: Record<Kind, string> = {
  add_load: "What-if, kind, demand",
  add_storage: "What-if, kind, storage",
  add_pv: "What-if, kind, pv",
};
const PROFILE_ROW = {
  flat: "What-if, profile, flat",
  demand: "What-if, profile, demand",
  custom: "What-if, profile, custom",
} as const;
export const DISPATCH_ROW: Record<Dispatch, string> = {
  reverse_flow: "What-if, dispatch, reverse flow",
  peak_shave: "What-if, dispatch, peak shave",
  capture: "What-if, dispatch, capture",
  schedule: "What-if, dispatch, schedule",
  arbitrage: "What-if, dispatch, arbitrage",
};
export const CONNECTION_ROW: Record<Connection, string> = {
  firm: "What-if, connection, firm",
  flexible: "What-if, connection, flexible",
};

/** An added load's connection; a run listed by the API carries none when it is the default, firm. */
export const connectionOf = (m: Extract<Modification, { type: "add_load" }>): Connection =>
  (m.connection as Connection | undefined) ?? CONNECTIONS[0];

/** A succeeded run's parts as the assumptions and the report read them, as submitted or as the API lists them, a load's default share unwritten. */
type RunParts = Pick<ScenarioRunListed, "base_case" | "spec_hash"> & { modifications?: Modification[] | null };

/**
 * A succeeded run's scenario assumptions (#1643), in order: each part as entered (the export header's project line, then its model's fields with their
 * units), the base case's weather year, the data date, the operating margin from the hourly answer (a "not served" row with no number when there is none),
 * the spec hash, one row per register source in the page's language with its files' dates where it has them, and the caveats. It reads no model name,
 * alias, version or run id (decision 0041 point 4); every word is a copy row.
 */
export function assumptionsOf(
  run: RunParts,
  hourly: { operating_margin: number } | null,
  builtAt: string | undefined,
  sources: RegisterSource[],
  t: TFunction,
  {
    lang,
    nameOf = () => undefined,
    price,
  }: { lang: Lang; nameOf?: (key: string) => string | undefined; price?: string | null },
): Assumption[] {
  const entered = t("What-if, assumptions, entered");
  const kw = t("What-if, unit, power");
  const row = (label: string, value: string, unit = "", source = ""): Assumption => ({ label, value, unit, source });
  const percent = (v: number) => `${nf(v * 100, lang, 0)}%`;
  const parts = (run.modifications ?? []).flatMap((m, i) => {
    const name = nameOf(m.station_id);
    const station = name ? t("What-if, assumptions, station", { name, key: m.station_id }) : m.station_id;
    const p = projectOf(m);
    const head = row(
      t("What-if, part", { n: nf(i + 1, lang, 0) }),
      t("What-if, file, project", { kind: t(KIND_ROW[m.type]), station, size: nf(p.size, lang, 0), unit: kw }),
    );
    if (m.type === "add_storage")
      return [
        head,
        row(t("What-if, assumptions, power"), nf(m.power_kw, lang, 0), kw, entered),
        row(t("What-if, assumptions, duration"), nf(m.duration_h, lang, 2), t("What-if, unit, hours"), entered),
        row(t("What-if, efficiency"), percent(m.round_trip_efficiency), "", entered),
        row(
          t("What-if, dispatch"),
          t(DISPATCH_ROW[(m.dispatch as Dispatch | undefined) ?? DISPATCHES[0]]),
          "",
          entered,
        ),
        // An arbitrage store's prices are the member's own (#2048); a store with none of its own took the run's one curve (#2118) or, with neither,
        // its area's JEPX price (#2102): `price`, the curve the stations route says priced the station, names which. Each key is its own literal t()
        // call, so the build's copy check (scripts/copyReads.ts) sees each.
        ...(m.dispatch === "arbitrage"
          ? [
              price && !m.price_yen_per_kwh
                ? row(t("What-if, price, used"), price, "", entered)
                : row(
                    t("What-if, price, file"),
                    m.price_yen_per_kwh ? t("What-if, price, own") : t("What-if, price, shared"),
                    "",
                    entered,
                  ),
            ]
          : []),
      ];
    const size = row(t("What-if, assumptions, size"), nf(m.size_kw, lang, 0), kw, entered);
    if (m.type === "add_load")
      return [
        head,
        size,
        row(t("What-if, profile"), t(PROFILE_ROW[m.profile]), "", entered),
        row(t("What-if, connection"), t(CONNECTION_ROW[connectionOf(m)]), "", entered),
        // A share is named only under 1, the API's default left unwritten, so a run without one keeps its rows.
        ...(m.non_firm_share !== undefined && m.non_firm_share < 1
          ? [row(t("What-if, connection, share"), nf(m.non_firm_share * 100, lang, 1), "", entered)]
          : []),
      ];
    return [head, size];
  });
  const estimate = t("What-if, assumptions, estimate");
  const base = run.base_case
    ? [row(t("What-if, assumptions, weather year"), String(run.base_case.weather_year), "", estimate)]
    : [];
  const built = builtAt
    ? [row(t("What-if, assumptions, data date"), longDate(builtDate(builtAt), lang), "", estimate)]
    : [];
  const margin = hourly
    ? row(t("What-if, hourly, margin"), percent(hourly.operating_margin), "", t("What-if, assumptions, rule"))
    : row(t("What-if, hourly, margin"), t("What-if, assumptions, margin, not served"));
  const list = new Intl.ListFormat(lang === "ja" ? "ja-JP" : "en-GB", { type: "conjunction" });
  const registered = sources.map((s) => {
    const x = s[lang];
    const dates = Object.values(s.vintage?.[lang] ?? {});
    const value =
      dates.length > 0
        ? t("What-if, assumptions, vintage", { provides: x.provides, dates: list.format(dates) })
        : x.provides;
    return row(x.source, value, "", x.publisher);
  });
  const note = t("What-if, assumptions, note");
  return [
    ...parts,
    ...base,
    ...built,
    margin,
    row(t("What-if, assumptions, spec"), run.spec_hash),
    ...registered,
    row(note, t("What-if, caveat")),
    row(note, t("Footer, caveat", { ns: "workbench" })),
    row(t("What-if, assumptions, terms"), t("Series export, terms", { ns: "workbench" })),
  ];
}

/** The rows as plain-text lines, `label: value unit (source)`, the unit and the source left out where they are empty. */
export const assumptionsText = (rows: Assumption[]) =>
  rows.map((r) => `${r.label}: ${r.value}${r.unit ? ` ${r.unit}` : ""}${r.source ? ` (${r.source})` : ""}`).join("\n");

const ENERGY = /_kwh$/;
const YEN = /_yen$/;
const SHARE_KPI = /_share$/;

/**
 * A KPI's value with its unit, and a change with its sign; a share (a capture store's `captured_share`, #1846) in percent; an arbitrage store's revenue
 * (#2048) in yen.
 */
export function figuresOf(t: TFunction, lang: Lang) {
  const unit = (kpi: string) =>
    t(ENERGY.test(kpi) ? "What-if, unit, energy" : YEN.test(kpi) ? "What-if, unit, yen" : "What-if, unit, hours");
  const figure = (v: number, kpi: string) =>
    SHARE_KPI.test(kpi) ? `${nf(v * 100, lang, 1)}%` : `${nf(v, lang, 0)} ${unit(kpi)}`;
  const change = (v: number, kpi: string) =>
    SHARE_KPI.test(kpi) ? `${nf(v * 100, lang, 1, false, true)}%` : `${nf(v, lang, 0, false, true)} ${unit(kpi)}`;
  return { figure, change };
}

/**
 * An added load's or added PV's connection figures as the tab prints them, the one formatting any other printed view reuses: {kpi, label, value}, the firm
 * size and the storage-backed one in "What-if, unit, power" under its type's row, the hours and energy as `figuresOf` gives them, the share in percent. A
 * figure the run lacks has no row.
 */
export function connectionRowsOf(l: LoadConnection, t: TFunction, lang: Lang) {
  const { figure } = figuresOf(t, lang);
  const valueOf = (kpi: string, v: number) =>
    kpi === "firm_size_kw" || kpi === STORAGE_BACKED
      ? `${nf(v, lang, 0)} ${t("What-if, unit, power")}`
      : kpi === "load_curtailed_share" || kpi === "curtailed_share"
        ? `${nf(v * 100, lang, 1)}%`
        : figure(v, kpi);
  return connectionKpis(l).map(({ kpi, value }) => ({
    kpi,
    label: t(connectionKpiRow(l.type, kpi)),
    value: valueOf(kpi, value),
  }));
}

/**
 * Each added load's least non-firm share that adds no overload hour (`non_firm_share_needed`, #1793) at the station, by the part's position: its own
 * `<position>.add_load.` row, or the bare row the fixture serves for a run of one part. A run stored before the figure has none.
 */
export function nonFirmNeededOf(kpis: ScenarioKpiRow[], station: string): Map<number, number> {
  const needed = new Map<number, number>();
  for (const r of kpis) {
    const m = r.station_id === station ? /^(?:(\d+)\.add_load\.)?non_firm_share_needed$/.exec(r.kpi) : null;
    if (m) needed.set(Number(m[1] ?? 0), r.value);
  }
  return needed;
}

/** The claim whose caveat closes the scenario report: what indicative headroom is, and its limits. */
const REPORT_CLAIM = "headroom-indicative";

/** One section of the scenario report, in the order printed. */
export type ReportSection =
  | { kind: "header"; rows: [string, string][] }
  | { kind: "parts"; rows: Assumption[] }
  | { kind: "kpis"; rows: CompareRow[]; parts: PartRow[] }
  | { kind: "limiting"; rows: [string, string][] }
  | { kind: "storage"; hint: StorageHint }
  | { kind: "monthhour"; side: GridSide; grid: MonthHourGrid }
  | { kind: "curtailment"; sides: { side: "load" | "pv"; curve: CurtailmentDuration }[] }
  | { kind: "sources"; rows: Assumption[] }
  | { kind: "refreshed"; text: string }
  | { kind: "caveat"; text: string };

/** What the scenario report reads: only what the What-if tab already holds for a succeeded run. */
export interface ReportInput {
  run: RunParts & { display_name?: string | null; base_case_current?: boolean | null };
  kpis: ScenarioKpiRow[];
  station: string;
  name?: string | undefined;
  area?: string | undefined;
  /** The year with the project (`hourlyWithProject`), null when its hours are not served or not on the served base case. */
  year: HourlyYear | null;
  hourly: { operating_margin: number } | null;
  /** The run's curtailment profiles at the station (#1724), each null when not stored: the run's own result, never added to the served year. */
  curtailed: { load: readonly number[] | null; pv: readonly number[] | null };
  builtAt: string | undefined;
  /** The day printed, `YYYY-MM-DD`. */
  printedOn: string;
  sources: RegisterSource[];
  /** The tab's line for a run screened on an earlier build (`refreshedLine`), printed under the header; null or absent for any other run. */
  refreshed?: string | null;
  /** The served base case and the served year's net flow at the station (`useYear`): the hour basis of `resultScope`. */
  served?: ScenarioBaseCase | undefined;
  series?: ArrayLike<number> | null | undefined;
}

/** The scope of a result (#1875): its rows (substation, area, weather year, data date) and the hours its counts are out of, null when not given. */
export interface ResultScope {
  rows: [string, string][];
  hours: number | null;
}

/**
 * The basis of presentation of one run, or of two compared at one station (#1875): the substation ("What-if, assumptions, station"), its area, the weather
 * year, the data date, and the hour basis, the length of the served year's series, never a written count. The hour basis is given only when every run is on
 * the served base case (`base_case_current` true and `sameBaseCase`): otherwise it is null, never estimated, and the refreshed line says why. The printed
 * header (`reportOf`) and the tab's line (`scopeLine`) both read it.
 */
export function resultScope(
  input: {
    station: string;
    name?: string | undefined;
    area?: string | undefined;
    runs: (Pick<ScenarioRunListed, "base_case"> & { base_case_current?: boolean | null })[];
    builtAt: string | undefined;
    served: ScenarioBaseCase | undefined;
    series: ArrayLike<number> | null | undefined;
  },
  t: TFunction,
  lang: Lang,
): ResultScope {
  const { station, name, area, runs, builtAt, served, series } = input;
  const year = runs[0]?.base_case?.weather_year;
  const rows: [string, string][] = [
    [t("What-if, report, substation"), name ? t("What-if, assumptions, station", { name, key: station }) : station],
    ...(area ? [[t("What-if, report, area"), area] as [string, string]] : []),
    ...(year === undefined ? [] : [[t("What-if, assumptions, weather year"), String(year)] as [string, string]]),
    ...(builtAt
      ? [[t("What-if, assumptions, data date"), longDate(builtDate(builtAt), lang)] as [string, string]]
      : []),
  ];
  const onServed = runs.every((r) => r.base_case_current === true && sameBaseCase(r.base_case, served ?? null));
  return { rows, hours: series && series.length > 0 && onServed ? series.length : null };
}

/** The tab's scope line: the rows joined as the page's language joins a list, then "What-if, scope, out of" when the hour basis is given. */
export function scopeLine(scope: ResultScope, t: TFunction, lang: Lang): string[] {
  const list = new Intl.ListFormat(lang === "ja" ? "ja-JP" : "en-GB", { type: "conjunction", style: "narrow" });
  const parts = list.format(scope.rows.map(([label, value]) => `${label} ${value}`));
  return scope.hours === null ? [parts] : [parts, t("What-if, scope, out of", { hours: nf(scope.hours, lang, 0) })];
}

/**
 * The scenario report (#1667): one A4 page of a member's own succeeded run, its sections in order, each from the tab's own helper: the header (the run's
 * name when it has one, then `resultScope`'s rows and hour basis, the day printed), the parts as entered (`assumptionsOf`), base against scenario (`compareRows`, `partRows`), the limiting
 * hour, the storage hint, the limiting side's month-by-hour grid, the curtailment duration of each profile with a curtailed hour, the sources (`assumptionsOf`) and the claim's caveat. A section with no input is left out,
 * never shown as zero. One run at one station: nothing is ordered across stations.
 */
export function reportOf(input: ReportInput, t: TFunction, lang: Lang): ReportSection[] {
  const { run, kpis, station, name, area, year, hourly, builtAt, sources } = input;
  const opts = { lang, nameOf: (k: string) => (k === station ? name : undefined) };
  const all = assumptionsOf(run, hourly, builtAt, sources, t, opts);
  const rest = assumptionsOf({ ...run, modifications: [] }, hourly, builtAt, sources, t, opts);
  const parts = all.slice(0, all.length - rest.length);
  // The header carries the weather year and the data date, and the caveat closes the page: the sources keep the rest.
  const elsewhere = [
    "What-if, assumptions, weather year",
    "What-if, assumptions, data date",
    "What-if, assumptions, note",
  ];
  const sourceRows = rest.filter((r) => !elsewhere.some((k) => t(k) === r.label));
  const scope = resultScope(
    { station, name, area, runs: [run], builtAt, served: input.served, series: input.series },
    t,
    lang,
  );
  const header: [string, string][] = [
    // The member's name of the run comes first when it has one (#1727): the option the page is about.
    ...(run.display_name ? [[t("What-if, report, name"), run.display_name] as [string, string]] : []),
    ...scope.rows,
    ...(scope.hours === null
      ? []
      : [
          [t("What-if, scope, hours"), t("What-if, scope, hours, value", { hours: nf(scope.hours, lang, 0) })] as [
            string,
            string,
          ],
        ]),
    [t("What-if, report, printed"), longDate(input.printedOn, lang)],
  ];
  const sections: ReportSection[] = [{ kind: "header", rows: header }];
  if (input.refreshed) sections.push({ kind: "refreshed", text: input.refreshed });
  if (parts.length > 0) sections.push({ kind: "parts", rows: parts });
  const rows = compareRows(kpis, station);
  const own = partRows(kpis, station);
  if (rows.length > 0 || own.length > 0) sections.push({ kind: "kpis", rows, parts: own });
  const limit = year ? limitingHour(year) : null;
  if (limit) sections.push({ kind: "limiting", rows: limitingRows(limit, t, lang) });
  const hint = storageHintOf(kpis, station);
  if (hint) sections.push({ kind: "storage", hint });
  const grid = year ? monthHourHeadroom(year) : null;
  if (limit && grid) sections.push({ kind: "monthhour", side: GRID_SIDE[limit.side], grid });
  const curtailed = (["load", "pv"] as const).flatMap((side) => {
    const curve = curtailmentDuration(input.curtailed[side]);
    return curve && curve.hours > 0 ? [{ side, curve }] : [];
  });
  if (curtailed.length > 0) sections.push({ kind: "curtailment", sides: curtailed });
  if (sourceRows.length > 0) sections.push({ kind: "sources", rows: sourceRows });
  sections.push({ kind: "caveat", text: t(`${REPORT_CLAIM}.caveat`, { ns: "claims" }) });
  return sections;
}

export {
  CAPTURE_KPIS,
  CONNECTION_KPI_ROW,
  KPIS,
  LOAD_CURTAILED,
  PART_KPIS,
  STORAGE_BACKED,
  SWEEP_KPIS,
  SWEEP_PERCENT,
  compareRows,
  compareRunParts,
  compareRuns,
  connectionKpiRow,
  connectionKpis,
  loadConnectionsOf,
  partRows,
  sameBaseCase,
  type CompareRow,
  type CompareRunsPartRow,
  type CompareRunsRow,
  type LoadConnection,
  type PartRow,
} from "./compare";
