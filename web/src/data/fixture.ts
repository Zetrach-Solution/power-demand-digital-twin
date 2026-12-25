import {
  LOAD_CURTAILED,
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
  type ComparedRun,
} from "../regions/whatif/compare";
import {
  PRICE_BOUNDS,
  PROBLEMS_MAX,
  SCHEDULE_BOUNDS,
  SHAPE_BOUNDS,
  fiscalYearHours,
} from "../regions/whatif/customProfile";
import { ApiError } from "./api";
import { fixtureDatasets } from "./fixtureDatasets";
import BOUNDS from "./scenarioBounds.json" with { type: "json" };
import { orderProblems } from "./scenarioOrder";
import { decodeUnits } from "./stationScope";
import { SERVED_COPY } from "./strings.served";
import type {
  StationExportScope,
  Audience,
  AreaFrame,
  Bundle,
  Frame,
  GridData,
  Headroom,
  HeadroomMap,
  NoValueReason,
  HeadroomKind,
  Layer,
  MemberReason,
  Opening,
  RegisterSource,
  ScenarioKpiRow,
  ScenarioRun,
  ScenarioRunAccepted,
  ScenarioRunStations,
  ScenarioScreenKpi,
  ScenarioScreenOrder,
  ScenarioSpec,
  ServiceAreas,
  StationStatistic,
  Unit,
  Variable,
  Year,
} from "./types";
import type { FiscalYear } from "./types";

// Synthetic data: invented areas, invented substations, invented numbers. Nothing here comes from the estimate, the register or any measurement.
// It stands in for the data side, so it also does the work the data side does (the colour cap, the opening record).

/** The fixture's fiscal year, served in its bundle as the data side serves the build's: FY2024, April 2024 to March 2025, 365 days. */
export const FIXTURE_YEAR: FiscalYear = { fiscalYear: 2024, start: "2024-04-01", hours: 24 * 365 };
const HOURS = FIXTURE_YEAR.hours;

const AREAS = ["AREA_A", "AREA_B", "AREA_C"] as const;
const AREA_NAMES = Object.fromEntries(
  AREAS.map((a, i) => [a, { en: `Area ${"ABC"[i]}`, ja: `エリア${"ABC"[i]}` }]), // cjk-ok: ja-ui
) as Bundle["areaNames"];

const PER_AREA = 16;

// cjk-ok-begin: ja-ui (the invented sources' Japanese interface text)
/** Invented sources, in the shape the route serves: a source with two links, a source with one, and one that is not public (no address, its terms say so). */
const REGISTER_SOURCES: RegisterSource[] = [
  {
    key: "Area A",
    group: "utility",
    pageUrl: "https://example.test/a/records",
    termsUrl: "https://example.test/a/terms",
    en: {
      source: "Flow records",
      links: [
        { label: "Flow records", url: "https://example.test/a/records" },
        { label: "terms", url: "https://example.test/a/terms" },
      ],
      publisher: "Utility A",
      provides: "Hourly flow records; the substation list",
      terms: "No licence named; all rights reserved.",
      dateRead: "2026-10-16",
    },
    ja: {
      source: "潮流実績",
      links: [
        { label: "潮流実績", url: "https://example.test/a/records" },
        { label: "利用条件", url: "https://example.test/a/terms" },
      ],
      publisher: "事業者A",
      provides: "潮流実績(時間別);配変の一覧",
      terms: "ライセンスの明示なし。",
      dateRead: "2026-10-16",
    },
  },
  {
    key: "Boundaries",
    group: "other",
    pageUrl: "https://example.test/b/boundaries",
    termsUrl: null,
    en: {
      source: "Municipal boundaries",
      links: [{ label: "Municipal boundaries", url: "https://example.test/b/boundaries" }],
      publisher: "Agency B",
      provides: "Municipal boundaries",
      terms: "Terms not found.",
      dateRead: "2026-10-18",
    },
    ja: {
      source: "行政区域",
      links: [{ label: "行政区域", url: "https://example.test/b/boundaries" }],
      publisher: "機関B",
      provides: "行政区域",
      terms: "利用条件は見つかっていません。",
      dateRead: "2026-10-18",
    },
    // An invented file date, in the shape the two FIT rows carry (dt/publish/register_sources_json.py).
    vintage: { en: { boundaries_month: "September 2025" }, ja: { boundaries_month: "2025/09" } },
  },
  {
    key: "Third party",
    group: "other",
    pageUrl: null,
    termsUrl: null,
    en: {
      source: "A third party's web map",
      links: [],
      publisher: "Company C",
      provides: "Substation locations",
      terms: "Not public; its terms were not found.",
      dateRead: "Not read",
    },
    ja: {
      source: "第三者のウェブ地図",
      links: [],
      publisher: "C社",
      provides: "配変の位置",
      terms: "公開されていません。利用条件は見つかっていません。",
      dateRead: "未確認",
    },
  },
];
// cjk-ok-end

/** The fixture unit that has no service-area polygon. */
export const NO_OUTLINE = "AREA_C/S10";
/** The claim a headroom record stands on: the build definition's id (`headroom_claim_id`), which has no version in it. */
export const CLAIM_ID = "headroom-indicative";
/** A run id shaped like a real one, so a test can tell whether a member surface leaks it. Only an internal build shows a run id. */
export const FIXTURE_RUN_ID = "stage2_pvaware_fy2024_fixture";
/** One sealed build the fixture serves: its fiscal year, run id, date and the seed of its synthetic series. */
export interface FixtureBuild {
  year: FiscalYear;
  runId: string;
  builtAt: string;
  seed: number;
}
/** The newest build, of the latest fiscal year: the default. */
export const FIXTURE_BUILD: FixtureBuild = {
  year: FIXTURE_YEAR,
  runId: FIXTURE_RUN_ID,
  builtAt: "2026-10-20T03:00:00Z",
  seed: 11,
};
/** An earlier fiscal year's build, served beside the default one under `?fiscalYears=two` (index.ts): FY2022 also has 8,760 hours, so every series keeps its length. */
export const FIXTURE_EARLIER_BUILD: FixtureBuild = {
  year: { fiscalYear: 2022, start: "2022-04-01", hours: 24 * 365 },
  runId: "stage2_pvaware_fy2022_fixture",
  builtAt: "2026-06-01T03:00:00Z",
  seed: 2022,
};
/** A unit the build could neither outline nor place: its feature has null geometry and nothing is drawn. */
export const NOT_DRAWN = "AREA_B/S16";
/**
 * Two neighbours of one municipality whose free-text names run past one line and differ only in their last word, as register names can: a page that cuts a name with an ellipsis
 * shows them as the same text. Every other unit keeps its short name.
 */
export const LONG_NAMES: Record<string, string> = {
  "AREA_B/S10": "Substation Higashi-Kawaguchi Riverside Industrial Park North",
  "AREA_B/S11": "Substation Higashi-Kawaguchi Riverside Industrial Park South",
};
/**
 * A unit named in Japanese, as register names are, in a Japanese-named municipality of its own (its own code, so it has no neighbours): the page tags each such name `lang="ja"`
 * in both interface languages, so a screen reader says it with a Japanese voice (WCAG 2.2 SC 3.1.2). Every other unit keeps its English name. The kanji are built from code points:
 * the language rule keeps Japanese characters out of the source (tests/unit/test_english_only_markers.py).
 */
export const JAPANESE_NAME = {
  key: "AREA_A/S14",
  // Shinjuku substation, and Shinjuku ward
  name: String.fromCodePoint(0x65b0, 0x5bbf, 0x5909, 0x96fb, 0x6240),
  municipality: String.fromCodePoint(0x65b0, 0x5bbf, 0x533a),
  municipalityCode: "13104",
};

/** The fixture's own knowledge of which estimate layer an area is on. It decides which kinds exist; since decision 0038 the tier is served to every audience. */
const LAYER_OF_AREA: Layer[] = ["z1", "z1s", "z2"];
const layerOf = (u: Unit): Layer => LAYER_OF_AREA[(AREAS as readonly string[]).indexOf(u.area)] ?? "z2";

function makeUnits(): Unit[] {
  const units: Unit[] = [];
  AREAS.forEach((area, a) => {
    for (let i = 0; i < PER_AREA; i++) {
      const col = i % 4;
      const row = Math.floor(i / 4);
      // No own series: the last unit of C (which also has no operating capacity) and one unit of A that has a capacity, so its reason can be told.
      const noOwn = (a === 2 && i === PER_AREA - 1) || (a === 0 && i === 7);
      const negDemand = a === 1 && i === 5;
      const key = `${area}/S${String(i + 1).padStart(2, "0")}`;
      const ja = key === JAPANESE_NAME.key;
      units.push({
        key,
        name: ja ? JAPANESE_NAME.name : (LONG_NAMES[key] ?? `Substation ${"ABC"[a]}-${String(i + 1).padStart(2, "0")}`),
        area,
        municipality: ja ? JAPANESE_NAME.municipality : `Town ${"ABC"[a]}${row + 1}`,
        municipalityCode: ja ? JAPANESE_NAME.municipalityCode : `${20 + a}10${row}`,
        // The unit with neither outline nor register coordinates has no label point either, as the build serves it (dt/publish/service_areas.py writes geometry, label_lon
        // and label_lat null together), so the station-dot map draws no dot and no ring for it, which is what its card says.
        centre: key === NOT_DRAWN ? null : [135 + a * 1.4 + col * 0.3, 34 + row * 0.3],
        hasSeries: !noOwn,
        // Invented flags. The data side decides who is flagged. Since decision 0038 a signed-in member is served the reason a unit is outside the counted set,
        // and the fixture serves it to both audiences. It serves only codes the data serves: a station compared with its own measurement is counted like any other.
        rankingEligible: !(noOwn || negDemand),
        loadHeadroomEligible: !(noOwn || negDemand),
        reverseHeadroomEligible: !(noOwn || negDemand),
        ...(noOwn || negDemand
          ? {
              flagReason: noOwn ? "series-shared" : "negative-demand",
            }
          : {}),
        // Invented capacities and layers: area A is layer z1, B is z1s, C is z2; the last unit of C has no operating capacity.
        operatingCapacityMw: a === 2 && i === PER_AREA - 1 ? null : 8 + ((i * 5) % 13),
        layer: LAYER_OF_AREA[a]!,
        // Invented, like the layers: area C is a model estimate, the others rest on a published flow.
        basis: a === 2 ? "model estimate" : "built on a published flow",
      });
    }
  });
  return units;
}

function square(c: [number, number], half: number): GeoJSON.Polygon {
  const [x, y] = c;
  return {
    type: "Polygon",
    coordinates: [
      [
        [x - half, y - half],
        [x + half, y - half],
        [x + half, y + half],
        [x - half, y + half],
        [x - half, y - half],
      ],
    ],
  };
}

/** A small deterministic generator, so every run draws the same synthetic year. */
function rng(seed: number): () => number {
  let s = seed >>> 0;
  return () => {
    s = (Math.imul(s, 1664525) + 1013904223) >>> 0;
    return s / 4294967296;
  };
}

function seriesOf(index: number, flagged: boolean, seed: number): Year {
  const r = rng(index + seed);
  const scale = 4 + r() * 10;
  const base = 2 + r() * 6;
  const pvPeak = 3 + r() * 14;
  const net = new Float32Array(HOURS);
  const gross = new Float32Array(HOURS);
  const pv = new Float32Array(HOURS);
  for (let h = 0; h < HOURS; h++) {
    const hod = h % 24;
    const doy = h / 24;
    const season = 0.75 + 0.25 * Math.cos(((doy - 30) / 365) * 2 * Math.PI);
    const daylight = Math.max(0, Math.sin(((hod - 6) / 12) * Math.PI));
    const demand = base + scale * (0.5 + 0.5 * Math.sin(((hod - 9) / 24) * 2 * Math.PI)) * season;
    const solar = pvPeak * daylight * (0.5 + 0.5 * Math.sin((doy / 365) * Math.PI));
    pv[h] = solar;
    gross[h] = demand;
    net[h] = demand - solar - (flagged ? 60 : 0);
  }
  return { net, gross, pv };
}

const pick = (y: Year, v: Variable): Float32Array => (v === "demand" ? y.gross : y[v]);

/**
 * One year statistic of one station's hourly values, as the data side takes it (dt/api/store.py station_statistics): the extremes; the p-th percentile by linear interpolation between the
 * sorted values (numpy's default); or the number of hours strictly above x MW. The first three are rounded to four decimals, as the route serves them.
 */
export function yearStatisticOf(values: ArrayLike<number>, stat: StationStatistic, arg?: number): number {
  const r4 = (v: number) => Math.round(v * 1e4) / 1e4;
  const year = Float64Array.from(values);
  if (stat === "hours_above") return year.filter((v) => v > arg!).length;
  year.sort();
  if (stat === "max") return r4(year[year.length - 1]!);
  if (stat === "min") return r4(year[0]!);
  const at = (arg! / 100) * (year.length - 1);
  const lo = Math.floor(at);
  const hi = Math.min(lo + 1, year.length - 1);
  return r4(year[lo]! + (year[hi]! - year[lo]!) * (at - lo));
}

function cap95(values: Float32Array): number {
  const a = Float32Array.from(values, (x) => Math.abs(x)).sort();
  return Math.max(1, a[Math.floor(a.length * 0.95)] ?? 1);
}

// The share of hours the headroom value is reached in: the build definition the value is computed from, served in the key numbers as `headroom.share_of_hours`.
const REACHED_SHARE = 0.9;

const KEY_NUMBERS = {
  stations: { headline: 48 },
  // Invented tier counts that sum to the headline, and an invented area-total comparison; the real rows are the build's.
  tiers: { register: { total: { T1: 10, T2: 8, T3: 28, none: 2 } } },
  capture_fy2024: { within_10pct: 2, by_region: { AREA_A: 104, AREA_B: 96, AREA_C: 118 } },
  // Invented figures in the shape the build publishes (`validation_panel`): A is the calibration area with a whole-station median, B has a count below the threshold and a
  // partial block, C has no station-level truth.
  validation_panel: {
    min_for_median: 5,
    small_count_below: 16,
    calibration_area: { AREA_A: true, AREA_B: false, AREA_C: false },
    station_level_truth: { AREA_A: true, AREA_B: true, AREA_C: false },
    whole_station: { AREA_A: { n: 14, r_median: 0.8, cv_rmse_median: 40.5 }, AREA_B: { n: 2 } },
    partial: { AREA_B: { n: 9, r_median: 0.5, cv_rmse_median: 150.5 } },
    monthly_ratio: {
      AREA_A: { median: 1.02, min: 0.9, max: 1.2, n_months: 12 },
      AREA_B: { median: 0.98, min: 0.85, max: 1.1, n_months: 12 },
      AREA_C: { median: 1.1, min: 0.95, max: 1.3, n_months: 12 },
    },
  },
  regions: 3,
  capture: { tolerance_band_pct: [90.0, 110.0], tolerance_lower_pct: 90.0, tolerance_upper_pct: 110.0 },
  headroom: { share_of_hours: Math.round(REACHED_SHARE * 100) },
};

/** Invented: every sixth unit has a large, sparsely populated service area, and S08 of each area too (A-08 has no value, so a hatched cell carries the flag). The data side decides this from the polygon. */
const isLongFeeder = (unit: Unit) => Number(unit.key.slice(-2)) % 6 === 5 || unit.key.endsWith("S08");

/** Headroom of one unit, as the data side would build it. Exported for the rule tests. */
export function headroomOf(unit: Unit, net: Float32Array, kind: HeadroomKind): Headroom | null {
  if (unit.operatingCapacityMw === null) return null;
  if (kind === "load" && ((unit.layer ?? layerOf(unit)) !== "z1" || !unit.loadHeadroomEligible)) return null;
  if (kind === "reverse" && !unit.reverseHeadroomEligible) return null;
  const c = unit.operatingCapacityMw;
  const raw = Float32Array.from(net, (v) => (kind === "load" ? c - v : c + v));
  const sorted = Float32Array.from(raw).sort();
  const reached = sorted[Math.floor(HOURS * (1 - REACHED_SHARE))] ?? 0;
  let lowestHour = 0;
  let above = 0;
  for (let h = 0; h < HOURS; h++) {
    if ((raw[h] ?? 0) < (raw[lowestHour] ?? 0)) lowestHour = h;
    if ((raw[h] ?? 0) < 0) above++;
  }
  const floor0 = (v: number) => Math.max(0, v);
  return {
    unitKey: unit.key,
    kind,
    ...(unit.layer ? { layer: unit.layer } : {}),
    longFeederLikely: isLongFeeder(unit),
    operatingCapacityMw: c,
    operatingCapacitySource: "opcap_mva",
    reached90: floor0(reached),
    exceedsCapacity: reached < 0,
    aboveCapacity: reached > c,
    median: floor0(sorted[Math.floor(HOURS / 2)] ?? 0),
    hoursAbove: above,
    lowest: { hour: lowestHour, value: floor0(raw[lowestHour] ?? 0) },
    duration: Float32Array.from(sorted, floor0).reverse(),
    gridlines: [2, 4, 6, 8, 10, 12, 14, 16, 18, 20],
    asOf: "2024-04-01",
    claimId: CLAIM_ID,
  };
}

/** A stand-in for the write route's spec hash: the same spec text gives the same hash. */
const hashOf = (text: string) => {
  let h = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) h = Math.imul(h ^ text.charCodeAt(i), 0x01000193) >>> 0;
  return h.toString(16).padStart(8, "0");
};

type Modification = NonNullable<ScenarioSpec["modifications"]>[number];
const countBelow = (a: ArrayLike<number>, v: number) => Array.from(a).filter((x) => x < v).length;
/** The API's bound on one modification's size in kW, the same for every type (src/data/scenarioBounds.json). */
const SIZE_KW_MAX = BOUNDS.add_load.size_kw.maximum;
/**
 * The errors the API gives a custom profile (d2_added_load.ShapeValue, spec.py), a storage operating schedule (#1968, d3_added_storage.ScheduleValue) or a
 * price curve (#2048, d3_added_storage.PriceValue): each hour not a number within the bounds, then a length off the year's.
 */
function shapeErrors(mods: NonNullable<ScenarioSpec["modifications"]>, year: number) {
  return mods.flatMap((m, i) => {
    const [field, bounds, shape] =
      m.type === "add_load" && m.profile === "custom"
        ? ["shape_kw", SHAPE_BOUNDS, (m.shape_kw ?? []) as unknown[]]
        : m.type === "add_storage" && m.dispatch === "schedule"
          ? ["schedule_kw", SCHEDULE_BOUNDS, (m.schedule_kw ?? []) as unknown[]]
          : m.type === "add_storage" && m.dispatch === "arbitrage"
            ? // with no curve the store trades its area's price (#2102): nothing to check
              ["price_yen_per_kwh", PRICE_BOUNDS, (m.price_yen_per_kwh ?? null) as unknown[] | null]
            : [null, SHAPE_BOUNDS, null];
    if (!shape) return [];
    const bad = shape.flatMap((v, h) =>
      typeof v === "number" && v >= bounds.minimum && v <= bounds.maximum
        ? []
        : [{ pointer: `/modifications/${i}/${field}/${h}`, detail: "Input should be a valid number" }],
    );
    return bad.length > 0 || shape.length === fiscalYearHours(year)
      ? bad
      : [{ pointer: "", detail: "Value error, the custom profile does not span the weather year" }];
  });
}
/** The fixture's stand-in for the engine's operating margin, served in its hourly answer: the page reads the margin from there, never from here. */
const FIXTURE_OPERATING_MARGIN = 0.9;

/** An added load's MW above the stand-in margin, the year's own highest net flow, in each hour: what a flexible connection curtails. */
const excessOf = (m: Modification & { type: "add_load" }, y: Year) => {
  const peak = Math.max(...y.net);
  return Array.from(y.net, (v) => Math.max(0, v + m.size_kw / 1000 - peak));
};

/** What a flexible load's connection curtails in each hour, in MW: its excess, at most its non-firm share of the load (#1793); none when firm. */
const curtailedOf = (m: Modification & { type: "add_load" }, y: Year) => {
  const share = m.non_firm_share ?? 1;
  // All of the excess at a share of 1: never more than the load, and min() would leave a rounding residue where the hour's flow is the peak.
  const most = m.connection !== "flexible" ? 0 : share >= 1 ? Infinity : (share * m.size_kw) / 1000;
  return excessOf(m, y).map((v) => Math.min(v, most));
};

/**
 * The curtailment profiles at a station, in kW per hour, as the hourly file gives them (#1704): the flexible loads' excess summed, so it sums to the
 * KPI rows' `load_curtailed_energy_kwh`; the fixture curtails no added PV (its `curtailed_energy_kwh` is 0).
 */
function curtailedAt(mods: Modification[], y: Year) {
  const load = new Array<number>(HOURS).fill(0);
  for (const m of mods)
    if (m.type === "add_load" && m.connection === "flexible")
      curtailedOf(m, y).forEach((v, h) => (load[h] = load[h]! + v * 1000));
  return { pv: new Array<number>(HOURS).fill(0), load };
}

/**
 * The storage operating profile at a station, as the hourly file gives it (#1832): each store charges `power_kw * duration_h / 12` kW in the first 12
 * hours of every day and gives back its round-trip efficiency of it in the other 12, so `kw`'s positive hours sum to the KPI rows' `charged_energy_kwh`
 * and `soc_kwh`, the energy held at the end of each hour, stays between 0 and the energy capacity. The stores at the station are summed; a synthetic cycle
 * that moves no flow here, never the engine's dispatch.
 */
function storageAt(mods: Modification[], y: Year) {
  const kw = new Array<number>(HOURS).fill(0);
  const soc_kwh = new Array<number>(HOURS).fill(0);
  for (const m of mods) {
    if (m.type === "add_storage" && (m.dispatch === "schedule" || m.dispatch === "arbitrage")) {
      const s = m.dispatch === "schedule" ? scheduleOf(m) : arbitrageOf(m, y);
      s.kw.forEach((v, h) => {
        kw[h] = kw[h]! + v;
        soc_kwh[h] = soc_kwh[h]! + s.soc[h]!;
      });
      continue;
    }
    // A capture store (#1846) has nothing to capture where the fixture curtails no added PV: it neither charges nor discharges.
    if (m.type !== "add_storage" || m.dispatch === "capture") continue;
    const full = m.power_kw * m.duration_h * m.round_trip_efficiency;
    for (let h = 0; h < HOURS; h++) {
      const k = h % 24;
      kw[h] = kw[h]! + (k < 12 ? (m.power_kw * m.duration_h) / 12 : -full / 12);
      // The state of charge from the hour of the day, not a running sum, so floating point never takes it past full or below empty.
      soc_kwh[h] = soc_kwh[h]! + (full * (k < 12 ? k + 1 : 23 - k)) / 12;
    }
  }
  return { kw, soc_kwh };
}

/**
 * A schedule store's flow from the grid and state of charge in each hour (#1968), by d3_added_storage.schedule's stated rule: the plan over its largest
 * magnitude times the power, a charge kept at the efficiency up to the capacity, a discharge no more than the store holds, the year twice from empty and the
 * second kept; and the target energy the state of charge refused, in kWh. The rule restated on the fixture's year, never the engine itself.
 */
function scheduleOf(m: Modification & { type: "add_storage" }) {
  const plan = m.schedule_kw ?? [];
  const top = Math.max(0, ...plan.map(Math.abs));
  const target = Array.from({ length: HOURS }, (_, h) => (top > 0 ? ((plan[h] ?? 0) / top) * m.power_kw : 0));
  const { kw, soc } = followOf(m, target);
  const clipped = target.reduce((s, t, h) => s + Math.abs(t) - Math.abs(kw[h]!), 0);
  return { kw, soc, clipped };
}

/**
 * A store following a target flow, as d3_added_storage.follow: a charge kept at the efficiency up to the capacity and at most `up[h]`, a discharge no more
 * than the store holds and at most `down[h]`, the year twice from empty and the second kept; and the hours a room, not the state of charge, cut.
 */
function followOf(m: Modification & { type: "add_storage" }, target: number[], up?: number[], down?: number[]) {
  const capacity = m.power_kw * m.duration_h;
  const kw = new Array<number>(HOURS).fill(0);
  const soc = new Array<number>(HOURS).fill(0);
  const cut = new Array<boolean>(HOURS).fill(false);
  let stored = 0;
  for (let pass = 0; pass < 2; pass++)
    target.forEach((t, h) => {
      const want = t > 0 ? Math.min(t, (capacity - stored) / m.round_trip_efficiency) : -Math.min(-t, stored);
      const room = want > 0 ? (up?.[h] ?? Infinity) : (down?.[h] ?? Infinity);
      cut[h] = Math.abs(want) > room;
      const flow = Math.sign(want) * Math.min(Math.abs(want), room);
      stored = Math.min(capacity, Math.max(0, stored + (flow > 0 ? m.round_trip_efficiency * flow : flow)));
      kw[h] = flow;
      soc[h] = stored;
    });
  return { kw, soc, cut };
}

/** The stand-in's area price (#2102), invented: one day's shape, cheap at midday and dear in the evening, every day of the year, in yen per kWh. */
const AREA_DAY = [10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10, 2, 1, 2, 10, 10, 10, 10, 30, 40, 30, 10, 10, 10];
const AREA_PRICE = Array.from({ length: HOURS }, (_, h) => AREA_DAY[h % 24]!);

/**
 * An arbitrage store's flow and state of charge (#2048), by d3_added_storage.arbitrage's stated rule on the fixture's year: each day's `ceil(duration_h)`
 * cheapest hours of the price curve paired with its dearest, a pair kept while the efficiency times the dearer is above the cheaper, at the power, then
 * followed within the state of charge and the stand-in margin (the year's own highest net flow) both ways; and its revenue, the same with no margin, and the
 * hours the margin cut. The rule restated, never the engine itself.
 */
function arbitrageOf(m: Modification & { type: "add_storage" }, y: Year) {
  const price = m.price_yen_per_kwh ?? AREA_PRICE;
  const pairs = Math.min(Math.ceil(m.duration_h), 12);
  const target = new Array<number>(HOURS).fill(0);
  for (let d = 0; d < HOURS / 24; d++) {
    const hours = Array.from({ length: 24 }, (_, k) => d * 24 + k).sort(
      (a, b) => (price[a] ?? 0) - (price[b] ?? 0) || a - b,
    );
    for (let i = 0; i < pairs; i++) {
      const cheap = hours[i]!;
      const dear = hours[23 - i]!;
      if (m.round_trip_efficiency * (price[dear] ?? 0) <= (price[cheap] ?? 0)) break;
      target[cheap] = m.power_kw;
      target[dear] = -m.power_kw;
    }
  }
  const limit = Math.max(...y.net) * 1000;
  const up = Array.from(y.net, (v) => Math.max(0, limit - v * 1000));
  const down = Array.from(y.net, (v) => Math.max(0, v * 1000 + limit));
  const kept = followOf(m, target, up, down);
  const free = followOf(m, target);
  const earned = (kw: number[]) => kw.reduce((s, v, h) => s - (price[h] ?? 0) * v, 0);
  const revenue = earned(kept.kw);
  const unconstrained = earned(free.kw);
  return { ...kept, revenue, unconstrained, limited: kept.cut.filter(Boolean).length };
}

/**
 * An added load's firm size at each unit's year (#2034): the unit's own load headroom in its lowest hour (`headroomOf`), in kW within the size bound, set
 * once the years are made. A year without load headroom has none here, and its firm size is 0.
 */
const LOAD_FIRM_KW = new WeakMap<Year, number>();

/** One modification's KPIs with the names its modification type documents (D1 to D3), on synthetic values from the fixture's own series. */
function scenarioKpisOf(m: Modification, y: Year): ScenarioKpiRow[] {
  const row = (kpi: string, value: number) => ({ station_id: m.station_id, kpi, value });
  if (m.type === "add_pv") {
    const peak = Math.max(...y.pv) || 1;
    const scenario = Float32Array.from(y.net, (v, h) => v - ((y.pv[h] ?? 0) / peak) * (m.size_kw / 1000));
    // The firm size (#1801) against the stand-in margin mirrored to reverse flow, the year's own highest net flow: d1_added_pv's min((net + limit) / shape)
    // over the hours with PV, in kW. Only the figure: the fixture still curtails no added PV, so its curtailed hours and share (#1840) are 0.
    const limit = Math.max(...y.net);
    const bounds = Array.from(y.pv, (v, h) => (v > 0 ? (((y.net[h] ?? 0) + limit) * 1000 * peak) / v : Infinity));
    return [
      row("added_energy_kwh", (y.pv.reduce((s, v) => s + v, 0) / peak) * m.size_kw),
      row("curtailed_energy_kwh", 0),
      row("curtailed_hours", 0),
      row("curtailed_share", 0),
      row("firm_size_kw", Math.min(Math.max(Math.min(...bounds), 0), SIZE_KW_MAX)),
      row("reverse_flow_hours", countBelow(scenario, 0)),
      row("reverse_flow_hours_base", countBelow(y.net, 0)),
    ];
  }
  if (m.type === "add_load") {
    const curtailed = curtailedOf(m, y);
    const residual = excessOf(m, y).map((v, h) => v - curtailed[h]!);
    const cut = curtailed.reduce((s, v) => s + v, 0) * 1000;
    const added = m.size_kw * HOURS;
    // A flexible load is curtailed where it would pass the stand-in margin, up to its non-firm share, so at the default share it adds no overload. That
    // margin is the year's own highest net flow, so any load needs a non-firm share of 1. The firm size is the unit's own load headroom at its lowest
    // hour (`LOAD_FIRM_KW`, #2034), so an area's firm sizes span a range; 0 where the unit has no load headroom.
    return [
      row("added_energy_kwh", added),
      row("firm_size_kw", LOAD_FIRM_KW.get(y) ?? 0),
      row("non_firm_share_needed", m.size_kw > 0 ? 1 : 0),
      row("overload_energy_kwh", residual.reduce((s, v) => s + v, 0) * 1000),
      row("overload_energy_kwh_base", 0),
      row("overload_hours", residual.filter((v) => v > 0).length),
      row("overload_hours_base", 0),
      ...(m.connection === "flexible"
        ? [
            row("load_curtailed_hours", curtailed.filter((v) => v > 0).length),
            row(LOAD_CURTAILED, cut),
            row("load_curtailed_share", added > 0 ? cut / added : 0),
          ]
        : []),
    ];
  }
  // A schedule store (#1968) follows its plan within its state of charge: its energy and what the state refused come from that rule.
  if (m.dispatch === "schedule") {
    const s = scheduleOf(m);
    return [
      row(
        "charged_energy_kwh",
        s.kw.reduce((sum, v) => sum + Math.max(v, 0), 0),
      ),
      row("curtailed_energy_kwh", 0),
      row(
        "discharged_energy_kwh",
        s.kw.reduce((sum, v) => sum + Math.max(-v, 0), 0),
      ),
      row("reverse_flow_hours", countBelow(y.net, 0)),
      row("reverse_flow_hours_base", countBelow(y.net, 0)),
      row("schedule_clipped_energy_kwh", s.clipped),
    ];
  }
  // An arbitrage store (#2048) trades its price curve within its state of charge and the stand-in margin: its energy and revenue come from that rule.
  if (m.dispatch === "arbitrage") {
    const a = arbitrageOf(m, y);
    return [
      row("arbitrage_hours_limited", a.limited),
      row("arbitrage_revenue_lost_to_margin_yen", a.unconstrained - a.revenue),
      row("arbitrage_revenue_unconstrained_yen", a.unconstrained),
      row("arbitrage_revenue_yen", a.revenue),
      row(
        "charged_energy_kwh",
        a.kw.reduce((sum, v) => sum + Math.max(v, 0), 0),
      ),
      row("curtailed_energy_kwh", 0),
      row(
        "discharged_energy_kwh",
        a.kw.reduce((sum, v) => sum + Math.max(-v, 0), 0),
      ),
      row("reverse_flow_hours", countBelow(y.net, 0)),
      row("reverse_flow_hours_base", countBelow(y.net, 0)),
    ];
  }
  // A capture store (#1846) charges only from curtailed PV, none from the grid; the fixture curtails no added PV, so it captures and discharges nothing.
  const capture = m.dispatch === "capture";
  const charged = capture ? 0 : m.power_kw * m.duration_h * 365;
  return [
    ...(capture ? [row("captured_energy_kwh", 0), row("captured_share", 0)] : []),
    row("charged_energy_kwh", charged),
    row("curtailed_energy_kwh", 0),
    row("discharged_energy_kwh", charged * m.round_trip_efficiency),
    row("reverse_flow_hours", countBelow(y.net, -m.power_kw / 1000)),
    row("reverse_flow_hours_base", countBelow(y.net, 0)),
  ];
}

/**
 * A spec's KPI rows as the engine names them (pddt_scenarios.engine): a run of one part as that part's rows, as before; a combined project (#1493) as the
 * scenario's flow KPIs on the year its parts leave (storage moves no flow here), the summed curtailed energy, and each part's own as `<position>.<type>.<kpi>`.
 * A spec over several stations, which only the fixture's paging tests write, stays one set of rows per modification at its own station.
 */
function specKpisOf(mods: Modification[], yearOf: (station: string) => Year): ScenarioKpiRow[] {
  // Each station on its own, with its own parts in their order, as pddt_scenarios.job.station_spec runs a spec of several (#1940).
  return [...new Set(mods.map((m) => m.station_id))].flatMap((s) => {
    const here = mods.filter((m) => m.station_id === s);
    return [
      ...runKpisOf(here, yearOf),
      ...sweepKpisOf(here, yearOf),
      ...oneAtATimeKpisOf(here, yearOf),
      ...hintKpisOf(here, yearOf),
    ];
  });
}

/** The constraint KPIs a multi-site screening is ordered by, as the contract's ScenarioScreenKpi lists them. */
const SCREEN_KPIS: ScenarioScreenKpi[] = [
  "overload_hours",
  "overload_energy_kwh",
  "reverse_flow_hours",
  "curtailed_energy_kwh",
];

/** The first part's own firm size at a station (scenario_export.first_firm_size, #2022): its `0.<type>.firm_size_kw`, the bare name in a run of one part. */
function firstFirmSize(rows: ScenarioKpiRow[], key: string): number | null {
  const here = rows.filter((r) => r.station_id === key);
  const own = here.find((r) => /^0\.[a-z_]+\.firm_size_kw$/.test(r.kpi));
  if (own) return own.kpi.startsWith("0.add_storage.") ? null : own.value;
  if (here.some((r) => /^[1-9]\d*\.[a-z_]+\./.test(r.kpi))) return null;
  return here.find((r) => r.kpi === "firm_size_kw")?.value ?? null;
}

/**
 * A multi-site screening's stations as dt/api/scenario_export.screened orders them (#1940): counted substations first by `order`'s scenario value, or by the
 * first part's firm size the largest first (#2022), one without it after them, ties by key; then those not counted, by key. The data side ranks; the page
 * never does.
 */
/**
 * The curve that priced a station's first arbitrage store (scenario_export.price_curve, #2102): uploaded when the spec or the store carries one; else the
 * area's JEPX price, where the fixture's invented AREA_C stands for an area JEPX does not price (as OKINAWA), so its stations have no market price.
 */
function priceCurveOf(spec: ScenarioSpec, key: string, area: string | undefined) {
  const store = (spec.modifications ?? []).find(
    (m) => m.station_id === key && m.type === "add_storage" && m.dispatch === "arbitrage",
  );
  const none = { price_curve: null, price_area: null, fiscal_year: null };
  if (!store) return none;
  if (spec.price_yen_per_kwh || (store.type === "add_storage" && store.price_yen_per_kwh))
    return { ...none, price_curve: "uploaded" as const };
  if (area === undefined || area === "AREA_C") return { ...none, price_curve: "no_market_price_area" as const };
  return { price_curve: "jepx" as const, price_area: area.toLowerCase(), fiscal_year: spec.base_case.weather_year };
}

function screenedOf(rows: ScenarioKpiRow[], units: Unit[], order: ScenarioScreenOrder, spec: ScenarioSpec) {
  const byKey = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);
  const stations = [...new Set(rows.map((r) => r.station_id))].sort(byKey).map((key) => {
    const u = units.find((x) => x.key === key);
    const counted = u?.rankingEligible ?? false;
    const paired = new Map(compareRows(rows, key).map((c) => [c.kpi as string, c]));
    const kpis = Object.fromEntries(
      SCREEN_KPIS.map((k) => {
        const base = paired.get(k)?.base ?? null;
        const scenario = paired.get(k)?.scenario ?? null;
        return [k, { base, scenario, change: base === null || scenario === null ? null : scenario - base }];
      }),
    ) as ScenarioRunStations["stations"][number]["kpis"];
    const firm_size_kw = firstFirmSize(rows, key);
    // The stand-in serves no arbitrage revenue (#2073): null, as for a run without an arbitrage store.
    const revenue = { arbitrage_revenue_yen: null, arbitrage_revenue_lost_to_margin_yen: null };
    return {
      station_id: key,
      counted,
      reason: counted ? null : (u?.flagReason ?? null),
      kpis,
      firm_size_kw,
      ...revenue,
      ...priceCurveOf(spec, key, u?.area),
    };
  });
  const place = (s: (typeof stations)[number]) => {
    const firm = order === "firm_size_kw" || order === "arbitrage_revenue_yen";
    const v = s.counted
      ? order === "firm_size_kw"
        ? s.firm_size_kw
        : order === "arbitrage_revenue_yen"
          ? s.arbitrage_revenue_yen
          : s.kpis[order].scenario
      : null;
    return [s.counted ? 0 : 1, v === null ? 1 : 0, firm ? -(v ?? 0) : (v ?? 0)] as const;
  };
  return stations.sort((a, b) => {
    const [x, y] = [place(a), place(b)];
    return x[0] - y[0] || x[1] - y[1] || x[2] - y[2] || byKey(a.station_id, b.station_id);
  });
}

/** A station's net flow in MW with the parts at it: added load raises it flat, added PV lowers it by the shape of PV; storage moves no flow here. */
const netWith = (mods: Modification[], y: Year) => {
  const pvPeak = Math.max(...y.pv) || 1;
  return Float32Array.from(y.net, (v, h) =>
    mods.reduce(
      (s, m) =>
        m.type === "add_load"
          ? s + m.size_kw / 1000
          : m.type === "add_pv"
            ? s - ((y.pv[h] ?? 0) / pvPeak) * (m.size_kw / 1000)
            : s,
      v,
    ),
  );
};

/**
 * The storage sizing hint's rows as pddt_scenarios.sizing names them, `storage_hint.<kpi>`, on synthetic values from the fixture's own year: the excess over
 * the year's own highest net flow (the stand-in margin `runKpisOf` reads overloads against), its highest hour as the power and its largest day as the
 * energy, at the API's default efficiency. A year with no hour under that line (a flat load larger than the year's swing from its lowest net flow to its highest) has the shortfall row instead.
 * The rule itself lives in Python alone; a spec over several stations, only the paging tests', has no hint.
 */
function hintKpisOf(mods: Modification[], yearOf: (station: string) => Year): ScenarioKpiRow[] {
  const station_id = mods[0]?.station_id;
  if (!station_id || mods.some((m) => m.station_id !== station_id)) return [];
  const y = yearOf(station_id);
  const peak = Math.max(...y.net);
  const excess = Array.from(netWith(mods, y), (v) => Math.max(0, v - peak) * 1000);
  const row = (kpi: string, value: number) => ({ station_id, kpi: `storage_hint.${kpi}`, value });
  const efficiency = row("round_trip_efficiency", BOUNDS.add_storage.round_trip_efficiency.default);
  if (excess.every((v) => v > 0))
    return [
      efficiency,
      row(
        "recharge_short_kwh",
        excess.reduce((s, v) => s + v, 0),
      ),
    ];
  let day = 0;
  for (let h = 0; h < excess.length; h += 24)
    day = Math.max(
      day,
      excess.slice(h, h + 24).reduce((s, v) => s + v, 0),
    );
  return [efficiency, row("power_kw", Math.max(...excess)), row("energy_kwh", day)];
}

/** A modification at `factor` times its size (a store's power; its hours at full power stay). */
const scaled = (m: Modification, factor: number): Modification =>
  m.type === "add_storage" ? { ...m, power_kw: m.power_kw * factor } : { ...m, size_kw: m.size_kw * factor };

/**
 * The sensitivity curve's rows as pddt_scenarios.engine.sweep names them, `sweep.<percent>.<kpi>`: the spec run again with every part scaled, keeping the
 * scenario KPIs of `SWEEP_KPIS` it gives. A step over the API's size bound is left out; a spec over several stations, only the paging tests', has none.
 */
function sweepKpisOf(mods: Modification[], yearOf: (station: string) => Year): ScenarioKpiRow[] {
  const station_id = mods[0]?.station_id;
  if (!station_id || mods.some((m) => m.station_id !== station_id)) return [];
  const bound = (m: Modification) => (m.type === "add_storage" ? m.power_kw : m.size_kw) <= SIZE_KW_MAX;
  const kept = new Set<string>([...SWEEP_KPIS, LOAD_CURTAILED]);
  return SWEEP_PERCENT.flatMap((p) => {
    const at = mods.map((m) => scaled(m, p / 100));
    if (!at.every(bound)) return [];
    return runKpisOf(at, yearOf)
      .filter((r) => kept.has(r.kpi))
      .map((r) => ({ ...r, kpi: `sweep.${p}.${r.kpi}` }));
  });
}

/** The efficiencies of the efficiency sensitivity in percent, as pddt_scenarios.engine.EFFICIENCY_PERCENT. */
const EFFICIENCY_PERCENT = [80, 85, 90, 95, 100] as const;

/** The one-at-a-time inputs as pddt_scenarios.engine.ONE_AT_A_TIME declares them: each one's prefix, its points, and a part at a point (itself when unmoved). */
const ONE_AT_A_TIME: [string, readonly (number | string)[], (m: Modification, p: number) => Modification][] = [
  [
    "efficiency",
    EFFICIENCY_PERCENT,
    (m, p) => (m.type === "add_storage" ? { ...m, round_trip_efficiency: p / 100 } : m),
  ],
  ["duration", [50, 150], (m, p) => (m.type === "add_storage" ? { ...m, duration_h: (m.duration_h * p) / 100 } : m)],
  [
    "profile",
    ["other"],
    // A custom profile has no other (pddt_scenarios.engine._profile): the part is not moved, so it gives no row.
    (m) =>
      m.type === "add_load" && m.profile !== "custom"
        ? { ...m, profile: m.profile === "demand" ? "flat" : "demand" }
        : m,
  ],
  [
    "non_firm",
    [50, 100],
    (m, p) => (m.type === "add_load" && m.connection === "flexible" ? { ...m, non_firm_share: p / 100 } : m),
  ],
];

/**
 * The one-at-a-time sensitivity's rows as pddt_scenarios.engine.one_at_a_time names them, `<prefix>.<point>.<kpi>`: the spec run again with one input moved,
 * keeping the scenario KPIs of `SWEEP_KPIS`. A point that moves no part (the one entered, or an input without a part) is skipped, and one past the API's
 * duration bound is left out. A spec over several stations (only the paging tests') has none.
 */
function oneAtATimeKpisOf(mods: Modification[], yearOf: (station: string) => Year): ScenarioKpiRow[] {
  const station_id = mods[0]?.station_id;
  if (!station_id || mods.some((m) => m.station_id !== station_id)) return [];
  const kept = new Set<string>([...SWEEP_KPIS, LOAD_CURTAILED]);
  const share = (m: Modification) => (m.type === "add_load" ? (m.non_firm_share ?? 1) : null);
  return ONE_AT_A_TIME.flatMap(([prefix, points, vary]) =>
    points.flatMap((p) => {
      const at = mods.map((m) => vary(m, Number(p)));
      const moved = at.some(
        (m, i) =>
          JSON.stringify({ ...m, non_firm_share: share(m) }) !==
          JSON.stringify({ ...mods[i]!, non_firm_share: share(mods[i]!) }),
      );
      if (!moved || at.some((m) => m.type === "add_storage" && m.duration_h > BOUNDS.add_storage.duration_h.maximum))
        return [];
      return runKpisOf(at, yearOf)
        .filter((r) => kept.has(r.kpi))
        .map((r) => ({ ...r, kpi: `${prefix}.${p}.${r.kpi}` }));
    }),
  );
}

function runKpisOf(mods: Modification[], yearOf: (station: string) => Year): ScenarioKpiRow[] {
  const station_id = mods[0]?.station_id ?? "";
  if (mods.length < 2 || mods.some((m) => m.station_id !== station_id))
    return mods.flatMap((m) => scenarioKpisOf(m, yearOf(m.station_id)));
  const y = yearOf(station_id);
  const peak = Math.max(...y.net);
  const net = netWith(mods, y);
  const excess = Array.from(net, (v) => Math.max(0, v - peak));
  const own = mods.flatMap((m, i) => scenarioKpisOf(m, y).map((r) => ({ ...r, kpi: `${i}.${m.type}.${r.kpi}` })));
  const row = (kpi: string, value: number) => ({ station_id, kpi, value });
  // The flexible loads' curtailed energy summed, only when there is one, as pddt_scenarios.engine sums it.
  const flexible = own.filter((r) => r.kpi.endsWith(`.add_load.${LOAD_CURTAILED}`));
  // With storage, each added PV's and added load's storage-backed firm size (#1809), after its firm size: a stand-in, the firm size plus the stores' summed
  // power, capped at the size bound. The rule (pddt_scenarios.sizing.storage_backed_firm_size) lives in Python alone.
  const power = mods.reduce((s, m) => s + (m.type === "add_storage" ? m.power_kw : 0), 0);
  const backed = mods.some((m) => m.type === "add_storage")
    ? own.filter((r) => /^\d+\.add_(pv|load)\.firm_size_kw$/.test(r.kpi))
    : [];
  own.push(
    ...backed.map((r) => ({
      ...r,
      kpi: r.kpi.replace(/firm_size_kw$/, STORAGE_BACKED),
      value: Math.min(r.value + power, SIZE_KW_MAX),
    })),
  );
  return [
    ...(flexible.length > 0
      ? [
          row(
            LOAD_CURTAILED,
            flexible.reduce((s, r) => s + r.value, 0),
          ),
        ]
      : []),
    row("curtailed_energy_kwh", 0),
    row("overload_energy_kwh", excess.reduce((s, v) => s + v, 0) * 1000),
    row("overload_energy_kwh_base", 0),
    row("overload_hours", excess.filter((v) => v > 0).length),
    row("overload_hours_base", 0),
    row("reverse_flow_hours", countBelow(net, 0)),
    row("reverse_flow_hours_base", countBelow(y.net, 0)),
    ...own,
  ];
}

/** `openingAgreed` plays a build whose opening rule is agreed (a development-build switch, `?opening=agreed`); the default is the placeholder case. */
/** The most stations one fixture file holds: small enough that the over-the-limit state can be reached with the fixture's few stations. */
export const FIXTURE_EXPORT_LIMIT = 40;

/** Where the fixture keeps its scenario runs across a reload, as the database keeps them: a development build passes the tab's sessionStorage. */
export type RunKeeper = Pick<Storage, "getItem" | "setItem">;
const KEPT_RUNS = "pgdt-fixture-scenario-runs";
/** A succeeded run of a colleague in the member's organisation (#2091): opened from its address, never in the member's list, never renamed by them. */
export const FIXTURE_COLLEAGUE_RUN_ID = "00000000-0000-4000-8000-c011ea90e000";
/** The fixture's page of a member's runs: two, so a page of the list follows its token. */
const RUNS_PAGE = 2;
/** The fixture's builds a run can be screened on (#1742): the newest sealed one, whose date `getBuild` serves, and an earlier one. Synthetic ids, never served. */
const BUILDS = {
  current: { id: "fixture-build-2", on: "2026-10-20" },
  earlier: { id: "fixture-build-1", on: "2026-09-15" },
};

/**
 * `refreshed` plays a newer build sealed since the runs kept were screened (a development-build switch, `?scenarioBase=refreshed`): every run stored before
 * this load is marked as screened on the earlier build.
 */
export function createFixtureData(
  audience: Audience = "member",
  openingAgreed = false,
  kept?: RunKeeper,
  refreshed = false,
  build: FixtureBuild = FIXTURE_BUILD,
): GridData {
  // The run id is the internal build's: a member response carries no run id, estimate version or build id (rulings of 2026-10-23, kept by decision 0038).
  const idOf = (): { runId?: string } => (audience === "internal" ? { runId: build.runId } : {});
  const units = makeUnits();
  // A unit with negative total demand gets an extreme series, so any leak of it into a ranking or an aggregate would show.
  const years = units.map((u, i) => seriesOf(i, u.hasSeries && !u.reverseHeadroomEligible, build.seed));
  years.forEach((y, i) => {
    const lowest = headroomOf(units[i]!, y.net, "load")?.lowest.value;
    if (lowest !== undefined) LOAD_FIRM_KW.set(y, Math.min(Math.round(lowest * 1000), SIZE_KW_MAX));
  });
  const total = new Float64Array(HOURS);
  units.forEach((u, i) => {
    if (!u.rankingEligible) return;
    const net = years[i]!.net;
    for (let h = 0; h < HOURS; h++) total[h] = (total[h] ?? 0) + (net[h] ?? 0);
  });
  // The stations a station export scope holds, in register order.
  const exportRows = (s: StationExportScope): Unit[] =>
    s.scope === "list"
      ? decodeUnits(s.units).flatMap((i) => (units[i] ? [units[i]!] : []))
      : units.filter((u) => (s.scope === "area" ? u.area === s.area : u.key === s.key));
  let hour = 0;
  for (let h = 1; h < HOURS; h++) if ((total[h] ?? 0) < (total[hour] ?? 0)) hour = h;
  const share = (area: string) => {
    const mine = units.map((u, i) => [u, i] as const).filter(([u]) => u.area === area && u.rankingEligible);
    return mine.filter(([, i]) => (years[i]!.net[hour] ?? 0) < 0).length / mine.length;
  };
  const marginPp = 2;
  const shares = AREAS.map((a) => ({ area: a, shareBelowZero: share(a) }));
  const lead = Math.max(...shares.map((s) => s.shareBelowZero));
  const within = shares.filter((s) => lead - s.shareBelowZero <= marginPp / 100);
  const lowest = units
    .map((u, i) => [u, i] as const)
    .filter(([u]) => u.area === within[0]!.area && u.rankingEligible)
    .reduce((best, cur) => ((years[cur[1]]!.net[hour] ?? 0) < (years[best[1]]!.net[hour] ?? 0) ? cur : best));
  const opening: Opening = {
    areas: within,
    marginPp,
    station: { unitKey: lowest[0].key, net: years[lowest[1]]!.net[hour] ?? 0, hour },
    hour: { hour, labelKey: "opening.hourLabel" },
    agreed: openingAgreed,
    ...idOf(),
    asOf: "2024-04-01",
  };
  // One unit has no outline, as 85 of the 5,968 register stations have none in the real data: its feature is a Point at its register coordinates. One more has
  // neither outline nor coordinates (2 in the real data): its feature has null geometry and nothing is drawn.
  const serviceAreas: ServiceAreas = {
    type: "FeatureCollection",
    features: units.map((u, i) => ({
      type: "Feature" as const,
      id: i,
      properties: { i },
      geometry: !u.centre
        ? null
        : u.key === NO_OUTLINE
          ? ({ type: "Point", coordinates: u.centre } as GeoJSON.Point)
          : square(u.centre, 0.14),
    })),
  };
  const bundle: Bundle = {
    audience,
    headroomKinds: ["reverse", "load"],
    units,
    areas: [...AREAS],
    areaNames: AREA_NAMES,
    serviceAreasHref: "/v1/service-areas/fixture1234",
    opening,
    exportLimits: { series: 300, list: FIXTURE_EXPORT_LIMIT },
    seriesExportableByArea: Object.fromEntries(
      AREAS.map((a) => [a, units.filter((u) => u.area === a && u.hasSeries).length]),
    ),
    legendScale: cap95(
      Float32Array.from(units.flatMap((u, i) => (u.rankingEligible ? Array.from(years[i]!.net) : []))),
    ),
    year: build.year,
  };
  // The dataset catalogue and its files, made once from the units and series above when first asked.
  let sets: ReturnType<typeof fixtureDatasets> | undefined;
  const datasets = () =>
    (sets ??= fixtureDatasets(units, years, (u, i) =>
      (["reverse", "load"] as const).flatMap((kind) => {
        const h = headroomOf(u, years[i]!.net, kind);
        return h ? [{ kind, value: Math.round(h.reached90 * 1e4) / 1e4 }] : [];
      }),
    ));
  const index = new Map(units.map((u, i) => [u.key, i] as const));
  const at = (key: string) => {
    const i = index.get(key);
    if (i === undefined) throw new Error(`unknown unit ${key}`);
    return i;
  };
  // The organisation's scenario runs, as the write route keeps them: a second submit of the same spec answers its open run, or its succeeded one on the
  // newest build (#1742). `build` is the build the run was screened on; a run kept before it has none.
  type Kept = {
    run: Omit<
      ScenarioRun,
      "modifications" | "base_case" | "display_name" | "base_case_current" | "base_built_on" | "own"
    >;
    spec: ScenarioSpec;
    polls: number;
    name?: string | null;
    build?: string;
  };
  const runs = new Map<string, Kept>(JSON.parse(kept?.getItem(KEPT_RUNS) ?? "[]") as [string, Kept][]);
  const keep = () => kept?.setItem(KEPT_RUNS, JSON.stringify([...runs]));
  // Each run's KPI rows, made at its first page read and held in memory alone, never in the keeper.
  const kpisOf = new Map<string, ScenarioKpiRow[]>();
  if (refreshed) {
    for (const r of runs.values()) r.build = BUILDS.earlier.id;
    keep();
  }
  const builtOn = (build: string | undefined) => Object.values(BUILDS).find((b) => b.id === build)?.on ?? null;
  const runOf = (id: string) => {
    const r = runs.get(id) ?? colleagues.get(id);
    if (!r) throw new ApiError(404, { code: "not_found", message: "Not found" });
    return r;
  };
  // A run as the status route and the list both answer it: its status and the project as it was entered (#1726).
  const answerOf = (r: Kept): ScenarioRun => ({
    ...r.run,
    // As submitted: the API's answer leaves an added load's default share unwritten too, which the generated type marks required (ScenarioSpec).
    // A run with one price curve (#2118) lists its stores as sent, without it.
    modifications: (r.spec.price_yen_per_kwh
      ? (r.spec.modifications ?? []).map((m) =>
          m.type === "add_storage" && m.dispatch === "arbitrage" ? { ...m, price_yen_per_kwh: undefined } : m,
        )
      : (r.spec.modifications ?? [])) as ScenarioRun["modifications"],
    base_case: r.spec.base_case ?? null,
    display_name: r.name ?? null,
    base_case_current: r.build === undefined ? null : r.build === BUILDS.current.id,
    base_built_on: builtOn(r.build),
    own: !colleagues.has(r.run.run_id),
  });
  // A synthetic model name, never a registered one; the weather year is the one the fixture's series start in, as a published build's FY.
  const baseCase = {
    model_name: "fixture-estimate",
    alias: "champion" as const,
    weather_year: new Date(opening.asOf).getUTCFullYear(),
  };
  // The colleague's run, at the first station with a load headroom value: the organisation's, read by its address alone and held apart from the list.
  const colleagueAt = units.find((u, i) => headroomOf(u, years[i]!.net, "load"))?.key ?? units[0]!.key;
  const colleagues = new Map<string, Kept>([
    [
      FIXTURE_COLLEAGUE_RUN_ID,
      {
        run: {
          run_id: FIXTURE_COLLEAGUE_RUN_ID,
          status: "succeeded",
          spec_hash: hashOf(`colleague ${colleagueAt}`),
          created_at: "2026-12-20T00:00:00.000Z",
          updated_at: "2026-12-20T00:00:00.000Z",
        },
        spec: {
          base_case: baseCase,
          modifications: [
            { type: "add_load", station_id: colleagueAt, size_kw: 3000, profile: "flat", connection: "firm" },
          ],
        },
        polls: 0,
        build: BUILDS.current.id,
      },
    ],
  ]);
  // The run's own hourly delta at a station it names, in kW, from the fixture's series as `runKpisOf` reads them (storage moves no flow here), and the
  // margin the fixture's engine reads it against. A station the run does not name is the route's 404.
  const hourlyAt = async (id: string, key: string) => {
    const r = runOf(id);
    if (r.run.status !== "succeeded")
      throw new ApiError(409, { code: "not_ready", message: "not ready", status: r.run.status });
    const mods = (r.spec.modifications ?? []).filter((m) => m.station_id === key);
    if (mods.length === 0) throw new ApiError(404, { code: "not_found", message: "Not found" });
    const y = years[at(key)]!;
    const [demandPeak, pvPeak] = [Math.max(...y.gross) || 1, Math.max(...y.pv) || 1];
    const demand_kw = Array.from(y.gross, (v) =>
      mods.reduce(
        (s, m) => s + (m.type !== "add_load" ? 0 : m.profile === "demand" ? (v / demandPeak) * m.size_kw : m.size_kw),
        0,
      ),
    );
    const pv_kw = Array.from(y.pv, (v) =>
      mods.reduce((s, m) => s + (m.type === "add_pv" ? (v / pvPeak) * m.size_kw : 0), 0),
    );
    const curtailed = curtailedAt(mods, y);
    return {
      run_id: id,
      spec_hash: r.run.spec_hash,
      station_id: key,
      net_flow_kw: demand_kw.map((d, h) => d - pv_kw[h]!),
      demand_kw,
      pv_kw,
      pv_curtailed_kw: curtailed.pv,
      load_curtailed_kw: curtailed.load,
      operating_margin: FIXTURE_OPERATING_MARGIN,
    };
  };
  return {
    getScenarioBaseCase: async () => baseCase,
    submitScenario: async (spec) => {
      // The API refuses an order of parts its spec refuses (spec.py), and so does the fixture.
      if (orderProblems(spec.modifications ?? []).length > 0)
        throw new ApiError(422, { code: "invalid", message: "the order of the modifications is refused" });
      // The run's one price curve (#2118) is traded by every arbitrage store that carries none of its own, as engine.run gives it them.
      const shared = spec.price_yen_per_kwh;
      const traded = (spec.modifications ?? []).map((m) =>
        shared && m.type === "add_storage" && m.dispatch === "arbitrage" && !m.price_yen_per_kwh
          ? { ...m, price_yen_per_kwh: shared }
          : m,
      );
      // A refused custom profile (#1911): the API's problem, one pointer per refused hour, `""` for a length not the weather year's, at most 20.
      const shapes = shapeErrors(traded, spec.base_case?.weather_year ?? baseCase.weather_year);
      if (shapes.length > 0)
        throw new ApiError(422, {
          code: "invalid",
          message: "the body is not a valid scenario spec",
          type: "about:blank",
          title: "Unprocessable Content",
          status: 422,
          errors: shapes.slice(0, PROBLEMS_MAX),
        });
      const spec_hash = hashOf(JSON.stringify(spec));
      const old = [...runs.values()].find(
        (r) =>
          r.run.spec_hash === spec_hash &&
          (r.run.status === "queued" ||
            r.run.status === "running" ||
            (r.run.status === "succeeded" && r.build === BUILDS.current.id)),
      );
      if (old) return { run_id: old.run.run_id, status: old.run.status as ScenarioRunAccepted["status"], spec_hash };
      const run_id = `00000000-0000-4000-8000-${String(runs.size + 1).padStart(12, "0")}`;
      // A synthetic time, a minute later for each run, so the list's order is the order of submission.
      const at = new Date(Date.UTC(2026, 11, 21, 0, runs.size)).toISOString();
      runs.set(run_id, {
        run: { run_id, status: "queued", spec_hash, created_at: at, updated_at: at },
        spec: shared ? { ...spec, modifications: traded } : spec,
        polls: 0,
        build: BUILDS.current.id, // the engine records it at plan; the fixture at once
      });
      keep();
      return { run_id, status: "queued", spec_hash };
    },
    // Each read of the status moves a run one step on, queued to running to succeeded, so a page sees every state; a cancelled run stays cancelled.
    getScenarioRun: async (id) => {
      const r = runOf(id);
      const next = r.run.status === "queued" ? "running" : "succeeded";
      if (r.polls++ > 0 && (r.run.status === "queued" || r.run.status === "running"))
        r.run = { ...r.run, status: next };
      keep();
      return answerOf(r);
    },
    // The member's runs, newest first, RUNS_PAGE a page; the token is the index of the next page's first run.
    listScenarioRuns: async (pageToken) => {
      const all = [...runs.values()].sort((a, b) =>
        a.run.created_at === b.run.created_at
          ? b.run.run_id.localeCompare(a.run.run_id)
          : b.run.created_at.localeCompare(a.run.created_at),
      );
      const from = Number(pageToken ?? 0);
      return {
        runs: all.slice(from, from + RUNS_PAGE).map(answerOf),
        next_page_token: from + RUNS_PAGE < all.length ? String(from + RUNS_PAGE) : null,
      };
    },
    // The rename route's rules (#1727): stripped, empty is null, 80 characters at most, no control character (422), the member's own run (404).
    renameScenarioRun: async (id, displayName) => {
      const r = runOf(id);
      if (colleagues.has(id)) throw new ApiError(404, { code: "not_found", message: "Not found" }); // renamed by its member alone (#1951)
      const name = displayName?.trim() || null;
      // eslint-disable-next-line no-control-regex
      if (name && ([...name].length > 80 || /[\u0000-\u001f\u007f-\u009f]/.test(name)))
        throw new ApiError(422, { code: "invalid", message: "the body is not a valid display name" });
      r.name = name;
      keep();
      return answerOf(r);
    },
    // The cancel route's rules (#2189): the member's own queued or running run is cancelled, a cancelled one answers the same, a colleague's is 403 and
    // an ended one 409 not_cancellable.
    cancelScenarioRun: async (id) => {
      const r = runOf(id);
      if (colleagues.has(id))
        throw new ApiError(403, {
          code: "refused",
          message: "only the member who submitted the run may cancel it",
          refusedBy: "subject",
        });
      if (r.run.status === "succeeded" || r.run.status === "failed")
        throw new ApiError(409, {
          code: "not_cancellable",
          message: "the run has ended: only a queued or running run is cancelled",
        });
      if (r.run.status !== "cancelled") {
        r.run = {
          ...r.run,
          status: "cancelled",
          updated_at: new Date(Date.parse(r.run.created_at) + 1000).toISOString(),
        };
        keep();
      }
      const { run_id, spec_hash, created_at, updated_at } = r.run;
      return { run_id, status: "cancelled", spec_hash, created_at, updated_at };
    },
    // Two rows a page, so a page follows `next`. The values are synthetic, from the fixture's own series: never a real figure.
    getScenarioKpis: async (id, cursor) => {
      const r = runOf(id);
      if (r.run.status !== "succeeded")
        throw new ApiError(409, { code: "not_ready", message: "not ready", status: r.run.status });
      // Ordered by station, then KPI, as the route orders them. Computed once a run, as the engine stores them: a run's spec never changes, and every page
      // computing the sweeps again made reading a run with storage quadratic in its rows.
      const sortKey = (k: ScenarioKpiRow) => `${k.station_id}\u0000${k.kpi}`;
      let rows = kpisOf.get(id);
      if (!rows) {
        rows = specKpisOf(r.spec.modifications ?? [], (s) => years[at(s)]!).sort((a, b) =>
          sortKey(a) < sortKey(b) ? -1 : 1,
        );
        kpisOf.set(id, rows);
      }
      const from = Number(cursor ?? 0);
      const more = from + 2 < rows.length;
      return {
        run_id: id,
        spec_hash: r.run.spec_hash,
        rows: rows.slice(from, from + 2),
        limit: 2,
        truncated: more,
        next: more ? String(from + 2) : null,
      };
    },
    getScenarioHourly: hourlyAt,
    getScenarioStations: async (id, order) => {
      const r = runOf(id);
      if (r.run.status !== "succeeded")
        throw new ApiError(409, { code: "not_ready", message: "not ready", status: r.run.status });
      const rows = specKpisOf(r.spec.modifications ?? [], (s) => years[at(s)]!);
      return { run_id: id, spec_hash: r.run.spec_hash, order, stations: screenedOf(rows, units, order, r.spec) };
    },
    // A stand-in for the data side's hourly file: the title row, the column row, then every hour of each station the run names, in register order; without
    // and with only on the fixture's base case, empty otherwise; the name as the route gives it.
    getScenarioRunHourlyExport: async (id, lang) => {
      const r = runOf(id);
      const day = "2024-04-01";
      const keys = [...new Set((r.spec.modifications ?? []).map((m) => m.station_id))].sort((a, b) => at(a) - at(b));
      const hours = await Promise.all(keys.map((k) => hourlyAt(id, k)));
      const same = sameBaseCase(r.spec.base_case ?? null, baseCase) && answerOf(r).base_case_current !== false;
      const station = (r.spec.modifications?.[0]?.station_id ?? "none").replace(/[^A-Za-z0-9_-]+/g, "_");
      const filename = `pddt_whatif_hourly_${station}_${day}_${r.run.spec_hash.slice(0, 8)}.csv`;
      const title = SERVED_COPY["headroom"]![lang]!["What-if, file, title"]!.replace("{built}", day);
      const eol = String.fromCharCode(13, 10);
      const head =
        "station_key,hour_jst,net_flow_without_project_kw,net_flow_with_project_kw,net_flow_change_kw,demand_change_kw,pv_change_kw,pv_curtailed_kw,load_curtailed_kw,storage_kw,storage_soc_kwh";
      const lines = hours.flatMap((d) => {
        const y = years[at(d.station_id)]!;
        const storage = storageAt(
          (r.spec.modifications ?? []).filter((m) => m.station_id === d.station_id),
          y,
        );
        return d.net_flow_kw.map((change, h) => {
          const without = same ? y.net[h]! * 1000 : null;
          const stamp = `${new Date(Date.UTC(2024, 3, 1, h)).toISOString().slice(0, 19)}+09:00`;
          const cells = [
            without,
            without === null ? null : without + change,
            change,
            d.demand_kw[h]!,
            d.pv_kw[h]!,
            d.pv_curtailed_kw?.[h] ?? null,
            d.load_curtailed_kw?.[h] ?? null,
            storage.kw[h]!,
            storage.soc_kwh[h]!,
          ];
          return [d.station_id, stamp, ...cells.map((v) => (v === null ? "" : String(v)))].join(",");
        });
      });
      return { filename, text: `# ${title}${eol}${head}${eol}${lines.join(eol)}${eol}` };
    },
    // A stand-in for the data side's result file: the title row with the data date, the column row, then each station's compare rows; the name as the route gives it.
    // With `compare` (#1767): the two runs side by side as the route's comparison file, the title and each run's spec row, then compareRuns' and
    // compareRunParts' rows per station (the stand-in leaves out the connection rows); 409 on different base cases, 400 for GeoJSON.
    // With `order` (#1957): the multi-site screening, one row per station in screenedOf's order, the columns of scenario_export.SCREEN_COLUMNS, as CSV
    // or GeoJSON (#2034); 400 with `compare`.
    getScenarioExport: async (id, format, lang, compare, order) => {
      const r = runOf(id);
      const other = compare === undefined ? undefined : runOf(compare);
      for (const x of [r, other])
        if (x && x.run.status !== "succeeded")
          throw new ApiError(409, { code: "not_ready", message: "not ready", status: x.run.status });
      const day = "2024-04-01";
      const rows = specKpisOf(r.spec.modifications ?? [], (s) => years[at(s)]!);
      const stations = [...new Set(rows.map((k) => k.station_id))].sort((a, b) => at(a) - at(b)); // register order
      const station = (r.spec.modifications?.[0]?.station_id ?? "none").replace(/[^A-Za-z0-9_-]+/g, "_");
      const copy = SERVED_COPY["headroom"]![lang]!;
      const title = copy["What-if, file, title"]!.replace("{built}", day);
      const eol = String.fromCharCode(13, 10);
      const cell = (v: string | number | null) => (v === null ? "" : `"${String(v).replace(/"/g, '""')}"`);
      const kind: Record<string, string> = {
        add_load: "What-if, kind, demand",
        add_storage: "What-if, kind, storage",
        add_pv: "What-if, kind, pv",
      };
      if (order !== undefined) {
        if (other) throw new ApiError(400, { code: "bad-request", message: "bad request" });
        const found = screenedOf(rows, units, order, r.spec);
        const counted = found.filter((s) => s.counted).length;
        const reason: Record<string, string> = {
          "series-shared": "memberReason.noOwnSeries",
          "no-covariates": "memberReason.noOwnSeries",
          "negative-demand": "memberReason.negativeDemand",
        };
        const lines = found.map((s, i) => {
          const u = units[at(s.station_id)];
          const note = s.reason !== null && reason[s.reason] ? copy[reason[s.reason]!]! : null;
          const values = SCREEN_KPIS.flatMap((k) => [s.kpis[k].base, s.kpis[k].scenario, s.kpis[k].change]);
          return [
            s.counted ? i + 1 : null,
            s.station_id,
            u?.name ?? null,
            u?.area ?? null,
            s.counted,
            note,
            ...values,
            s.firm_size_kw,
          ];
        });
        const columns = [
          "position",
          "station_key",
          "station_name",
          "area",
          "counted",
          "note",
          ...SCREEN_KPIS.flatMap((k) => [`${k}_without_project`, `${k}_with_project`, `${k}_change`]),
          "firm_size_kw",
        ];
        const firm = order === "firm_size_kw";
        const scope = copy[firm ? "What-if, sites, scope, firm" : "What-if, sites, scope"]!.replace(
          "{counted}",
          String(counted),
        ).replace("{n}", String(found.length));
        const short: Record<ScenarioScreenOrder, string> = {
          overload_hours: "overload_h",
          overload_energy_kwh: "overload_kwh",
          reverse_flow_hours: "reverse_h",
          curtailed_energy_kwh: "curtailed_kwh",
          firm_size_kw: "firm_kw",
          arbitrage_revenue_yen: "revenue_yen",
        };
        const ordered = firm
          ? copy["What-if, file, order, firm"]!
          : copy["What-if, file, order"]!.replace("{kpi}", copy[`What-if, kpi, ${order}`]!);
        const name = `pddt_whatif_screening_${short[order]}_${station}_${day}_${r.run.spec_hash.slice(0, 8)}.${format}`;
        // As GeoJSON (#2034): one Feature per row in the same order, the CSV's columns as properties, a null kept as null.
        if (format === "geojson")
          return {
            filename: name,
            text: JSON.stringify({
              type: "FeatureCollection",
              pgdt: {
                builtOn: day,
                columns,
                title,
                order: ordered,
                scope,
                "sites caveat": copy["What-if, sites, caveat"],
              },
              features: found.map((s, i) => ({
                type: "Feature",
                geometry: units[at(s.station_id)]?.centre
                  ? { type: "Point", coordinates: units[at(s.station_id)]!.centre }
                  : null,
                properties: Object.fromEntries(columns.map((c, j) => [c, lines[i]![j]])),
              })),
            }),
          };
        return {
          filename: name,
          text:
            [
              `# ${title}`,
              `# ${ordered}`,
              `# ${scope}`,
              `# ${copy["What-if, sites, caveat"]!}`,
              columns.join(","),
              ...lines.map((l) => l.map((v) => cell(typeof v === "boolean" ? String(v) : v)).join(",")),
            ].join(eol) + eol,
        };
      }
      if (other) {
        if (format !== "csv") throw new ApiError(400, { code: "bad-request", message: "bad request" });
        if (!sameBaseCase(r.spec.base_case ?? null, other.spec.base_case ?? null))
          throw new ApiError(409, { code: "different_base_case", message: "different base cases" });
        const [a, b] = [r, other].map((x) => ({
          kpis: specKpisOf(x.spec.modifications ?? [], (s) => years[at(s)]!),
          base_case: x.spec.base_case ?? null,
        })) as [ComparedRun, ComparedRun];
        const keys = [...new Set([...a.kpis, ...b.kpis].map((k) => k.station_id))].sort((p, q) => at(p) - at(q));
        const lines = keys.flatMap((s) => {
          const u = units[at(s)]!;
          const kpis = (compareRuns(a, [b], s) ?? []).map(
            (c) => [c.kpi, copy[`What-if, kpi, ${c.kpi}`]!, c.base, c] as const,
          );
          const parts = (compareRunParts(a, [b], s) ?? []).map((p) => {
            const label = copy["What-if, file, part"]!.replace("{n}", String(p.position + 1))
              .replace("{kind}", copy[kind[p.type]!]!)
              .replace("{kpi}", copy[`What-if, kpi, ${p.kpi}`]!);
            return [`part${p.position + 1}.${p.kpi}`, label, null, p] as const;
          });
          return [...kpis, ...parts].map(([kpi, label, base, v]) => [
            s,
            u.name,
            u.area,
            kpi,
            label,
            base,
            v.values[0] ?? null,
            v.values[1] ?? null,
            v.differences[0] ?? null,
          ]);
        });
        const runRow = (row: string, x: typeof r) => `# ${copy[row]!.replace("{hash}", x.run.spec_hash)}`;
        const head = "station_key,station_name,area,kpi,kpi_label,without_project,first_run,second_run,difference";
        return {
          filename: `pddt_whatif_compare_${station}_${day}_${r.run.spec_hash.slice(0, 8)}_${other.run.spec_hash.slice(0, 8)}.csv`,
          text:
            [
              `# ${title}`,
              runRow("What-if, file, first run", r),
              runRow("What-if, file, second run", other),
              head,
              ...lines.map((l) => l.map(cell).join(",")),
            ].join(eol) + eol,
        };
      }
      const filename = `pddt_whatif_${station}_${day}_${r.run.spec_hash.slice(0, 8)}.${format}`;
      // Each station's compare rows, then a combined project's part rows (#1493) and each added load's connection rows (#1694) as `part<n>.<kpi>`,
      // with_project alone, as the data side's file has them.
      const lines = stations.flatMap((s) => {
        const u = units[at(s)]!;
        const compared = compareRows(rows, s).map((c) => {
          const change = c.base === null ? null : c.scenario - c.base;
          return [s, u.name, u.area, c.kpi, copy[`What-if, kpi, ${c.kpi}`]!, c.base, c.scenario, change];
        });
        const parts = partRows(rows, s).map((p) => {
          const label = copy["What-if, file, part"]!.replace("{n}", String(p.position + 1))
            .replace("{kind}", copy[kind[p.type]!]!)
            .replace("{kpi}", copy[`What-if, kpi, ${p.kpi}`]!);
          return [s, u.name, u.area, `part${p.position + 1}.${p.kpi}`, label, null, p.scenario, null];
        });
        const connected = loadConnectionsOf(rows, s, r.spec.modifications ?? []).flatMap((l) =>
          connectionKpis(l).map(({ kpi, value }) => {
            const label = copy["What-if, file, part"]!.replace("{n}", String(l.position + 1))
              .replace("{kind}", copy[l.type === "add_pv" ? "What-if, kind, pv" : "What-if, kind, demand"]!)
              .replace("{kpi}", copy[connectionKpiRow(l.type, kpi)]!);
            return [s, u.name, u.area, `part${l.position + 1}.${kpi}`, label, null, value, null];
          }),
        );
        return [...compared, ...parts, ...connected];
      });
      if (format === "geojson")
        return {
          filename,
          text: JSON.stringify({
            type: "FeatureCollection",
            pgdt: { builtOn: day, title },
            features: stations.map((s) => ({
              type: "Feature",
              geometry: units[at(s)]!.centre ? { type: "Point", coordinates: units[at(s)]!.centre } : null,
              properties: {
                station_key: s,
                ...Object.fromEntries(
                  lines
                    .filter((l) => l[0] === s)
                    .flatMap((l) =>
                      String(l[3]).startsWith("part")
                        ? [[l[3], l[6]]]
                        : [
                            [`${l[3]}.without_project`, l[5]],
                            [`${l[3]}.with_project`, l[6]],
                            [`${l[3]}.change`, l[7]],
                          ],
                    ),
                ),
              },
            })),
          }),
        };
      const head = "station_key,station_name,area,kpi,kpi_label,without_project,with_project,change";
      return {
        filename,
        text: `# ${title}${eol}${head}${eol}${lines.map((l) => l.map(cell).join(",")).join(eol)}${eol}`,
      };
    },
    // The copy is exactly the approved rows; the fixture holds no copy text of its own, so nothing that is not a copy row can reach a page.
    getCopy: async () => SERVED_COPY,
    getKeyNumbers: async () => KEY_NUMBERS,
    getRegisterSources: async () => REGISTER_SOURCES,
    getDatasets: async () => datasets().catalogue(),
    getDatasetFile: async (id, format) => {
      const f = datasets().file(id, format);
      if (!f) throw new ApiError(404, { code: "not-found", message: "not found" });
      return f;
    },
    getBundle: async () => bundle,
    getBuild: async () => ({
      ...(audience === "internal" ? { estimateVersion: "estimate-fixture" } : {}),
      builtAt: FIXTURE_BUILD.builtAt,
    }),
    // This build's year alone; `?fiscalYears=two` (index.ts) serves two.
    getFiscalYears: async () => [{ fiscalYear: build.year.fiscalYear, builtAt: build.builtAt, default: true }],
    getFrame: async (h: number, variable: Variable = "net"): Promise<Frame> => {
      const values = Float32Array.from(units, (_, i) => pick(years[i]!, variable)[h] ?? 0);
      return { values, cap: cap95(values) };
    },
    getFrameRange: async (from, to): Promise<Frame> => {
      const n = to - from + 1;
      const values = Float32Array.from(units, (_, i) => {
        let sum = 0;
        for (let h = from; h <= to; h++) sum += years[i]!.net[h] ?? 0;
        return sum / n;
      });
      return { values, cap: cap95(values) };
    },
    getYear: async (key) => years[at(key)]!,
    getServiceAreas: async () => serviceAreas,
    getAreaFrame: async (hour, variable): Promise<AreaFrame> => {
      const rows = AREAS.map((area) => {
        const mine = units
          .map((u, i) => [u, i] as const)
          .filter(([u]) => u.area === area && u.hasSeries && u.rankingEligible);
        return {
          area,
          stations: mine.length,
          value: mine.length ? mine.reduce((s, [, i]) => s + (pick(years[i]!, variable)[hour] ?? 0), 0) : null,
          shareBelowZero:
            variable === "net" && mine.length
              ? Math.round((mine.filter(([, i]) => (years[i]!.net[hour] ?? 0) < 0).length / mine.length) * 1e4) / 1e4
              : null,
        };
      });
      return {
        hour,
        variable,
        areas: rows,
        ...idOf(),
      };
    },
    getAggregate: async (scope, variable, window) => {
      const out = new Float32Array(HOURS);
      units.forEach((u, i) => {
        if (
          !u.hasSeries ||
          (scope.eligibleOnly && !u.rankingEligible) ||
          (scope.areas.length > 0 && !scope.areas.includes(u.area))
        )
          return;
        const s = pick(years[i]!, variable);
        for (let h = 0; h < HOURS; h++) out[h] = (out[h] ?? 0) + (s[h] ?? 0);
      });
      return window ? out.slice(window[0], window[1] + 1) : out;
    },
    getHeadroomMap: async (kind): Promise<HeadroomMap | null> => {
      const reasons: (NoValueReason | null)[] = [];
      const memberReasons: (MemberReason | null)[] = [];
      const values = Float32Array.from(units, (u, i) => {
        const h = headroomOf(u, years[i]!.net, kind);
        if (h) {
          reasons.push(null);
          memberReasons.push(null);
          return h.reached90;
        }
        const why: NoValueReason =
          u.operatingCapacityMw === null
            ? "no-capacity"
            : kind === "load" && layerOf(u) !== "z1"
              ? "no-published-flow"
              : !u.hasSeries
                ? "series-shared"
                : !u.reverseHeadroomEligible
                  ? "negative-demand"
                  : "series-shared";
        reasons.push(why);
        // Only two reasons may be told to a member; a unit held back for any other reason has none.
        memberReasons.push(
          why === "series-shared" ? "noOwnSeries" : why === "negative-demand" ? "negativeDemand" : null,
        );
        return NaN;
      });
      // Counted from the map's own lists, as the data side does.
      const byReason: Record<string, number> = {};
      for (const r of reasons) if (r) byReason[r] = (byReason[r] ?? 0) + 1;
      const withValue = values.filter((v) => !Number.isNaN(v)).length;
      return {
        kind,
        values,
        reasons,
        memberReasons,
        counts: { units: values.length, withValue, withoutValue: values.length - withValue, byReason },
        // The flag is computed for every substation, so a unit with no value can carry it too.
        longFeederLikely: units.map(isLongFeeder),
        scale: 12,
        ...idOf(),
        asOf: "2024-04-01",
      };
    },
    getHeadroomSeries: async (key, kind) => {
      const u = units[at(key)]!;
      if (u.operatingCapacityMw === null) return null;
      const c = u.operatingCapacityMw;
      return Float32Array.from(years[at(key)]!.net, (v) => Math.max(0, kind === "load" ? c - v : c + v));
    },
    // The file the data side serves: one row per unit that shows a value, with the build date, the claim, the basis marker and the caveat; no run id for a member.
    getHeadroomExport: async (kind, lang) => {
      const internal = audience === "internal";
      const rows = units.flatMap((u, i) => {
        const h = headroomOf(u, years[i]!.net, kind);
        return h
          ? [
              [
                u.key,
                u.name,
                u.area,
                kind,
                h.reached90,
                h.operatingCapacityMw,
                h.operatingCapacityMw,
                h.operatingCapacitySource ?? "",
                isLongFeeder(u),
                "2026-10-20",
                h.asOf,
                h.claimId,
                "model estimate",
                SERVED_COPY["headroom"]![lang][
                  internal ? "Download, file note" : "Download, file note, member"
                ]!.replace("{built}", "2026-10-20")
                  .replace("{date}", h.asOf)
                  .replace("{run}", FIXTURE_RUN_ID),
                ...(internal ? [FIXTURE_RUN_ID] : []),
              ],
            ]
          : [];
      });
      const cell = (v: string | number | boolean) => `"${String(v).replace(/"/g, '""')}"`;
      const head = `station_key,station_name,area,kind,reached90_mw,capacity_mw,operating_capacity_mw,capacity_field,long_feeder_likely,built,as_of,claim_id,basis,caveat${internal ? ",run_id" : ""}`;
      const eol = String.fromCharCode(13, 10);
      const bom = String.fromCharCode(0xfeff);
      return `${bom}${head}${eol}${rows.map((r) => r.map(cell).join(",")).join(eol)}${eol}`;
    },
    // A stand-in for the data side's file, for the page's own tests: the stations of the scope that have a series, one row per hour, an empty cell where there is no value.
    getSeriesExport: async (s) => {
      // A substation with no series has no file: the route answers 404.
      if (s.scope === "station" && !units.some((u) => u.key === s.key && u.hasSeries))
        throw new ApiError(404, { code: "not_found", message: "x" });
      const picked = units.flatMap((u, i) =>
        (s.scope === "station" ? u.key === s.key : u.area === s.area) && u.hasSeries ? [i] : [],
      );
      const eol = String.fromCharCode(13, 10);
      const rows = picked.flatMap((i) =>
        Array.from({ length: HOURS }, (_, h) =>
          [units[i]!.key, h, ...(["net", "gross", "pv"] as const).map((v) => years[i]![v][h] ?? "")].join(","),
        ),
      );
      return `${String.fromCharCode(0xfeff)}station_key,hour,net,demand,pv${eol}${rows.join(eol)}${eol}`;
    },
    // Stand-ins for the data side's station export, for the page's own tests: the count of a scope, and a file of its stations in register order.
    getStationExportCount: async (s) => {
      const stations = exportRows(s).length;
      return { stations, limit: FIXTURE_EXPORT_LIMIT, fits: stations <= FIXTURE_EXPORT_LIMIT, builtOn: "2024-04-01" };
    },
    getStationExport: async (s, format) => {
      const rows = exportRows(s);
      const eol = String.fromCharCode(13, 10);
      const day = "2024-04-01";
      const name = `pgdt_${s.scope}${s.scope === "area" ? `_${s.area}` : ""}_${day}.${format === "csv" ? "csv" : "geojson"}`;
      if (format === "geojson")
        return {
          filename: name,
          text: JSON.stringify({
            type: "FeatureCollection",
            features: rows.map((u) => ({
              type: "Feature",
              properties: { station_key: u.key, station_name: u.name, area: u.area },
              geometry: u.centre ? { type: "Point", coordinates: u.centre } : null,
            })),
          }),
        };
      const cell = (v: string) => `"${v.replace(/"/g, '""')}"`;
      return {
        filename: name,
        text: `station_key,station_name,area${eol}${rows.map((u) => [u.key, u.name, u.area].map(cell).join(",")).join(eol)}${eol}`,
      };
    },
    getHeadroom: async (key, kind) => {
      const h = headroomOf(units[at(key)]!, years[at(key)]!.net, kind);
      return h ? { ...h, ...idOf() } : null;
    },
    // As the route answers: a value for a station with a stored series only (the bundle's hasSeries), NaN for the rest, in unit order.
    getStationStatistics: async (variable, stat, arg) =>
      Float64Array.from(units, (u, i) =>
        u.hasSeries ? yearStatisticOf(pick(years[i]!, variable), stat, arg) : Number.NaN,
      ),
  };
}
