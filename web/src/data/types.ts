// The data-access interface. The UI reads everything through GridData and computes no value the data does not carry.
// One implementation exists today (fixtures, synthetic). The generated OpenAPI client (decision 0033) becomes the second: only src/data/index.ts changes.

import type { components } from "./schema";

/**
 * The build's fiscal year, as the bundle serves it (`year`): hour 0 of every hourly series is 00:00 on `start`, and the year holds `hours` hours, computed by the data side
 * from the calendar (8,784 in a year that holds 29 February). The page types no year of its own; the store holds this one (`setYear`).
 */
export type FiscalYear = components["schemas"]["Bundle"]["year"];

/** One fiscal year a request may pin with `fy` (GET /v1/fiscal-years): its newest build's date, and whether a request without `fy` is served it. No build id or estimate version: a member never sees them. */
export type PublishedYear = Pick<
  components["schemas"]["FiscalYears"]["fiscalYears"][number],
  "fiscalYear" | "builtAt" | "default"
>;

export type Lang = "en" | "ja";

/** A copy file's rows: { file stem: { en: { key: text }, ja: { key: text } } }, the shape of the view contract's copy.json. */
export type Copy = Record<string, Record<Lang, Record<string, string>>>;

export interface Unit {
  /** The register key, `<AREA>/<station id>`. */
  key: string;
  name: string;
  area: string;
  municipality: string | null;
  /** The municipality's 5-digit code, where the API serves it. The nearby list groups on it; a unit without one has no list. */
  municipalityCode?: string | null;
  /** Longitude and latitude of the label point; null where the unit has neither a label point nor a register point. Such a unit is not drawn, and search still finds it. */
  centre: [number, number] | null;
  /** False when the unit has no series: it is drawn blank, which is not zero. */
  hasSeries: boolean;
  /**
   * Three separate eligibility fields, served by the data side. Ranking eligibility leaves out stations compared with measurements; headroom
   * eligibility does not. A flagged unit stays visible and searchable, with a neutral flag line, but never enters a ranking, a landmark, the opening
   * or an aggregate (ranking), or a headroom result (headroom).
   */
  rankingEligible: boolean;
  loadHeadroomEligible: boolean;
  reverseHeadroomEligible: boolean;
  /** Why the unit is flagged, as a code (`compared-with-measurements`, `no-own-series`, `no-covariates`, `negative-demand`); the page shows the copy row `notCounted.<code>`, never the code. Served to signed-in members and internal builds alike (decision 0038); never the measured values. */
  flagReason?: string;
  /** The operating capacity in MW (`opcap_mva`, MVA read as MW), or null when the register has none (such a unit is not eligible). */
  operatingCapacityMw: number | null;
  /** The basis marker, as the API serves it to both audiences: "built on a published flow" or "model estimate". The page draws it as a chip. Absent where the build serves none. */
  basis?: string;
  /** The estimate layer: the basis marker, served to signed-in members and internal builds alike (decision 0038). No page reads it yet. */
  layer?: Layer;
}

export type Layer = "z1" | "z1s" | "z2";

export interface AreaName {
  en: string;
  ja: string;
}

/**
 * The build's opening finding: where and when the map opens, and why. Computed by the build, never configured. It states no area order: `areas`
 * lists every area within the build's margin of the leading share, in the register's fixed area order. One shape, served in the bundle and at the
 * findings endpoint.
 */
export interface Opening {
  areas: { area: string; shareBelowZero: number }[];
  /** The named margin, in percentage points. */
  marginPp: number;
  /** An example station on the eligible set, never labelled as the lowest in the country. */
  station: { unitKey: string; net: number; hour: number };
  /** The hour the map opens at; `labelKey` is a copy row key for its label. */
  hour: { hour: number; labelKey: string };
  /** Whether the rule that chose this view is agreed. */
  agreed: boolean;
  runId?: string;
  asOf: string;
}

/**
 * One feature per unit, in unit order (feature id and properties.i are the unit index): a Polygon or MultiPolygon, a Point at the register coordinates for a unit
 * with no polygon, or null geometry for a unit with neither. Polygons are simplified by the build with shared edges simplified once.
 */
export type ServiceAreas = GeoJSON.FeatureCollection<GeoJSON.Geometry | null>;

/** One value and a station count per area at an hour. No rank is served. */
export interface AreaFrame {
  hour: number;
  variable: Variable;
  /** In the register's fixed area order. */
  areas: {
    area: string;
    value: number | null;
    stations: number;
    /** For variable net: the share (0 to 1) of the counted stations with net flow below zero at the hour; null for any other variable and where the area has no value. */
    shareBelowZero?: number | null;
  }[];
  runId?: string;
}

/** Who the build is for. A member build is the signed-in member's: all content except the run id, estimate version and build id (decision 0038). */
export type Audience = "member" | "internal";

export interface Bundle {
  audience: Audience;
  /** The headroom directions this audience is served. Member builds: reverse flow only. */
  headroomKinds: HeadroomKind[];
  units: Unit[];
  areas: string[];
  areaNames: Record<string, AreaName>;
  /** Where the service areas are served, with their content hash in it; the geometry is a separate, cacheable resource, not part of the bundle. */
  serviceAreasHref: string;
  opening: Opening;
  /** The fixed colour scale: one colour means one number across the whole view. A build value, served by the data side. */
  legendScale: number;
  /** The most stations one export file holds, read by the data side from its disclosure policy: `series` for the hourly series, `list` for the substation list. A limit the policy does not define is null: that export is not switched on. Absent: the build serves none, and the route decides. */
  exportLimits?: {
    series: number | null;
    list: number | null;
  };
  /** Per area, how many units the series file would hold for this caller (the route's own count, which leaves out the stations that have no series): what the page compares with `exportLimits.series`. */
  seriesExportableByArea?: Record<string, number>;
  /** The build's fiscal year: the hour axis of every hourly series. */
  year: FiscalYear;
}

/** One station's year, one value per hour of the fiscal year, in MW. */
export interface Year {
  net: Float32Array;
  gross: Float32Array;
  pv: Float32Array;
}

export interface Frame {
  /** One value per unit, in unit order, MW. */
  values: Float32Array;
  /** The colour cap for this frame (the 95th percentile of the absolute values shown), supplied by the data side. */
  cap: number;
}

/** The series the estimate carries for every station: net flow, PV, and total demand (the gross series). */
export type Variable = "net" | "pv" | "demand";
export const VARIABLES: Variable[] = ["net", "pv", "demand"];

/** The year statistics the API serves per station, by their wire names. */
export type StationStatistic = "max" | "min" | "percentile" | "hours_above";

/** What a series or an aggregate covers: an empty area list means every area. */
export interface Scope {
  areas: string[];
  /** Count only ranking-eligible units. The ranking, the landmarks, the opening finding and the aggregates all do. */
  eligibleOnly?: boolean;
}

/** Why a station has no value on a headroom map. Each is a copy key's suffix; the load map's reasons are internal-only. */
export type NoValueReason = "no-published-flow" | "no-capacity" | "series-shared" | "no-covariates" | "negative-demand";

/** How many units a map draws, how many have a value and how many do not, by the full reason; counted by the data side from the map's own lists, so it agrees with what is drawn. */
export interface MapCounts {
  units: number;
  withValue: number;
  withoutValue: number;
  byReason: Record<string, number>;
}

/** The two reasons a member may be told for a missing value; each is a copy key suffix (`memberReason.<reason>`). */
export type MemberReason = "noOwnSeries" | "negativeDemand";

/** One headroom map: a value per unit (NaN where there is none, with its reason), the fixed scale, and the basis the values carry. */
export interface HeadroomMap {
  kind: HeadroomKind;
  /** The value reached in at least 90 percent of the served fiscal year's hours, floored at zero, per unit in unit order; NaN means no value. */
  values: Float32Array;
  /** Per unit, why there is no value; null where there is one. Internal audience only: absent from a member response, where a unit with no value is known by its missing value alone. */
  reasons?: (NoValueReason | null)[];
  /** Per unit, the member-safe reason where the value is absent; null where there is a value or the unit is held back for another reason. Served to every audience. */
  memberReasons?: (MemberReason | null)[];
  /** Per unit in unit order, a long feeder is likely (null where there is no value). Its absence is not a clearance. */
  longFeederLikely?: (boolean | null)[];
  /** The map's own counts; absent from a build that does not serve them. */
  counts?: MapCounts;
  /** The fixed top of the colour scale, a build value. */
  scale: number;
  runId?: string;
  asOf: string;
}

/** What a series export is asked for: one substation by its register key, or one area by its utility code. */
export type SeriesExportScope = { scope: "station"; key: string } | { scope: "area"; area: string };

/** What a station export is asked for: the grid's list (a unit mask over the bundle, with the build it was made against and the filters in force, printed in the file's header), one area, or one substation. */
export type StationExportScope =
  | { scope: "list"; units: string; build: string; filters?: string }
  | { scope: "area"; area: string }
  | { scope: "station"; key: string };
export type StationExportFormat = "csv" | "geojson";
/** How many stations a scope holds, the most one file may hold, whether the scope fits, and the date of the build it was counted on. */
export interface StationExportCount {
  stations: number;
  limit: number;
  fits: boolean;
  builtOn: string;
}
/** A file the data side made: its contents and the name it was given. */
export interface StationExportFile {
  text: string;
  filename: string;
}

/** One source the register's values rest on, in the two languages as the product manager's file gives it (served to signed-in callers only). */
export interface RegisterSourceText {
  source: string;
  links: { label: string; url: string }[];
  publisher: string;
  provides: string;
  terms: string;
  dateRead: string;
}
export interface RegisterSource {
  key: string;
  group: "utility" | "other";
  pageUrl: string | null;
  termsUrl: string | null;
  en: RegisterSourceText;
  ja: RegisterSourceText;
  /** Only on the two FIT rows: the dates of the files held, under the copy file's own keys, in each language. */
  vintage?: Record<Lang, Record<string, string>>;
}

/** The published datasets and their whole-year files (GET /v1/datasets): the rows are dbt's, and every count, period and size is counted from the file. */
export type DatasetCatalogue = components["schemas"]["Datasets"];
export type Dataset = DatasetCatalogue["datasets"][number];
export type DatasetFormat = Dataset["files"][number]["format"];
/** A dataset's file as the data side made it: its bytes and the name it was given. */
export interface DatasetFile {
  blob: Blob;
  filename: string;
}

/** A scenario spec as the write route takes it: the base case, its modifications (AddPV, AddLoad, AddStorage) and its parameters. */
// The generator turns the schema's inline `$defs` into a property; no spec carries it. The run's one price curve (#2118) is optional as the API's
// canonical form leaves it out when absent: only an area screening with arbitrage sends it.
type GeneratedSpec = Omit<components["schemas"]["ScenarioSpec"], "$defs" | "price_yen_per_kwh"> & {
  price_yen_per_kwh?: number[] | null;
};
// The generator marks every field with a default required. An added load's non-firm share (#1793) is optional here, as the API's canonical form leaves
// its default, 1, unwritten: a body without it is the one sent before it existed. So is a custom profile's shape (#1910), left out with every other profile,
// and a store's storage operating schedule (#1968) and price curve (#2048), each left out with every other dispatch.
type SpecModification<M = NonNullable<GeneratedSpec["modifications"]>[number]> = M extends { non_firm_share: number }
  ? Omit<M, "non_firm_share" | "shape_kw"> & { non_firm_share?: number; shape_kw?: number[] | null }
  : M extends { schedule_kw: unknown }
    ? Omit<M, "schedule_kw" | "price_yen_per_kwh"> & {
        schedule_kw?: number[] | null;
        price_yen_per_kwh?: number[] | null;
      }
    : M;
export type ScenarioSpec = {
  [K in keyof GeneratedSpec]: K extends "modifications" ? SpecModification[] : GeneratedSpec[K];
};
/** The write route's answer: the run, new (`queued`) or the organisation's earlier run of the same spec (its own status). */
export type ScenarioRunAccepted = components["schemas"]["ScenarioRunAccepted"];
/** One scenario run, as the status route and the list both serve it: its status and the project as it was entered (#1726). */
export type ScenarioRun = components["schemas"]["ScenarioRun"];
/** The cancel route's answer (#2189): the run's five status fields, its status cancelled. */
export type ScenarioRunState = components["schemas"]["ScenarioRunState"];
/** One page of a succeeded run's KPIs, ordered by station then KPI; `next` is the cursor of the next page, null on the last. */
export type ScenarioKpiPage = components["schemas"]["ScenarioRunKpis"];
export type ScenarioKpiRow = ScenarioKpiPage["rows"][number];
/** The base case a member's spec names, as the API serves it: the page never types a model name, an alias or a weather year. */
export type ScenarioBaseCase = components["schemas"]["ScenarioBaseCase"];
/** One page of the member's own runs, newest first; `next_page_token` is the token of the next page, null on the last. */
export type ScenarioRunPage = components["schemas"]["ScenarioRunList"];
/** One of the member's runs: the one representation of a run, `ScenarioRun`. */
export type ScenarioRunListed = ScenarioRun;
/** A succeeded run's hourly delta at one station, in kW, hour 0 first, and the operating margin the engine reads it against. */
export type ScenarioRunHourly = components["schemas"]["ScenarioRunHourly"];
/** A constraint KPI a multi-site screening is ordered by (#1940). */
export type ScenarioScreenKpi = components["schemas"]["ScenarioScreenKpi"];
/** What the API orders a screening by: a constraint KPI, or the first part's firm size, the largest first (#2022). */
export type ScenarioScreenOrder = components["schemas"]["ScenarioScreenOrder"];
/** A multi-site screening's stations as the API orders them: counted substations first by the KPI, then those not counted (#1940). */
export type ScenarioRunStations = components["schemas"]["ScenarioRunStations"];

export interface GridData {
  /** The base case of a member's scenario spec (GET /v1/scenarios/base-case). A refusal (403, 503) throws an `ApiError`. */
  getScenarioBaseCase(): Promise<ScenarioBaseCase>;
  /** Submit a scenario spec as a run of the caller's organisation (POST /v1/scenarios/runs, 202). A refusal (403, 422, 429, 503) throws an `ApiError`. */
  submitScenario(spec: ScenarioSpec): Promise<ScenarioRunAccepted>;
  /** One scenario run's status. A refusal throws an `ApiError`. */
  getScenarioRun(runId: string): Promise<ScenarioRun>;
  /** One page of the member's own runs, newest first (GET /v1/scenarios/runs); the next with the page token. A refusal throws an `ApiError`. */
  listScenarioRuns(pageToken?: string): Promise<ScenarioRunPage>;
  /** Name one of the member's own runs, null or "" to clear it (PATCH /v1/scenarios/runs/{run_id}). A refusal (403, 404, 422, 503) throws an `ApiError`. */
  renameScenarioRun(runId: string, displayName: string | null): Promise<ScenarioRun>;
  /** Cancel one of the member's own queued or running runs (POST /v1/scenarios/runs/{run_id}:cancel, #2189). A refusal (403, 404, 409 not_cancellable, 503) throws an `ApiError`. */
  cancelScenarioRun(runId: string): Promise<ScenarioRunState>;
  /** One page of a scenario run's KPIs. A run that has not succeeded throws an `ApiError` 409 whose body has `code` not_ready. */
  getScenarioKpis(runId: string, cursor?: string): Promise<ScenarioKpiPage>;
  /** A succeeded run's hourly delta at one station. 409 not_ready, 404 and 404 `not_served` (over the serving bound) throw an `ApiError`. */
  getScenarioHourly(runId: string, key: string): Promise<ScenarioRunHourly>;
  /** A succeeded run's stations in the API's order by `order` (GET .../stations, #1940); the page never sorts them. 409 not_ready throws an `ApiError`. */
  getScenarioStations(runId: string, order: ScenarioScreenOrder): Promise<ScenarioRunStations>;
  /**
   * A succeeded run's result as one file the data side makes (GET /v1/scenarios/runs/{run_id}/export). The page saves it as it is. With `compare`, another
   * succeeded run on the same base case, the file is the two side by side, CSV only (#1767); 409 `different_base_case` otherwise. With `order` (and no
   * `compare`), the multi-site screening, CSV or GeoJSON (#2034), one row or feature per station in the stations route's order (#1957). A refusal throws an `ApiError`.
   */
  getScenarioExport(
    runId: string,
    format: StationExportFormat,
    lang: Lang,
    compare?: string,
    order?: ScenarioScreenOrder,
  ): Promise<StationExportFile>;
  /** A succeeded run's hours at every served station as one CSV file (GET /v1/scenarios/runs/{run_id}/hourly/export). 409 not_ready and 404 `not_served` throw an `ApiError`. */
  getScenarioRunHourlyExport(runId: string, lang: Lang): Promise<StationExportFile>;
  getCopy(): Promise<Copy>;
  /** The datasets whose files are ready to download, in the page's order. A refusal throws an `ApiError`. */
  getDatasets(): Promise<DatasetCatalogue>;
  /** One dataset's whole-year file in one format (GET /v1/export/dataset). The page saves it as it is. A refusal throws an `ApiError`. */
  getDatasetFile(id: string, format: DatasetFormat): Promise<DatasetFile>;
  /** The register's sources, in the file's order; null where the route is not served to this caller. */
  getRegisterSources(): Promise<RegisterSource[] | null>;
  getKeyNumbers(): Promise<unknown>;
  getBundle(): Promise<Bundle>;
  /**
   * The build: the date it was made (`builtAt`, shown to a member as "built {built}") and the estimate release tag. The route serves the tag to every
   * audience, but only an internal build may show it: a member surface reads `builtAt` and never `estimateVersion`.
   */
  getBuild(): Promise<{ estimateVersion?: string; builtAt: string }>;
  /** The fiscal years a request may pin, one per year, newest first, the default marked (GET /v1/fiscal-years). A refusal or a missing route throws. */
  getFiscalYears(): Promise<PublishedYear[]>;
  /**
   * The map frame at one hour, one value per unit in unit order: net flow unless a variable is named (PV, or total demand, the gross series). The three frames have the same units and
   * the same blank units; a run that holds no frame of the variable rejects.
   */
  getFrame(hour: number, variable?: Variable): Promise<Frame>;
  /** The map frame averaged over [from, to] (inclusive hours), one value per unit. */
  getFrameRange(from: number, to: number): Promise<Frame>;
  getYear(unitKey: string): Promise<Year>;
  /** The hourly sum over the units in scope, one value per hour of the fiscal year, in MW. */
  /** Null where the scope holds no station: no series, never zeros. */
  getAggregate(scope: Scope, variable: Variable, window?: [number, number]): Promise<Float32Array | null>;
  /** The geometry the bundle points at. */
  getServiceAreas(href: string): Promise<ServiceAreas>;
  /** One value and a count per area at an hour, on the audience's eligible set. */
  getAreaFrame(hour: number, variable: Variable): Promise<AreaFrame>;
  /**
   * One statistic of each station's own hourly values over the served fiscal year, one value per unit in unit order (GET /v1/station-statistics): the largest or the smallest hourly value, the p-th percentile
   * of its own hours (`arg` is p, 1 to 99), or the number of hours above `arg` MW. NaN where the station has no series; nothing is ordered. Float64, because the served values are rounded to
   * four decimals and a float32 would move a value across the member's own.
   */
  getStationStatistics(variable: Variable, stat: StationStatistic, arg?: number): Promise<Float64Array>;
  /** The headroom map of one direction. A member audience is served the reverse-flow map only. */
  getHeadroomMap(kind: HeadroomKind): Promise<HeadroomMap | null>;
  /** The stations that show a value on the map of one direction, as one CSV file with each row's basis and caveat. The file is the data side's: the page saves it as it is. */
  getHeadroomExport(kind: HeadroomKind, lang: Lang): Promise<string>;
  /** The estimated hourly series (net flow, total demand and PV) of one substation or of every substation of one area, as one CSV file. The file is the data side's: the page saves it as it is. A refusal throws an `ApiError`; `exportFailure` says which. */
  getSeriesExport(scope: SeriesExportScope, lang: Lang): Promise<string>;
  /** How many stations a list, an area or a substation holds for a file, and whether one file may hold them (GET /v1/export/stations/count). A refusal throws an `ApiError`; `stationExportFailure` says which. */
  getStationExportCount(scope: StationExportScope): Promise<StationExportCount>;
  /** The grid's list, an area or a substation as one file the data side makes (GET /v1/export/stations). The page saves it as it is. A refusal throws an `ApiError`. */
  getStationExport(scope: StationExportScope, format: StationExportFormat, lang: Lang): Promise<StationExportFile>;
  /** The station's hourly headroom, one value per hour of the fiscal year, in MW floored at zero. */
  getHeadroomSeries(unitKey: string, kind: HeadroomKind): Promise<Float32Array | null>;
  /** Headroom for one station; null where the kind does not exist for its layer (load headroom is z1 only) or it has no capacity. */
  getHeadroom(unitKey: string, kind: HeadroomKind): Promise<Headroom | null>;
}

/** Load headroom is C minus net flow; reverse-flow headroom is C plus net flow. There is no factor in either. */
export type HeadroomKind = "load" | "reverse";

/**
 * Indicative headroom of one station, built by the data side from its capacity and its series of the served fiscal year. The browser shows these values and computes
 * none of them. There is no maximum and no merit rank: the card shows the level reached in most hours, the median, the hours above capacity,
 * the duration curve and the worst hour.
 */
export interface Headroom {
  unitKey: string;
  kind: HeadroomKind;
  /** INTERNAL ONLY, absent from a member response. */
  layer?: Layer;
  /** A long feeder is likely, so voltage may bind before the thermal limit. Its absence is not a clearance. */
  longFeederLikely: boolean | null;
  /** The operating capacity C in MW. */
  operatingCapacityMw: number;
  /** The register field C was read from (the operating capacity, `opcap_mva`), as the API names it. It travels in the export; no page shows it. */
  operatingCapacitySource?: string;
  /** The value reached in at least 90 percent of the served fiscal year's hours, floored at zero: the map colour. */
  reached90: number;
  /**
   * True when the level reached in 90 percent of hours is above the capacity, which happens when the existing flow runs the other way and offsets
   * the new one. The data side says so; the card explains it.
   */
  aboveCapacity: boolean | null;
  /** True when the unfloored value was below zero: "estimated flow exceeds the operating capacity". */
  exceedsCapacity: boolean | null;
  median: number;
  /** Hours in which the flow exceeded the capacity. */
  hoursAbove: number;
  /** The lowest headroom hour and its value (floored at zero). */
  lowest: { hour: number; value: number };
  /** The headroom's own duration curve, one value per hour of the fiscal year from highest to lowest, floored at zero. */
  duration: Float32Array;
  /** Gridlines to draw on the duration curve, in MW: a build choice, so readers compare by eye and no project-size line is ever drawn. */
  gridlines: number[];
  runId?: string;
  asOf: string;
  /** The claim the value stands on: what it is, and its limits. The page looks its text up in the `claims` copy namespace by this id, never by a typed one. */
  claimId: string;
}
