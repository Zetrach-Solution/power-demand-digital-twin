import { readFileSync } from "node:fs";
import { join } from "node:path";
import { beforeEach, describe, expect, it } from "vitest";
import { ApiError } from "@/data/api";
import { createFixtureData, FIXTURE_YEAR } from "@/data/fixture";
import { allKpis } from "@/data/scenario";
import BOUNDS from "@/data/scenarioBounds.json" with { type: "json" };
import { SERVED_COPY } from "@/data/strings.served";
import type { ScenarioKpiRow, ScenarioRunListed } from "@/data/types";
import { windowDuration } from "@/lib/derivedViews";
import { createI18n } from "@/i18n";
import type { BaseCase, ComparedRun, CompareRunsPartRow, CompareRunsRow } from "./compare";
import {
  type CompareRow,
  FIELDS,
  HEADROOM_KINDS,
  KINDS,
  KPIS,
  NEW_PART,
  PARTS_MAX,
  type PartRow,
  alreadyRun,
  blockers,
  boundOf,
  compareRows,
  compareRunParts,
  compareRuns,
  focusAfterCompare,
  tickable,
  focusAfterParts,
  nextPicks,
  outOfRange,
  partOf,
  partRows,
  partsValid,
  projectOf,
  projectsAt,
  refusalRow,
  shownParts,
  stationsOf,
  STATIONS_MAX,
  areaScreened,
  areaStations,
  screeningFill,
  screenOrders,
  rowsShown,
  CUSTOM_PROFILES_MAX,
  SWEEP_PERCENT,
  curveOf,
  EFFICIENCY_PERCENT,
  efficiencyOf,
  hourlyWithProject,
  limitingHour,
  monthHourCurtailment,
  curtailmentDuration,
  exceedanceRows,
  EXCEEDANCE_HOURS,
  type ReportInput,
  monthHourHeadroom,
  monthlyExtremes,
  specOf,
  storageHintOf,
  TORNADO_INPUTS,
  tornadoOf,
  typed,
  flagsKept,
  DISPATCHES,
  CONNECTIONS,
  LOAD_CURTAILED,
  connectionKpiRow,
  connectionKpis,
  connectionRowsOf,
  loadConnectionsOf,
  nonFirmNeededOf,
  fieldsOf,
  SHARE,
  type Connection,
  type Dispatch,
  type Kind,
  type Part,
  type Profile,
  type Values,
  type Assumption,
  type Modification,
  assumptionsOf,
  assumptionsText,
  figuresOf,
  reportOf,
} from "./whatIf";
import { useGrid } from "@/state/store";

// The fixture's year, served in its bundle: the months and the month-by-hour cells count from its first hour.
const HOURS = FIXTURE_YEAR.hours;
beforeEach(() => useGrid.getState().setYear(FIXTURE_YEAR));

const values: Values = {
  size_kw: "5000",
  power_kw: "2000",
  duration_h: "4",
  round_trip_efficiency: "90",
  non_firm_share: "100",
};
const part = (
  kind: Kind,
  profile: Profile = "flat",
  dispatch: Dispatch = "reverse_flow",
  connection: Connection = "firm",
): Part => ({
  kind,
  values,
  unreadable: {},
  profile,
  dispatch,
  connection,
});

describe("a listed run's project", () => {
  it("names the kind, the station and the size the form took for that kind: a store's power", () => {
    const base = { model_name: "m", alias: "champion" as const, weather_year: 2024 };
    const named = specOf(
      base,
      ["AREA_A/S01"],
      KINDS.map((k) => part(k)),
    ).modifications!.map(projectOf);
    expect(named).toEqual([
      { kind: "add_load", station: "AREA_A/S01", size: 5000 },
      { kind: "add_storage", station: "AREA_A/S01", size: 2000 },
      { kind: "add_pv", station: "AREA_A/S01", size: 5000 },
    ]);
  });
  it("has a copy row for the list's heading, project, more and none in both languages", () => {
    for (const lang of ["en", "ja"] as const)
      for (const row of ["", ", project", ", more", ", none"])
        expect(SERVED_COPY.headroom![lang]![`What-if, my scenarios${row}`], `${lang} ${row}`).toBeTruthy();
  });
});

describe("the What-if form's bounds", () => {
  it("are the API's, from the generated file, for every field the form draws", () => {
    for (const kind of KINDS)
      for (const f of FIELDS[kind]) expect(boundOf(kind, f).maximum, `${kind}.${f}`).toBeGreaterThan(0);
    expect(boundOf("add_storage", "round_trip_efficiency").exclusiveMinimum).toBe(0);
  });
  it("accept a number in range and refuse an empty, a non-number, one below and one above, saying the range", () => {
    const size = boundOf("add_load", "size_kw");
    expect(outOfRange("0", size)).toBeNull();
    expect(outOfRange(String(size.maximum), size)).toBeNull();
    for (const bad of ["", " ", "abc", "-1", String(size.maximum! + 1)])
      expect(outOfRange(bad, size)).toEqual({ row: "What-if, range", min: size.minimum, max: size.maximum });
  });
  it("refuse the exclusive minimum itself and say 'above'", () => {
    const eff = boundOf("add_storage", "round_trip_efficiency");
    expect(outOfRange("0", eff)?.row).toBe("What-if, range, above");
    expect(outOfRange("50", eff)).toBeNull();
  });
  it("say 'not a number' for text the browser cannot read, which it reports as empty (#1710)", () => {
    const size = boundOf("add_load", "size_kw");
    expect(outOfRange("", size, true)?.row).toBe("What-if, not a number");
    expect(outOfRange("", size, false)?.row).toBe("What-if, range");
    for (const lang of ["en", "ja"] as const)
      expect(SERVED_COPY.headroom![lang]!["What-if, not a number"], lang).toBeTruthy();
  });
});

describe("a field the browser cannot read as a number (#1710)", () => {
  const bad = { value: "", validity: { badInput: true } };
  const good = { value: "12", validity: { badInput: false } };
  it("is flagged on the part, never as a value, and cleared once its text reads again", () => {
    const flagged = { ...NEW_PART, ...typed(NEW_PART, "size_kw", bad) };
    expect(flagged.unreadable).toEqual({ size_kw: true });
    expect(flagged.values.size_kw).toBe("");
    const fixed = { ...flagged, ...typed(flagged, "size_kw", good) };
    expect(fixed.unreadable).toEqual({});
    expect(fixed.values.size_kw).toBe("12");
  });
  it("blocks the run and is named, so no spec carries it", () => {
    const p = { ...part("add_load"), unreadable: { size_kw: true as const } };
    expect(blockers([part("add_pv"), p])).toEqual([{ position: 1, field: "size_kw" }]);
    expect(partsValid([p])).toBe(false);
  });
  it("keeps its flag only where the new kind still draws the field", () => {
    const p = { ...part("add_load"), unreadable: { size_kw: true as const } };
    expect(flagsKept(p, "add_pv")).toEqual({ size_kw: true });
    expect(flagsKept(p, "add_storage")).toEqual({});
  });
  it("is not flagged on a new part or a re-opened run", () => {
    expect(NEW_PART.unreadable).toEqual({});
    expect(
      partOf({ type: "add_load", station_id: "A/1", size_kw: 5000, profile: "flat", connection: "firm" }).unreadable,
    ).toEqual({});
    expect(
      partOf({
        type: "add_storage",
        station_id: "A/1",
        power_kw: 1,
        duration_h: 1,
        round_trip_efficiency: 0.9,
        dispatch: "reverse_flow",
      }).unreadable,
    ).toEqual({});
  });
});

describe("the spec the tab submits", () => {
  it("names the served base case, the selected station and one modification of the chosen kind", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    expect(specOf(base, ["A/1"], [part("add_load")])).toEqual({
      base_case: base,
      modifications: [{ type: "add_load", station_id: "A/1", size_kw: 5000, profile: "flat" }],
    });
    expect(specOf(base, ["A/1"], [part("add_storage")]).modifications).toEqual([
      { type: "add_storage", station_id: "A/1", power_kw: 2000, duration_h: 4, round_trip_efficiency: 0.9 },
    ]);
    expect(specOf(base, ["A/1"], [part("add_pv", "demand")]).modifications).toEqual([
      { type: "add_pv", station_id: "A/1", size_kw: 5000 },
    ]);
  });
  it("carries a combined project's parts at the one station in the order shown, and a re-opened run gives the parts back", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    const parts = [part("add_pv"), part("add_storage"), part("add_load", "demand")];
    const spec = specOf(base, ["A/1"], parts);
    expect(spec.modifications!.map((m) => [m.type, m.station_id])).toEqual([
      ["add_pv", "A/1"],
      ["add_storage", "A/1"],
      ["add_load", "A/1"],
    ]);
    expect(
      spec.modifications!.map(partOf).map((p) => [p.kind, p.profile, FIELDS[p.kind].map((f) => p.values[f])]),
    ).toEqual(
      parts.map((p) => [p.kind, p.kind === "add_load" ? p.profile : "flat", FIELDS[p.kind].map((f) => values[f])]),
    );
    expect(projectsAt({ modifications: spec.modifications }, "A/1")).toHaveLength(3);
    expect(projectsAt({ modifications: spec.modifications }, "B/2")).toEqual([]);
  });
  it("carries a store's dispatch, leaving the default out as the API's canonical form does, and a re-opened run gives it back", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    expect(NEW_PART.dispatch).toBe("reverse_flow");
    const [reverse, shave] = DISPATCHES.map(
      (d) => specOf(base, ["A/1"], [part("add_storage", "flat", d)]).modifications![0]!,
    );
    expect(reverse).toEqual({
      type: "add_storage",
      station_id: "A/1",
      power_kw: 2000,
      duration_h: 4,
      round_trip_efficiency: 0.9,
    });
    expect(shave).toEqual({ ...reverse, dispatch: "peak_shave" });
    for (const d of DISPATCHES) {
      const back = partOf(specOf(base, ["A/1"], [part("add_storage", "flat", d)]).modifications![0]!);
      expect([back.kind, back.dispatch, FIELDS.add_storage.map((f) => back.values[f])]).toEqual([
        "add_storage",
        d,
        FIELDS.add_storage.map((f) => values[f]),
      ]);
    }
  });
  it("carries a load's connection, leaving firm out as the API's canonical form does, and a re-opened run gives it back (#1681)", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    expect(NEW_PART.connection).toBe("firm");
    const [firm, flexible] = CONNECTIONS.map(
      (c) => specOf(base, ["A/1"], [part("add_load", "demand", "reverse_flow", c)]).modifications![0]!,
    );
    expect(firm).toEqual({ type: "add_load", station_id: "A/1", size_kw: 5000, profile: "demand" });
    expect(flexible).toEqual({ ...firm, connection: "flexible" });
    for (const c of CONNECTIONS) {
      const back = partOf(specOf(base, ["A/1"], [part("add_load", "demand", "reverse_flow", c)]).modifications![0]!);
      expect([back.kind, back.profile, back.connection, back.values.size_kw]).toEqual([
        "add_load",
        "demand",
        c,
        "5000",
      ]);
    }
    expect(partOf({ type: "add_pv", station_id: "A/1", size_kw: 1 }).connection).toBe("firm");
  });
  it("carries a custom load profile's hourly values unchanged, so a re-opened run re-runs with the same profile (#1910)", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    const shape_kw = [0.5, 1, 0, 0.25];
    const listed = {
      type: "add_load",
      station_id: "A/1",
      size_kw: 5000,
      profile: "custom",
      shape_kw,
      connection: "flexible",
    } as Modification;
    const reopened = partOf(listed);
    expect([reopened.profile, reopened.shape_kw]).toEqual(["custom", shape_kw]);
    expect(specOf(base, ["A/1"], [reopened]).modifications).toEqual([listed]);
    // Another profile sends no shape, as the API refuses one with it; the part keeps it, so custom can be chosen again.
    const flat = { ...reopened, profile: "flat" as const };
    expect(specOf(base, ["A/1"], [flat]).modifications![0]).not.toHaveProperty("shape_kw");
    expect(specOf(base, ["A/1"], [{ ...flat, profile: "custom" }]).modifications).toEqual([listed]);
    // A part with no shape, every part the form makes, has none.
    expect(
      partOf({ type: "add_load", station_id: "A/1", size_kw: 1, profile: "flat" } as Modification),
    ).not.toHaveProperty("shape_kw");
    for (const lang of ["en", "ja"] as const)
      expect(SERVED_COPY.headroom![lang]!["What-if, profile, custom"], lang).toBeTruthy();
  });
  it("has a copy row for the connection select, each connection, the result table and the curve in both languages", () => {
    const rows = [
      "What-if, connection",
      "What-if, connection, firm",
      "What-if, connection, flexible",
      "What-if, curve, flexible",
    ];
    const table = ["", ", firm size", ", hours", ", energy", ", share", ", caveat"].map((k) => `What-if, flexible${k}`);
    for (const lang of ["en", "ja"] as const)
      for (const row of [...rows, ...table]) expect(SERVED_COPY.headroom![lang]![row], `${lang} ${row}`).toBeTruthy();
  });
  it("has a copy row for the dispatch select and each mode in both languages", () => {
    for (const lang of ["en", "ja"] as const)
      for (const row of ["", ", reverse flow", ", peak shave"])
        expect(SERVED_COPY.headroom![lang]![`What-if, dispatch${row}`], `${lang} ${row}`).toBeTruthy();
  });
  it("is blocked by one part out of range, and takes at most PARTS_MAX parts, within the API's bound", () => {
    expect(partsValid([part("add_pv"), part("add_storage")])).toBe(true);
    expect(partsValid([part("add_pv"), { ...part("add_storage"), values: { ...values, power_kw: "-1" } }])).toBe(false);
    expect(partsValid([part("add_pv"), NEW_PART])).toBe(false); // a new part's fields are empty until typed
    expect(PARTS_MAX).toBeGreaterThan(1);
  });
  it("names every field that blocks the run, an empty one included, in form order (#1632)", () => {
    const store = (v: Partial<Values>) => ({ ...part("add_storage"), values: { ...values, ...v } });
    expect(blockers([NEW_PART])).toEqual([{ position: 0, field: "size_kw" }]);
    expect(blockers([part("add_load")])).toEqual([]);
    expect(blockers([store({ power_kw: "-1" })])).toEqual([{ position: 0, field: "power_kw" }]);
    expect(blockers([store({ round_trip_efficiency: "101" })])).toEqual([
      { position: 0, field: "round_trip_efficiency" },
    ]);
    // A number input holding text the browser cannot parse ("1e") reports its value as "".
    expect(blockers([store({ duration_h: "" })])).toEqual([{ position: 0, field: "duration_h" }]);
    expect(blockers([store({ power_kw: "", duration_h: "-1" }), NEW_PART])).toEqual([
      { position: 0, field: "power_kw" },
      { position: 0, field: "duration_h" },
      { position: 1, field: "size_kw" },
    ]);
    expect(blockers([part("add_pv"), part("add_storage"), part("add_load")])).toEqual([]);
    for (const lang of ["en", "ja"] as const)
      expect(SERVED_COPY.headroom![lang]!["What-if, submit, blocked"], lang).toContain("{fields}");
  });
  it("reads each kind against the headroom it bears on", () => {
    expect(HEADROOM_KINDS).toEqual({ add_load: ["load"], add_storage: ["load", "reverse"], add_pv: ["reverse"] });
  });
});

describe("a refusal and a repeat", () => {
  it("each refusal is a copy row served in both languages, never the API's text", () => {
    const want: [number, string][] = [
      [403, "What-if, refused, organisation"],
      [422, "What-if, refused, invalid"],
      [429, "What-if, refused, quota"],
      [409, "What-if, refused, not ready"],
      [503, "What-if, refused, unavailable"],
      [500, "What-if, refused, other"],
    ];
    for (const [status, row] of want) {
      expect(refusalRow(new ApiError(status, { message: "the API's own words" }))).toBe(row);
      for (const lang of ["en", "ja"] as const)
        expect(SERVED_COPY.headroom![lang]![row], `${row} ${lang}`).toBeTruthy();
    }
    expect(refusalRow(new TypeError("Failed to fetch"))).toBe("What-if, refused, other");
  });
  it("the same spec again answers the same run, which the tab shows as already run, not as an error", async () => {
    const data = createFixtureData("member");
    const spec = specOf(await data.getScenarioBaseCase(), ["A/1"], [part("add_load")]);
    const first = await data.submitScenario(spec);
    expect(alreadyRun(first)).toBe(false);
    await data.getScenarioRun(first.run_id);
    await data.getScenarioRun(first.run_id); // the fixture moves the run on: queued, then running
    const second = await data.submitScenario(spec);
    expect(second.run_id).toBe(first.run_id);
    expect(alreadyRun(second)).toBe(true);
  });
});

describe("the sensitivity curve (#1544)", () => {
  const row = (kpi: string, value: number, station_id = "A/1"): ScenarioKpiRow => ({ station_id, kpi, value });
  it("orders 0, the sweep and the size entered by size, the base at 0 and the run's own at 100, at the station only", () => {
    const rows = [
      row("overload_hours_base", 2),
      row("overload_hours", 50),
      row("curtailed_energy_kwh", 10),
      row("sweep.400.overload_hours", 300),
      row("sweep.400.curtailed_energy_kwh", 90),
      row("sweep.25.overload_hours", 5),
      row("sweep.25.curtailed_energy_kwh", 0),
      row("sweep.50.overload_hours", 9, "B/2"),
    ];
    expect(curveOf(rows, "A/1", 2000)).toEqual([
      { percent: 0, sizeKw: 0, overloadHours: 2, curtailedKwh: 0, loadCurtailedKwh: null },
      { percent: 25, sizeKw: 500, overloadHours: 5, curtailedKwh: 0, loadCurtailedKwh: null },
      { percent: 100, sizeKw: 2000, overloadHours: 50, curtailedKwh: 10, loadCurtailedKwh: null },
      { percent: 400, sizeKw: 8000, overloadHours: 300, curtailedKwh: 90, loadCurtailedKwh: null },
    ]);
  });
  it("carries a flexible load's curtailed energy at 0, the sweep and the size entered, never a compare row (#1681)", () => {
    const rows = [
      row("overload_hours_base", 0),
      row("overload_hours", 0),
      row(LOAD_CURTAILED, 70),
      row(`0.add_load.${LOAD_CURTAILED}`, 70),
      row("sweep.25.overload_hours", 0),
      row(`sweep.25.${LOAD_CURTAILED}`, 0),
      row(`sweep.200.${LOAD_CURTAILED}`, 500),
    ];
    expect(curveOf(rows, "A/1", 100)!.map((p) => [p.percent, p.loadCurtailedKwh])).toEqual([
      [0, 0],
      [25, 0],
      [100, 70],
      [200, 500],
    ]);
    expect(compareRows(rows, "A/1").map((r) => r.kpi)).toEqual(["overload_hours"]);
  });
  it("is null for a run without sweep rows at the station: an older run, or a part with no size to scale", () => {
    expect(curveOf([row("overload_hours", 1), row("sweep.25.overload_hours", 1, "B/2")], "A/1", 100)).toBeNull();
  });
  it("comes from the fixture's run of a flat added load at every percent, never lowering the overload hours as the size rises", async () => {
    const data = createFixtureData("member");
    const spec = specOf(await data.getScenarioBaseCase(), ["AREA_A/S01"], [part("add_load")]);
    const { run_id } = await data.submitScenario(spec);
    for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
    const rows = (await allKpis(data, run_id))!;
    const points = curveOf(rows, "AREA_A/S01", 5000)!;
    expect(points.map((p) => p.percent)).toEqual([0, 25, 50, 75, 100, ...SWEEP_PERCENT.slice(3)]);
    const hours = points.map((p) => p.overloadHours!);
    expect(hours).toEqual([...hours].sort((a, b) => a - b));
  });
});

describe("the efficiency sensitivity (#1785)", () => {
  const row = (kpi: string, value: number, station_id = "A/1"): ScenarioKpiRow => ({ station_id, kpi, value });
  const at = (p: number, hours: number) => [
    row(`efficiency.${p}.overload_hours`, hours),
    row(`efficiency.${p}.overload_energy_kwh`, hours * 10),
    row(`efficiency.${p}.reverse_flow_hours`, 3),
    row(`efficiency.${p}.curtailed_energy_kwh`, 0),
  ];
  it("gives one point per efficiency, the one entered from the run's own rows and marked, at the station only", () => {
    const rows = [
      row("overload_hours", 40),
      row("overload_energy_kwh", 400),
      row("reverse_flow_hours", 3),
      row("curtailed_energy_kwh", 0),
      ...at(80, 60),
      ...at(85, 55),
      ...at(95, 45),
      ...at(100, 41),
      row("efficiency.90.overload_hours", 1, "B/2"),
    ];
    const points = efficiencyOf(rows, "A/1", 0.9)!;
    expect(points.map((p) => [p.percent, p.entered, p.overloadHours])).toEqual([
      [80, false, 60],
      [85, false, 55],
      [90, true, 40],
      [95, false, 45],
      [100, false, 41],
    ]);
    expect(points[2]).toEqual({
      percent: 90,
      entered: true,
      overloadHours: 40,
      overloadKwh: 400,
      reverseHours: 3,
      curtailedKwh: 0,
    });
    expect(compareRows(rows, "A/1").map((r) => r.kpi)).toEqual([
      "reverse_flow_hours",
      "overload_hours",
      "overload_energy_kwh",
      "curtailed_energy_kwh",
    ]);
  });
  it("marks no point when every point was run: an efficiency entered between them", () => {
    const rows = EFFICIENCY_PERCENT.flatMap((p) => at(p, 100 - p));
    expect(efficiencyOf(rows, "A/1", 0.92)!.every((p) => !p.entered)).toBe(true);
  });
  it("is null without storage, for a run stored before the sensitivity, and with a point missing", () => {
    const rows = [...at(80, 60), ...at(85, 55), ...at(90, 50), ...at(95, 45)];
    expect(efficiencyOf(rows, "A/1", undefined)).toBeNull();
    expect(efficiencyOf([row("overload_hours", 1)], "A/1", 1)).toBeNull();
    expect(efficiencyOf(rows, "A/1", 0.9)).toBeNull();
    expect(efficiencyOf(rows, "B/2", 1)).toBeNull();
  });
  it("comes from the fixture's run of added storage, and a PV run has none", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const rowsOf = async (kind: Kind) => {
      const { run_id } = await data.submitScenario(specOf(base, ["AREA_A/S01"], [part(kind)]));
      for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
      return (await allKpis(data, run_id))!;
    };
    // `part` enters a store at 0.9, so the fixture runs the four other points.
    const store = efficiencyOf(await rowsOf("add_storage"), "AREA_A/S01", 0.9)!;
    expect(store.map((p) => [p.percent, p.entered])).toEqual([
      [80, false],
      [85, false],
      [90, true],
      [95, false],
      [100, false],
    ]);
    expect(efficiencyOf(await rowsOf("add_pv"), "AREA_A/S01", 1)).toBeNull();
  });
});

describe("the input sensitivity's tornado (#1821)", () => {
  const row = (kpi: string, value: number, station_id = "A/1"): ScenarioKpiRow => ({ station_id, kpi, value });
  const load = { type: "add_load", station_id: "A/1", size_kw: 60, profile: "flat" } as Modification;
  const store = {
    type: "add_storage",
    station_id: "A/1",
    power_kw: 30,
    duration_h: 2,
    round_trip_efficiency: 0.8,
  } as Modification;
  const pv: Modification = { type: "add_pv", station_id: "A/1", size_kw: 150 };
  const own = [row("overload_hours_base", 10), row("overload_hours", 40), row("curtailed_energy_kwh", 0)];
  it("gives one bar per input moved, its low, high and the run's own value, widest swing first", () => {
    const rows = [
      ...own,
      row("sweep.50.overload_hours", 20),
      row("sweep.150.overload_hours", 90),
      row("efficiency.85.overload_hours", 39),
      row("efficiency.100.overload_hours", 35),
      row("duration.50.overload_hours", 48),
      row("duration.150.overload_hours", 36),
      row("profile.other.overload_hours", 70),
      row("sweep.50.overload_hours", 1, "B/2"),
    ];
    const tornado = tornadoOf(rows, "A/1", [load, store])!;
    expect(tornado.measure).toBe("overload_hours");
    expect(tornado.bars.map((b) => [b.input, b.low, b.high, b.entered, b.swing])).toEqual([
      ["size", 20, 90, 40, 70],
      ["profile", 40, 70, 40, 30],
      ["duration", 48, 36, 40, 12],
      // Entered at 80 percent, so the engine skipped that point: the low is the run's own.
      ["efficiency", 40, 35, 40, 5],
    ]);
    expect(TORNADO_INPUTS.map((i) => i.input)).toEqual(["size", "efficiency", "duration", "profile", "non_firm"]);
  });
  it("leaves a refused point empty and reads curtailed energy for a run of added PV alone", () => {
    const rows = [...own, row("sweep.50.overload_hours", 20), row("duration.50.overload_hours", 45)];
    expect(tornadoOf(rows, "A/1", [load, store])!.bars.find((b) => b.input === "duration")).toEqual({
      input: "duration",
      low: 45,
      high: null,
      entered: 40,
      swing: 5,
    });
    const pvRows = [
      ...own,
      row("sweep.50.curtailed_energy_kwh", 0),
      row("sweep.150.curtailed_energy_kwh", 900),
      row("efficiency.80.curtailed_energy_kwh", 100),
    ];
    // The rule alone: a real run of added PV has no efficiency rows, so it draws one bar and no tornado (below).
    expect(tornadoOf(pvRows, "A/1", [pv, pv])?.measure).toBe("curtailed_energy_kwh");
  });
  it("is null below two bars: a run stored before the sensitivity, a run of PV alone, another station", () => {
    expect(tornadoOf(own, "A/1", [load])).toBeNull();
    expect(tornadoOf([...own, row("sweep.50.curtailed_energy_kwh", 0)], "A/1", [pv])).toBeNull();
    expect(tornadoOf([...own, row("sweep.50.overload_hours", 20)], "B/2", [load])).toBeNull();
  });
  it("comes from the fixture's run of a load and a store, and a PV run has none", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const rowsOf = async (parts: Part[]) => {
      const spec = specOf(base, ["AREA_A/S01"], parts);
      const { run_id } = await data.submitScenario(spec);
      for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
      return { rows: (await allKpis(data, run_id))!, mods: spec.modifications ?? [] };
    };
    const both = await rowsOf([part("add_load"), part("add_storage")]);
    const tornado = tornadoOf(both.rows, "AREA_A/S01", both.mods)!;
    expect(tornado.bars.map((b) => b.input).sort()).toEqual(["duration", "efficiency", "profile", "size"]);
    const swings = tornado.bars.map((b) => b.swing);
    expect(swings).toEqual([...swings].sort((a, b) => b - a));
    const alone = await rowsOf([part("add_pv")]);
    expect(tornadoOf(alone.rows, "AREA_A/S01", alone.mods)).toBeNull();
  });
});

describe("an added load's connection figures (#1681)", () => {
  const row = (kpi: string, value: number, station_id = "A/1"): ScenarioKpiRow => ({ station_id, kpi, value });
  const load = (connection: Connection): Modification =>
    ({ type: "add_load", station_id: "A/1", size_kw: 60, profile: "flat", connection }) as Modification;
  const pv: Modification = { type: "add_pv", station_id: "A/1", size_kw: 150 };
  it("read each load part's own rows by position, its curtailment only when flexible, and nothing for a PV of a run before its firm size", () => {
    const rows = [
      row("0.add_pv.curtailed_energy_kwh", 5),
      row("1.add_load.firm_size_kw", 50),
      row("1.add_load.load_curtailed_hours", 6935),
      row(`1.add_load.${LOAD_CURTAILED}`, 69350),
      row("1.add_load.load_curtailed_share", 0.25),
      row("2.add_load.firm_size_kw", 20),
      row("2.add_load.firm_size_kw", 99, "B/2"),
    ];
    expect(loadConnectionsOf(rows, "A/1", [pv, load("flexible"), load("firm")])).toEqual([
      {
        position: 1,
        type: "add_load",
        connection: "flexible",
        firmSizeKw: 50,
        curtailedHours: 6935,
        curtailedKwh: 69350,
        curtailedShare: 0.25,
      },
      {
        position: 2,
        type: "add_load",
        connection: "firm",
        firmSizeKw: 20,
        curtailedHours: null,
        curtailedKwh: null,
        curtailedShare: null,
      },
    ]);
  });
  it("read a run of one part by its bare rows, and give nothing for a run from before the firm size", () => {
    const bare = [
      row("firm_size_kw", 0),
      row("load_curtailed_hours", 3),
      row(LOAD_CURTAILED, 9),
      row("load_curtailed_share", 0.5),
    ];
    expect(loadConnectionsOf(bare, "A/1", [load("flexible")])).toEqual([
      {
        position: 0,
        type: "add_load",
        connection: "flexible",
        firmSizeKw: 0,
        curtailedHours: 3,
        curtailedKwh: 9,
        curtailedShare: 0.5,
      },
    ]);
    expect(loadConnectionsOf([row("overload_hours", 1)], "A/1", [load("firm")])).toEqual([]);
  });
  it("read an added PV's firm size alone (#1801): no connection and no curtailment row, labelled by the PV's own row", () => {
    const rows = [
      row("0.add_pv.firm_size_kw", 30),
      row("0.add_pv.curtailed_energy_kwh", 5),
      row("1.add_load.firm_size_kw", 50),
      row("load_curtailed_hours", 7),
    ];
    const [solar, firm] = loadConnectionsOf(rows, "A/1", [pv, load("firm")]);
    expect(solar).toEqual({
      position: 0,
      type: "add_pv",
      connection: null,
      firmSizeKw: 30,
      curtailedHours: null,
      curtailedKwh: null,
      curtailedShare: null,
    });
    expect(connectionKpis(solar!)).toEqual([{ kpi: "firm_size_kw", value: 30 }]);
    expect(connectionKpiRow(solar!.type, "firm_size_kw")).toBe("What-if, pv, firm size");
    expect(connectionKpiRow(firm!.type, "firm_size_kw")).toBe("What-if, flexible, firm size");
    // A run of one PV reads its bare row; a run from before #1801 has none.
    expect(loadConnectionsOf([row("firm_size_kw", 12)], "A/1", [pv])[0]!.firmSizeKw).toBe(12);
    expect(loadConnectionsOf([row("curtailed_energy_kwh", 0)], "A/1", [pv])).toEqual([]);
  });
  it("read the storage-backed firm size after the firm size in a run with storage, and none without (#1809)", () => {
    const rows = [row("0.add_pv.firm_size_kw", 30), row("0.add_pv.storage_backed_firm_size_kw", 60)];
    const [solar] = loadConnectionsOf(rows, "A/1", [pv, load("firm")]);
    expect(solar!.storageBackedKw).toBe(60);
    expect(connectionKpis(solar!)).toEqual([
      { kpi: "firm_size_kw", value: 30 },
      { kpi: "storage_backed_firm_size_kw", value: 60 },
    ]);
    expect(connectionKpiRow("add_pv", "storage_backed_firm_size_kw")).toBe("What-if, pv, storage-backed firm size");
    expect(connectionKpiRow("add_load", "storage_backed_firm_size_kw")).toBe(
      "What-if, flexible, storage-backed firm size",
    );
    const [alone] = loadConnectionsOf([row("0.add_pv.firm_size_kw", 30)], "A/1", [pv, load("firm")]);
    expect(alone!.storageBackedKw).toBeUndefined();
    expect(connectionKpis(alone!)).toEqual([{ kpi: "firm_size_kw", value: 30 }]);
  });
  it("come from the fixture's runs with storage, never below the firm size, and a PV run alone has none (#1809)", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    for (const kind of ["add_pv", "add_load"] as const) {
      const spec = specOf(base, ["AREA_A/S01"], [part(kind), part("add_storage")]);
      const { run_id } = await data.submitScenario(spec);
      for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
      const [one] = loadConnectionsOf((await allKpis(data, run_id))!, "AREA_A/S01", spec.modifications!);
      expect(one!.storageBackedKw).toBeGreaterThanOrEqual(one!.firmSizeKw);
      expect(one!.storageBackedKw).toBeLessThanOrEqual(BOUNDS.add_pv.size_kw.maximum);
    }
    const spec = specOf(base, ["AREA_A/S01"], [part("add_pv")]);
    const { run_id } = await data.submitScenario(spec);
    for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
    const [one] = loadConnectionsOf((await allKpis(data, run_id))!, "AREA_A/S01", spec.modifications!);
    expect(one!.storageBackedKw).toBeUndefined();
  });
  it("come from the fixture's run of a PV, its firm size within the size bound, and a load's run keeps its own table", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const spec = specOf(base, ["AREA_A/S01"], [part("add_pv")]);
    const { run_id } = await data.submitScenario(spec);
    for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
    const [one, ...rest] = loadConnectionsOf((await allKpis(data, run_id))!, "AREA_A/S01", spec.modifications!);
    expect(rest).toEqual([]);
    expect(one!.type).toBe("add_pv");
    expect(one!.connection).toBeNull();
    expect(one!.firmSizeKw).toBeGreaterThanOrEqual(0);
    expect(one!.firmSizeKw).toBeLessThanOrEqual(BOUNDS.add_pv.size_kw.maximum);
  });
  it("come from the fixture's run of a flexible load, with its curve, and a firm load's run has no curtailment", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const rowsOf = async (connection: Connection) => {
      const spec = specOf(base, ["AREA_A/S01"], [part("add_load", "flat", "reverse_flow", connection)]);
      const { run_id } = await data.submitScenario(spec);
      for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
      return { rows: (await allKpis(data, run_id))!, mods: spec.modifications! };
    };
    const flexible = await rowsOf("flexible");
    const [one] = loadConnectionsOf(flexible.rows, "AREA_A/S01", flexible.mods);
    expect(one!.connection).toBe("flexible");
    expect(one!.curtailedKwh).toBeGreaterThan(0);
    expect(curveOf(flexible.rows, "AREA_A/S01", 5000)!.some((p) => (p.loadCurtailedKwh ?? 0) > 0)).toBe(true);
    const firm = await rowsOf("firm");
    expect(loadConnectionsOf(firm.rows, "AREA_A/S01", firm.mods)[0]!.curtailedKwh).toBeNull();
    expect(curveOf(firm.rows, "AREA_A/S01", 5000)!.every((p) => p.loadCurtailedKwh === null)).toBe(true);
  });
});

describe("the storage sizing hint (#1585)", () => {
  const row = (kpi: string, value: number, station_id = "A/1"): ScenarioKpiRow => ({ station_id, kpi, value });
  const flow = [row("overload_hours_base", 2), row("overload_hours", 50), row("0.add_load.added_energy_kwh", 100)];
  const sized = (power: number, energy: number) => [
    ...flow,
    row("storage_hint.power_kw", power),
    row("storage_hint.energy_kwh", energy),
    row("storage_hint.round_trip_efficiency", 0.9),
    row("storage_hint.power_kw", 1, "B/2"),
  ];
  const power = boundOf("add_storage", "power_kw").maximum!;
  const hours = boundOf("add_storage", "duration_h").maximum!;
  it("gives the sizes in MW and MWh, the duration their ratio, at the station only", () => {
    expect(storageHintOf(sized(2000, 6000), "A/1")).toEqual({
      powerMw: 2,
      energyMwh: 6,
      durationH: 3,
      efficiency: 0.9,
      beyondBounds: false,
    });
    expect(storageHintOf(sized(0, 0), "A/1")).toMatchObject({ powerMw: 0, durationH: 0, beyondBounds: false });
  });
  it("is beyond the bounds when the power or the duration is above what a run takes as added storage", () => {
    expect(storageHintOf(sized(power, power * hours), "A/1")).toMatchObject({ beyondBounds: false });
    expect(storageHintOf(sized(power * 2, power), "A/1")).toMatchObject({ beyondBounds: true });
    expect(storageHintOf(sized(1000, 1000 * hours * 2), "A/1")).toMatchObject({ beyondBounds: true });
  });
  it("gives the shortfall in MWh and no sizes when no store meets the rule", () => {
    const rows = [...flow, row("storage_hint.round_trip_efficiency", 1), row("storage_hint.recharge_short_kwh", 2500)];
    expect(storageHintOf(rows, "A/1")).toEqual({ shortMwh: 2.5 });
  });
  it("is null for a run without hint rows at the station: a run from before the hint", () => {
    expect(storageHintOf(flow, "A/1")).toBeNull();
    expect(storageHintOf(sized(1, 1), "C/3")).toBeNull();
  });
  it("leaves the compare rows and the part rows unchanged", () => {
    expect(compareRows(sized(2000, 6000), "A/1")).toEqual(compareRows(flow, "A/1"));
    expect(partRows(sized(2000, 6000), "A/1")).toEqual(partRows(flow, "A/1"));
  });
  it("comes from the fixture's run of a flat added load, and every hint row has its copy in both languages", async () => {
    const data = createFixtureData("member");
    const spec = specOf(await data.getScenarioBaseCase(), ["AREA_A/S01"], [part("add_load")]);
    const { run_id } = await data.submitScenario(spec);
    for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
    const hint = storageHintOf((await allKpis(data, run_id))!, "AREA_A/S01");
    expect(hint).toMatchObject({ efficiency: BOUNDS.add_storage.round_trip_efficiency.default });
    expect(hint && "powerMw" in hint && hint.powerMw).toBeGreaterThan(0);
    const keys = ["", ", intro", ", power", ", energy", ", duration", ", efficiency", ", beyond", ", short", ", none"];
    for (const lang of ["en", "ja"] as const)
      for (const k of [...keys, ", caveat"])
        expect(SERVED_COPY.headroom![lang]![`What-if, storage hint${k}`], `${lang} ${k}`).toBeTruthy();
  });
  it("gives the fixture's flat load larger than the year's swing a shortfall", async () => {
    const data = createFixtureData("member");
    const big = { ...part("add_load"), values: { ...values, size_kw: String(boundOf("add_load", "size_kw").maximum) } };
    const { run_id } = await data.submitScenario(specOf(await data.getScenarioBaseCase(), ["AREA_A/S01"], [big]));
    for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
    expect(storageHintOf((await allKpis(data, run_id))!, "AREA_A/S01")).toMatchObject({
      shortMwh: expect.any(Number) as number,
    });
  });
});

/** A comparison row of one other run in the shared cases' shape (tests/fixtures/scenario_compare_cases.json): first, second and their difference. */
type Paired<R> = Omit<R, "values" | "differences"> & {
  first: number | null;
  second: number | null;
  difference: number | null;
};
const paired = <R extends CompareRunsRow | CompareRunsPartRow>({ values, differences, ...rest }: R) => ({
  ...rest,
  first: values[0] ?? null,
  second: values[1] ?? null,
  difference: differences[0] ?? null,
});

describe("a scenario comparison's rows (#1488)", () => {
  const base = { model_name: "m", alias: "champion" as const, weather_year: 2024 };
  const kpis = (pairs: [string, number][], station = "A/1"): ScenarioKpiRow[] =>
    pairs.map(([kpi, value]) => ({ station_id: station, kpi, value }));
  const pv = kpis([
    ["reverse_flow_hours_base", 100],
    ["reverse_flow_hours", 300],
    ["overload_hours_base", 20],
    ["overload_hours", 20],
  ]);
  const bigger = kpis([
    ["reverse_flow_hours_base", 100],
    ["reverse_flow_hours", 250],
    ["overload_hours_base", 20],
    ["overload_hours", 45],
    ["0.add_storage.charged_energy_kwh", 900],
  ]);

  it("set the second's difference from the first, signed, beside the first run's year without the project", () => {
    const rows = compareRuns({ kpis: pv, base_case: base }, [{ kpis: bigger, base_case: { ...base } }], "A/1")!;
    expect(rows.find((r) => r.kpi === "reverse_flow_hours")).toEqual({
      kpi: "reverse_flow_hours",
      base: 100,
      values: [300, 250],
      differences: [-50],
    });
    expect(rows.find((r) => r.kpi === "overload_hours")!.differences).toEqual([25]);
    const swapped = compareRuns({ kpis: bigger, base_case: base }, [{ kpis: pv, base_case: base }], "A/1")!;
    expect(swapped.find((r) => r.kpi === "reverse_flow_hours")!.differences).toEqual([50]);
  });
  it("leave a KPI one run lacks empty on that side and in the difference, never zero", () => {
    for (const [a, b, side] of [
      [pv, bigger, 0],
      [bigger, pv, 1],
    ] as const) {
      const row = compareRuns({ kpis: a, base_case: base }, [{ kpis: b, base_case: base }], "A/1")!.find(
        (r) => r.kpi === "charged_energy_kwh",
      )!;
      expect(row.values[side]).toBeNull();
      expect(row.differences).toEqual([null]);
      expect(row.values[1 - side]).toBe(900);
    }
  });
  it("set a third run beside them, each other run less the first, a side the first lacks null in every difference (#2062)", () => {
    const third = kpis([
      ["reverse_flow_hours_base", 100],
      ["reverse_flow_hours", 320],
      ["0.add_storage.charged_energy_kwh", 400],
    ]);
    const runs = [pv, bigger, third].map((k) => ({ kpis: k, base_case: base }));
    const rows = compareRuns(runs[0]!, runs.slice(1), "A/1")!;
    expect(rows.find((r) => r.kpi === "reverse_flow_hours")).toEqual({
      kpi: "reverse_flow_hours",
      base: 100,
      values: [300, 250, 320],
      differences: [-50, 20],
    });
    expect(rows.find((r) => r.kpi === "overload_hours")).toMatchObject({
      values: [20, 45, null],
      differences: [25, null],
    });
    expect(rows.find((r) => r.kpi === "charged_energy_kwh")).toMatchObject({
      values: [null, 900, 400],
      differences: [null, null],
    });
    // Every run must name the first's base case: one other on another is no table.
    expect(
      compareRuns(runs[0]!, [runs[1]!, { kpis: third, base_case: { ...base, weather_year: 2023 } }], "A/1"),
    ).toBeNull();
    expect(compareRunParts(runs[0]!, [runs[1]!, { kpis: third, base_case: null }], "A/1")).toBeNull();
    expect(compareRuns(runs[0]!, [], "A/1")).toBeNull();
  });
  it("have no rows at a station neither run names", () => {
    expect(compareRuns({ kpis: pv, base_case: base }, [{ kpis: bigger, base_case: base }], "B/2")).toEqual([]);
  });
  it("pair a combined project's parts by position, kind and KPI, a part one run lacks null on that side, never zero", () => {
    const combined = kpis([
      ["reverse_flow_hours_base", 100],
      ["reverse_flow_hours", 280],
      ["0.add_pv.added_energy_kwh", 5000],
      ["1.add_storage.charged_energy_kwh", 700],
    ]);
    const other = kpis([
      ["reverse_flow_hours_base", 100],
      ["reverse_flow_hours", 260],
      ["0.add_pv.added_energy_kwh", 6000],
      ["1.add_load.added_energy_kwh", 900],
    ]);
    expect(compareRunParts({ kpis: combined, base_case: base }, [{ kpis: other, base_case: base }], "A/1")).toEqual([
      { position: 0, type: "add_pv", kpi: "added_energy_kwh", values: [5000, 6000], differences: [1000] },
      { position: 1, type: "add_load", kpi: "added_energy_kwh", values: [null, 900], differences: [null] },
      { position: 1, type: "add_storage", kpi: "charged_energy_kwh", values: [700, null], differences: [null] },
    ]);
    // A third run's part pairs by position, kind and KPI alike.
    const runs = [combined, other, combined].map((k) => ({ kpis: k, base_case: base }));
    expect(compareRunParts(runs[0]!, runs.slice(1), "A/1")!.map((p) => [p.values, p.differences])).toEqual([
      [
        [5000, 6000, 5000],
        [1000, 0],
      ],
      [
        [null, 900, null],
        [null, null],
      ],
      [
        [700, null, 700],
        [null, 0],
      ],
    ]);
    // A run of one part has no part rows: its own KPIs are its compare rows.
    expect(compareRunParts({ kpis: pv, base_case: base }, [{ kpis: bigger, base_case: base }], "A/1")).toEqual([]);
    expect(compareRunParts({ kpis: combined, base_case: base }, [{ kpis: other, base_case: null }], "A/1")).toBeNull();
  });
  it("are no table on different base cases, or when a run names none", () => {
    const other = [
      { ...base, weather_year: 2023 },
      { ...base, model_name: "n" },
      { ...base, alias: "challenger" },
      null,
    ];
    for (const b of other)
      expect(compareRuns({ kpis: pv, base_case: base }, [{ kpis: bigger, base_case: b }], "A/1")).toBeNull();
  });
});

describe("a KPI's change (#1689)", () => {
  it("carries + or the true minus off zero and no sign at zero, in either language", () => {
    for (const lang of ["en", "ja"] as const) {
      const t = createI18n(SERVED_COPY, {}, lang).getFixedT(lang, "headroom");
      const { change } = figuresOf(t, lang);
      const kwh = t("What-if, unit, energy");
      expect(change(1234.4, "added_energy_kwh")).toBe(`+1,234 ${kwh}`);
      expect(change(-12, "added_energy_kwh")).toBe(`−12 ${kwh}`);
      expect(change(0.3, "added_energy_kwh")).toBe(`0 ${kwh}`);
      expect(change(-0.3, "added_energy_kwh")).toBe(`0 ${kwh}`);
      expect(change(-3, "overload_hours")).toBe(`−3 ${t("What-if, unit, hours")}`);
    }
  });
});

describe("the focus when a comparison ends", () => {
  type Status = ScenarioRunListed["status"];
  const listed = (run_id: string, status: Status = "succeeded", station = "A/1"): ScenarioRunListed => ({
    run_id,
    status,
    spec_hash: run_id,
    created_at: "2026-12-01T00:00:00Z",
    updated_at: "2026-12-01T00:00:00Z",
    modifications: [{ type: "add_pv", station_id: station, size_kw: 1000 }],
    base_case: null,
    display_name: null,
    base_case_current: null,
    base_built_on: null,
    own: true,
  });
  it("goes to the second pick's tick while the list draws it", () => {
    expect(focusAfterCompare(["a", "b"], [listed("a"), listed("b")], "A/1")).toBe("b");
  });
  it("never ticks a cancelled run for a comparison, as it never ticks one that has not succeeded (#2189)", () => {
    expect(
      (["succeeded", "cancelled", "failed", "running"] as const).map((s) => tickable(listed("a", s), "A/1")),
    ).toEqual([true, false, false, false]);
    expect(focusAfterCompare(["a", "b"], [listed("a"), listed("b", "cancelled")], "A/1")).toBe("a");
  });
  it("goes to the last pick's tick of three, else the one before it (#2062)", () => {
    expect(focusAfterCompare(["a", "b", "c"], [listed("a"), listed("b"), listed("c")], "A/1")).toBe("c");
    expect(focusAfterCompare(["a", "b", "c"], [listed("a"), listed("b"), listed("c", "failed")], "A/1")).toBe("b");
    expect(focusAfterCompare(["a", "b", "c"], [listed("a")], "A/1")).toBe("a");
  });
  it("goes to the first pick's tick when the second has none: gone, not succeeded, or at another station", () => {
    for (const second of [[], [listed("b", "failed")], [listed("b", "succeeded", "B/2")]])
      expect(focusAfterCompare(["a", "b"], [listed("a"), ...second], "A/1")).toBe("a");
  });
  it("is the heading, null, when neither pick has a tick, or there are no picks", () => {
    expect(focusAfterCompare(["a", "b"], [listed("a"), listed("b")], "B/2")).toBeNull();
    expect(focusAfterCompare([], [listed("a")], "A/1")).toBeNull();
  });
});

describe("the comparison's ticks (#2062)", () => {
  it("keep up to three in the order ticked, a fourth dropping the oldest, and a second tick unticks", () => {
    const ticked = ["a", "b", "c", "d"].reduce<string[][]>(
      (all, id) => [...all, nextPicks(all[all.length - 1] ?? [], id)],
      [],
    );
    expect(ticked).toEqual([["a"], ["a", "b"], ["a", "b", "c"], ["b", "c", "d"]]);
    expect(nextPicks(["a", "b", "c"], "b")).toEqual(["a", "c"]);
  });
});

describe("the run shown (#1726)", () => {
  it("takes its parts from the run's own status answer when the list holds no page of runs", async () => {
    const data = createFixtureData("member");
    const spec = specOf(await data.getScenarioBaseCase(), ["A/1"], [part("add_pv"), part("add_load")]);
    const { run_id } = await data.submitScenario(spec);
    const run = await data.getScenarioRun(run_id);
    const listed: ScenarioRunListed[] = []; // "My scenarios" has not loaded the run: a reload, a later page, a colleague's run
    expect(listed.find((r) => r.run_id === run_id)).toBeUndefined();
    expect(run.base_case).toEqual(spec.base_case);
    expect(shownParts(null, run, "A/1")).toEqual(spec.modifications);
    expect(shownParts(null, run, "B/2")).toEqual([]); // the parts at the station shown only
  });
  it("keeps the parts submitted or re-opened, and names none before the status is read", () => {
    const submitted = specOf(
      { model_name: "m", alias: "champion", weather_year: 2024 },
      ["A/1"],
      [part("add_pv")],
    ).modifications!;
    expect(shownParts(submitted, undefined, "A/1")).toEqual(submitted);
    expect(shownParts(null, undefined, "A/1")).toEqual([]);
  });
});

describe("multi-site screening (#1940)", () => {
  const base = { model_name: "m", alias: "champion" as const, weather_year: 2024 };
  it("submits the same parts, in the same order, at every station, the inspector's first", () => {
    const spec = specOf(base, ["A/1", "B/2", "C/3"], [part("add_pv"), part("add_storage")]);
    expect(spec.modifications!.map((m) => [m.station_id, m.type])).toEqual(
      ["A/1", "B/2", "C/3"].flatMap((s) => [
        [s, "add_pv"],
        [s, "add_storage"],
      ]),
    );
    expect(stationsOf(spec.modifications)).toEqual(["A/1", "B/2", "C/3"]);
    // each station's parts are the one-station spec's, so a re-opened run and the result read them alike
    for (const s of ["A/1", "B/2", "C/3"])
      expect(shownParts(spec.modifications!, undefined, s)).toEqual(
        specOf(base, [s], [part("add_pv"), part("add_storage")]).modifications,
      );
  });
  it("takes the inspector's station and at most nine more: the hourly serving bound", () => {
    expect(STATIONS_MAX).toBe(10);
  });
  it("refuses more custom profiles than one spec carries before Run, at the first custom part, and the API's 422 stays the authority", () => {
    const custom: Part = { ...part("add_load"), profile: "custom", shape_kw: [1, 2] };
    expect(CUSTOM_PROFILES_MAX).toBe(8);
    expect(blockers([part("add_pv"), custom], CUSTOM_PROFILES_MAX)).toEqual([]);
    expect(blockers([part("add_pv"), custom], CUSTOM_PROFILES_MAX + 1)).toEqual([{ position: 1, profiles: 9 }]);
    expect(blockers([custom, custom], 5)).toEqual([{ position: 0, profiles: 10 }]);
    expect(blockers([part("add_pv")], STATIONS_MAX)).toEqual([]);
  });
});

describe("area screening (#2022)", () => {
  const unit = (key: string, area: string, rankingEligible = true) => ({ key, area, rankingEligible });
  const units = [unit("A/1", "A"), unit("A/2", "A", false), unit("B/1", "B"), unit("A/3", "A"), unit("A/4", "A")];
  it("takes every counted unit of the focus's area, the focus first, then the bundle's order", () => {
    expect(areaStations(units, "A/3")).toEqual(["A/3", "A/1", "A/4"]);
    expect(areaStations(units, "B/1")).toEqual(["B/1"]);
    // a focus not counted is still screened first, as the inspector's station; one the bundle lacks is alone
    expect(areaStations(units, "A/2")).toEqual(["A/2", "A/1", "A/3", "A/4"]);
    expect(areaStations(units, "Z/9")).toEqual(["Z/9"]);
  });
  it("refuses a custom-profile load or a schedule store before Run, in place of the profile-count refusal", () => {
    const custom: Part = { ...part("add_load"), profile: "custom", shape_kw: [1, 2] };
    const schedule: Part = { ...part("add_storage"), dispatch: "schedule", schedule_kw: [1, -1] };
    expect(blockers([custom, schedule], 2500, true)).toEqual([
      { position: 0, area: "shape_kw" },
      { position: 1, area: "schedule_kw" },
    ]);
    // a file not yet chosen is refused once, for the area: no file problem besides it
    expect(blockers([{ ...custom, shape_kw: undefined }], 2500, true)).toEqual([{ position: 0, area: "shape_kw" }]);
    expect(blockers([part("add_load"), part("add_pv")], 2500, true)).toEqual([]);
  });
  it("takes an arbitrage store's one price file for the whole run (#2118): no area refusal, and none needed (#2102), a bad one blocking", () => {
    const arbitrage: Part = { ...part("add_storage"), dispatch: "arbitrage" };
    expect(blockers([{ ...arbitrage, price_yen_per_kwh: [5, 30] }], 2500, true)).toEqual([]);
    // with no file the stores trade their areas' JEPX price
    expect(blockers([arbitrage], 2500, true)).toEqual([]);
    expect(blockers([arbitrage, arbitrage], 2500, true)).toEqual([]);
    expect(blockers([{ ...arbitrage, price_yen_per_kwh: [5, 30] }, arbitrage], 2500, true)).toEqual([]);
    // a file with problems blocks, at the first store, whose file is the run's
    const bad = {
      name: "p.csv",
      header: false,
      rows: 0,
      peakHour: null,
      problems: [{ row: 2, rule: "above" as const }],
    };
    expect(blockers([{ ...arbitrage, upload: bad }, arbitrage], 2500, true)).toEqual([
      { position: 0, file: "price_yen_per_kwh" },
    ]);
  });
  it("names the area only for a run at every counted unit of it", () => {
    expect(areaScreened(units, ["A/4", "A/1", "A/3"])).toBe("A");
    expect(areaScreened(units, ["A/1", "A/2", "A/3", "A/4"])).toBe("A"); // one not counted beside them
    expect(areaScreened(units, ["A/1", "A/3"])).toBeNull(); // A/4 missing: a multi-site screening
    expect(areaScreened(units, ["A/1", "A/3", "A/4", "B/1"])).toBeNull(); // two areas
    expect(areaScreened(units, ["B/1"])).toBeNull(); // one station
  });
  it("shows the first STATIONS_MAX rows in the API's order until Show all, then every row", () => {
    const rows = Array.from({ length: STATIONS_MAX + 2 }, (_, i) => `S${i}`);
    expect(rowsShown(rows, false)).toEqual(rows.slice(0, STATIONS_MAX));
    expect(rowsShown(rows, true)).toEqual(rows);
    expect(rowsShown(rows.slice(0, 3), false)).toEqual(rows.slice(0, 3));
  });
});

describe("the firm-size layer (#2034)", () => {
  const units = ["A/1", "A/2", "A/3", "A/4", "B/1"].map((key) => ({ key }));
  const row = (station_id: string, counted: boolean, value: number | null) => ({ station_id, counted, value });
  const firmLayer = (u: typeof units, rows: ReturnType<typeof row>[]) => screeningFill(u, rows, "firm");
  it("colours a counted row, hatches one not counted or with no firm size, and leaves a unit outside the run neutral", () => {
    const { values, noValue, cap } = firmLayer(units, [
      row("B/1", true, 70), // the rows in the API's order, not the units'
      row("A/1", true, 50),
      row("A/2", false, 900), // not counted: hatched, its figure never coloured nor the cap
      row("A/3", true, null), // no firm size: hatched
    ]);
    expect(Array.from(values.slice(0, 2))).toEqual([50, Number.NaN]);
    expect(values[4]).toBe(70);
    expect(Number.isNaN(values[2]!) && Number.isNaN(values[3]!)).toBe(true);
    expect(noValue).toEqual([false, true, true, false, false]); // A/4 is outside the run: neutral, not hatched
    expect(cap).toBe(70);
  });
  it("gives a cap of 0 for a run of zeros, or with nothing counted", () => {
    const zeros = firmLayer(units, [row("A/1", true, 0), row("A/3", true, 0)]);
    expect(zeros.cap).toBe(0);
    expect([zeros.values[0], zeros.values[2]]).toEqual([0, 0]);
    expect(zeros.noValue.some(Boolean)).toBe(false);
    expect(firmLayer(units, [row("A/1", false, 10)]).cap).toBe(0);
  });
  it("comes from the fixture's area screening with firm sizes that span a range", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const { units: all } = await data.getBundle();
    const focus = all.find((u) => u.rankingEligible)!.key;
    const spec = specOf(base, areaStations(all, focus), [part("add_load")]);
    const { run_id } = await data.submitScenario(spec);
    for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
    const { stations } = await data.getScenarioStations(run_id, "firm_size_kw");
    const { values, cap } = screeningFill(
      all,
      stations.map((s) => ({ ...s, value: s.firm_size_kw })),
      "firm",
    );
    const counted = stations.filter((s) => s.counted && s.firm_size_kw !== null).map((s) => s.firm_size_kw!);
    expect(new Set(counted).size).toBeGreaterThan(1);
    expect(cap).toBe(Math.max(...counted));
    expect(cap).toBeGreaterThan(0);
    expect(Array.from(values).filter(Number.isFinite)).toHaveLength(counted.length);
  });
});

describe("the revenue layer (#2073)", () => {
  const units = ["A/1", "A/2", "A/3", "A/4", "A/5", "B/1"].map((key) => ({ key }));
  const row = (station_id: string, counted: boolean, value: number | null) => ({ station_id, counted, value });
  it("hatches a row not counted, with no revenue or with a revenue below zero; the cap is the largest counted revenue", () => {
    const { values, noValue, cap } = screeningFill(
      units,
      [
        row("A/1", true, 4000),
        row("A/2", false, 90000), // not counted: hatched, never the cap
        row("A/3", true, null), // no revenue, as in a no market price area
        row("A/4", true, -50), // below zero
        row("B/1", true, 0),
      ],
      "revenue",
    );
    expect(noValue).toEqual([false, true, true, true, false, false]); // A/5 is outside the run: neutral
    expect([values[0], values[5]]).toEqual([4000, 0]);
    expect(Number.isNaN(values[3]!) && Number.isNaN(values[4]!)).toBe(true);
    expect(cap).toBe(4000);
  });
  it("gives a cap of 0 for a run whose revenues are all zero, and colours a firm size below zero no differently", () => {
    const zeros = screeningFill(units, [row("A/1", true, 0), row("A/2", true, 0)], "revenue");
    expect(zeros.cap).toBe(0);
    expect(zeros.noValue.some(Boolean)).toBe(false);
    expect(screeningFill(units, [row("A/1", true, -5)], "firm").noValue[0]).toBe(false);
  });
});

describe("screenOrders (#2022, #2073)", () => {
  const kpis = ["overload_hours", "overload_energy_kwh", "reverse_flow_hours", "curtailed_energy_kwh"];
  it("offers the revenue first for an arbitrage store, the firm size first for an added load, the constraint KPIs alone for a peak shave", () => {
    expect(screenOrders({ type: "add_storage", dispatch: "arbitrage" })).toEqual(["arbitrage_revenue_yen", ...kpis]);
    expect(screenOrders({ type: "add_load" })).toEqual(["firm_size_kw", ...kpis]);
    expect(screenOrders({ type: "add_storage", dispatch: "peak_shave" })).toEqual(kpis);
    expect(screenOrders(undefined)).toEqual(kpis);
  });
});

describe("the focus when a part is added or removed (#1698)", () => {
  it("goes to the new part after an add, from one part and from two", () => {
    expect(focusAfterParts("add", 1, 1)).toBe(1);
    expect(focusAfterParts("add", 2, 2)).toBe(2);
  });
  it("goes to the part now at the removed position of three, else the one before it", () => {
    expect([0, 1, 2].map((p) => focusAfterParts("remove", p, 3))).toEqual([0, 1, 1]);
  });
  it("goes to the one part left when either of two is removed", () => {
    expect([0, 1].map((p) => focusAfterParts("remove", p, 2))).toEqual([0, 0]);
  });
});

describe("the compare view's rows", () => {
  // The case table the result file is held to as well (tests/unit/test_api_scenario_runs.py), so the tab and the file pair the KPIs alike.
  const { cases } = JSON.parse(
    readFileSync(join(__dirname, "../../../../tests/fixtures/scenario_compare_cases.json"), "utf8"),
  ) as {
    cases: {
      name: string;
      station: string;
      rows: [string, string, number][];
      want: CompareRow[];
      parts: PartRow[];
      modifications?: Modification[];
      connections?: { position: number; type: string; connection: string | null; kpi: string; scenario: number }[];
    }[];
  };
  const rowsOf = (c: (typeof cases)[number]): ScenarioKpiRow[] =>
    c.rows.map(([station_id, kpi, value]) => ({ station_id, kpi, value }));
  it("pair a KPI with its base, show one without a base alone, read a modification's own KPI by its name, and keep the station's rows only", () => {
    expect(cases.length).toBeGreaterThan(0);
    for (const c of cases) {
      expect(compareRows(rowsOf(c), c.station), c.name).toEqual(c.want);
      expect(partRows(rowsOf(c), c.station), c.name).toEqual(c.parts);
    }
  });
  it("pair two runs as the comparison file's compare_runs and compare_run_parts do (#1767), one other run's row today's first, second and difference", () => {
    const { pairs } = JSON.parse(
      readFileSync(join(__dirname, "../../../../tests/fixtures/scenario_compare_cases.json"), "utf8"),
    ) as {
      pairs: {
        name: string;
        station: string;
        first: { base_case: BaseCase; rows: [string, string, number][] };
        second: { base_case: BaseCase; rows: [string, string, number][] };
        want: Paired<CompareRunsRow>[] | null;
        parts: Paired<CompareRunsPartRow>[] | null;
      }[];
    };
    expect(pairs.length).toBeGreaterThanOrEqual(4);
    for (const p of pairs) {
      const [a, b] = [p.first, p.second].map((s) => ({
        kpis: s.rows.map(([station_id, kpi, value]) => ({ station_id, kpi, value })),
        base_case: s.base_case,
      })) as [ComparedRun, ComparedRun];
      expect(compareRuns(a, [b], p.station)?.map(paired) ?? null, p.name).toEqual(p.want);
      expect(compareRunParts(a, [b], p.station)?.map(paired) ?? null, p.name).toEqual(p.parts);
      // Every row of one other run has exactly two values and one difference.
      for (const r of [...(compareRuns(a, [b], p.station) ?? []), ...(compareRunParts(a, [b], p.station) ?? [])])
        expect([r.values.length, r.differences.length], p.name).toEqual([2, 1]);
    }
  });
  it("read each added load's connection rows as the result file's connection_rows does (#1694)", () => {
    expect(cases.filter((c) => (c.connections ?? []).length > 0).length).toBeGreaterThan(2);
    for (const c of cases) {
      // The fixture leaves out each modification's station_id, the case's station, so C16b's sniff reads no station key beside a number.
      const mods = (c.modifications ?? []).map((m) => ({ ...m, station_id: c.station }));
      const got = loadConnectionsOf(rowsOf(c), c.station, mods).flatMap((l) =>
        connectionKpis(l).map(({ kpi, value }) => ({
          position: l.position,
          type: l.type,
          connection: l.connection,
          kpi,
          scenario: value,
        })),
      );
      expect(got, c.name).toEqual(c.connections ?? []);
    }
  });
  it("leave a run of one part's rows as they were, and show each part's own KPIs for two parts", () => {
    expect(cases.filter((c) => c.parts.length === 0).length).toBeGreaterThan(0);
    for (const c of cases.filter((c) => c.parts.length > 0)) {
      expect(
        c.want.every((r) => !["added_energy_kwh", "charged_energy_kwh"].includes(r.kpi)),
        c.name,
      ).toBe(true);
      expect(
        c.parts.some((p) => p.position > 0),
        c.name,
      ).toBe(true);
    }
  });
  it("change the curtailed energy with the order, as the composition rule says: a store listed before the PV lowers it", () => {
    const curtailed = (start: string) => {
      const c = cases.find((x) => x.name.startsWith(start))!;
      const scenario = compareRows(rowsOf(c), c.station).find((r) => r.kpi === "curtailed_energy_kwh")!.scenario;
      const own = partRows(rowsOf(c), c.station).find((p) => p.type === "add_pv" && p.kpi === "curtailed_energy_kwh")!;
      expect(own.scenario).toBe(scenario); // the PV is the only part that curtails: the scenario's sum is its own
      return scenario;
    };
    expect(curtailed("the same two parts, storage then PV")).toBeLessThan(curtailed("two parts, PV then storage"));
  });
  it("label and unit every KPI from a copy row in both languages", () => {
    for (const lang of ["en", "ja"] as const) {
      const i18n = createI18n(SERVED_COPY, {}, lang);
      for (const key of [
        ...KPIS.map((k) => `What-if, kpi, ${k}`),
        "What-if, unit, hours",
        "What-if, unit, energy",
        "What-if, column, base",
        "What-if, column, scenario",
        "What-if, column, change",
        "What-if, download, csv",
        "What-if, download, geojson",
        "What-if, file, title",
        "What-if, part",
        "What-if, add part",
        "What-if, remove part",
        "What-if, order",
        "What-if, file, part",
        "What-if, curve",
        "What-if, curve, intro",
        "What-if, curve, size",
        "What-if, curve, entered",
        "What-if, curve, overload",
        "What-if, curve, curtailed",
        "What-if, curve, none",
        "What-if, unit, energy, large",
        "What-if, hourly",
        "What-if, hourly, intro",
        "What-if, hourly, no margin",
        "What-if, hourly, duration",
        "What-if, hourly, heat map",
        "What-if, hourly, months",
        "What-if, hourly, months, with",
        "What-if, hourly, month",
        "What-if, hourly, highest",
        "What-if, hourly, lowest",
        "What-if, hourly, margin",
        "What-if, hourly, different base case",
        "What-if, hourly, not served",
      ])
        expect(i18n.exists(key, { ns: "headroom" }), `${key} ${lang}`).toBe(true);
      expect(i18n.exists("Inspector, tab, whatif", { ns: "workbench" })).toBe(true);
    }
  });
  it("no row the tab draws names a verdict or the external term", () => {
    const text = Object.entries(SERVED_COPY.headroom!.en!)
      .filter(([k]) => k.startsWith("What-if"))
      .map(([, v]) => v)
      .join(" ");
    expect(text).not.toMatch(/\b(fits|OK|recommended|suitable|passes)\b|hosting capacity/i);
  });
});

describe("the hourly result (#1564)", () => {
  const served = { model_name: "m", alias: "champion" as const, weather_year: 2024 };
  const net = Float32Array.from({ length: HOURS }, (_, h) => (h % 24) - 12);
  const delta = (kw: number) => ({
    net_flow_kw: Array.from({ length: HOURS }, () => kw),
    operating_margin: 0.9,
    baseCase: served,
    current: true as boolean | null,
  });

  it("adds the run's delta in kW to the year in MW, and puts the margin at operating_margin times C", () => {
    const r = hourlyWithProject({ net, baseCase: served, capacityMw: 20 }, delta(1500))!;
    expect(r.without[5]).toBe(net[5]);
    expect(r.with[5]).toBeCloseTo(net[5]! + 1.5, 5);
    expect(r.marginMw).toBeCloseTo(18, 9);
  });
  it("adds nothing to a year of another base case", () => {
    const other = { ...delta(1500), baseCase: { ...served, weather_year: 2023 } };
    expect(hourlyWithProject({ net, baseCase: served, capacityMw: 20 }, other)).toBeNull();
    expect(hourlyWithProject({ net, baseCase: served, capacityMw: 20 }, { ...delta(1), baseCase: null })).toBeNull();
  });
  it("adds nothing to a year of a newer build than the run was screened on, and reads a run that records no build as before (#1742)", () => {
    const base = { net, baseCase: served, capacityMw: 20 };
    expect(hourlyWithProject(base, { ...delta(1500), current: false })).toBeNull();
    expect(hourlyWithProject(base, { ...delta(1500), current: true })!.with[5]).toBeCloseTo(net[5]! + 1.5, 5);
    expect(hourlyWithProject(base, { ...delta(1500), current: null })!.with[5]).toBeCloseTo(net[5]! + 1.5, 5);
  });
  it("has no margin where the station has no operating capacity", () => {
    expect(hourlyWithProject({ net, baseCase: served, capacityMw: null }, delta(1500))!.marginMw).toBeNull();
  });
  it("gives the twelve months, April first, each with its highest and lowest without and with the project", () => {
    const r = hourlyWithProject({ net, baseCase: served, capacityMw: 20 }, delta(2000))!;
    const months = monthlyExtremes(r.without, r.with);
    expect(months).toHaveLength(12);
    expect(months[0]!.firstHour).toBe(0);
    expect(months[1]!.firstHour).toBe(30 * 24); // 1 May follows April's 30 days
    expect(months[11]!.firstHour).toBe(HOURS - 31 * 24); // March's 31 days close the year
    for (const m of months) {
      expect([m.maxWithout, m.minWithout]).toEqual([11, -12]);
      expect([m.maxWith, m.minWith]).toEqual([13, -10]);
    }
  });
  it("draws two equal curves for an empty delta", () => {
    const r = hourlyWithProject({ net, baseCase: served, capacityMw: 20 }, delta(0))!;
    expect([...windowDuration(r.with, [0, HOURS - 1])]).toEqual([...windowDuration(r.without, [0, HOURS - 1])]);
  });
  it("is served by the fixture for a succeeded run, with its own margin, and refused before it succeeds", async () => {
    const data = createFixtureData("member");
    const key = (await data.getBundle()).units[0]!.key;
    const base = await data.getScenarioBaseCase();
    const { run_id } = await data.submitScenario({
      base_case: base,
      modifications: [{ type: "add_load", station_id: key, size_kw: 1000, profile: "flat", connection: "firm" }],
    });
    expect(await data.getScenarioHourly(run_id, key).catch((e: unknown) => (e as ApiError).status)).toBe(409);
    while ((await data.getScenarioRun(run_id)).status !== "succeeded");
    const h = await data.getScenarioHourly(run_id, key);
    expect(h.net_flow_kw).toHaveLength(HOURS);
    expect(new Set(h.net_flow_kw)).toEqual(new Set([1000]));
    expect(h.operating_margin).toBeGreaterThan(0);
  });
});

describe("the limiting hour (#1625)", () => {
  const year = (w: number[], marginMw: number | null = 10) => ({
    without: Float32Array.from(w, (v) => v - 1),
    with: Float32Array.from(w),
    marginMw,
  });

  it("names the forward side, the hour of least slack and the first hour past the margin", () => {
    const r = limitingHour(year([2, 11, -3, 12, 4]))!;
    expect(r).toEqual({
      side: "forward",
      hour: 3,
      withMw: 12,
      withoutMw: 11,
      marginMw: 10,
      slackMw: -2,
      firstPastHour: 1,
    });
  });
  it("names the reverse side when the year goes nearest the margin below zero", () => {
    const r = limitingHour(year([2, 5, -9, -4, 3]))!;
    expect([r.side, r.hour, r.slackMw, r.firstPastHour]).toEqual(["reverse", 2, 1, null]);
  });
  it("gives a tie to the earlier hour", () => {
    const r = limitingHour(year([1, 8, -8, 8]))!;
    expect([r.side, r.hour]).toEqual(["forward", 1]);
  });
  it("skips the hours that are not finite", () => {
    const r = limitingHour(year([Number.NaN, 3, Number.POSITIVE_INFINITY, 15, Number.NaN]))!;
    expect([r.side, r.hour, r.slackMw, r.firstPastHour]).toEqual(["forward", 3, -5, 3]);
    expect(limitingHour(year([Number.NaN, Number.NaN]))).toBeNull();
  });
  it("is null with no margin", () => {
    expect(limitingHour(year([1, 2, 3], null))).toBeNull();
  });
  it("has no first hour past a margin the year never passes", () => {
    const r = limitingHour(year([1, 9.5, 2]))!;
    expect([r.side, r.hour, r.firstPastHour]).toEqual(["forward", 1, null]);
    expect(r.slackMw).toBeCloseTo(0.5, 6);
  });
});

describe("the month-by-hour headroom (#1659)", () => {
  // Net flow with the project: the month from April (0 to 11) plus the hour of the day over 100, so a cell's value names its own month and hour.
  const flow = Float32Array.from({ length: HOURS }, (_, h) => {
    const d = new Date(Date.UTC(2024, 3, 1) + h * 3_600_000);
    return ((d.getUTCMonth() + 9) % 12) + d.getUTCHours() / 100;
  });
  const year = (w: Float32Array, marginMw: number | null = 10) => ({ without: w, with: w, marginMw });

  it("runs its months April to March and its hours of the day from midnight JST", () => {
    const g = monthHourHeadroom(year(flow))!;
    expect(g.load).toHaveLength(12);
    for (const row of g.load) expect(row).toHaveLength(24);
    expect(g.load[0]![0]).toBeCloseTo(10, 5); // April, 00:00: hour 0 of the fiscal year
    expect(g.reverse[11]![23]).toBeCloseTo(10 + 11.23, 5); // March, 23:00: the year's last hour
    expect(g.load[1]![9]).toBeCloseTo(10 - 1.09, 5);
  });
  it("keeps each cell's least slack over the month's days and counts the days past the margin", () => {
    const w = flow.slice();
    w[24 * 3 + 14] = 13; // April 4th, 14:00, 3 MW past a 10 MW margin forward
    w[24 * 9 + 14] = 12;
    w[24 * 5 + 2] = -10.5; // April 6th, 02:00, past it on the reverse side
    const g = monthHourHeadroom(year(w))!;
    expect(g.load[0]![14]).toBeCloseTo(-3, 5);
    expect(g.pastDays.load[0]![14]).toBe(2);
    expect(g.reverse[0]![2]).toBeCloseTo(-0.5, 5);
    expect(g.pastDays.reverse[0]![2]).toBe(1);
    expect(g.pastDays.load[0]![2]).toBe(0);
  });
  it("skips an hour that is not finite and leaves a cell with none empty, never zero", () => {
    const w = flow.slice();
    for (let d = 0; d < 30; d++) w[d * 24 + 7] = Number.NaN; // every April 07:00
    w[24 + 8] = Number.POSITIVE_INFINITY;
    const g = monthHourHeadroom(year(w))!;
    expect(g.load[0]![7]).toBeNaN();
    expect(g.reverse[0]![7]).toBeNaN();
    expect(g.pastDays.load[0]![7]).toBe(0);
    expect(g.load[0]![8]).toBeCloseTo(10 - 0.08, 5);
  });
  it("has on each side the limiting hour's slack as its least cell when that side limits", () => {
    for (const shift of [9, -9.5]) {
      const w = Float32Array.from(flow, (v, h) => v + (h === 5000 ? shift : 0) - 6);
      const limit = limitingHour(year(w))!;
      const g = monthHourHeadroom(year(w))!;
      const least = Math.min(...g[limit.side === "forward" ? "load" : "reverse"].flat());
      expect(least).toBeCloseTo(limit.slackMw, 5);
    }
  });
  it("is null with no margin", () => {
    expect(monthHourHeadroom(year(flow, null))).toBeNull();
  });
  it("has its copy rows in both languages", () => {
    for (const lang of ["en", "ja"] as const)
      for (const k of ["", ", intro", ", forward", ", reverse", ", past", ", past, read"])
        expect(SERVED_COPY.headroom![lang]![`What-if, monthhour${k}`], `${lang} ${k}`).toBeTruthy();
  });
});

describe("the month-by-hour curtailment (#1713)", () => {
  const sum = (a: number[][]) => a.flat().reduce((s, v) => s + v, 0);
  it("sums its cells' energy to the profile's sum", () => {
    const series = Array.from({ length: HOURS }, (_, h) => (h % 13) * 0.5);
    const g = monthHourCurtailment(series)!;
    expect(g.energyKwh).toHaveLength(12);
    for (const row of g.energyKwh) expect(row).toHaveLength(24);
    expect(sum(g.energyKwh)).toBeCloseTo(
      series.reduce((s, v) => s + v, 0),
      6,
    );
  });
  it("adds no hour to a cell for an hour of 0 kW", () => {
    const series = new Array<number>(HOURS).fill(0);
    series[24 * 2 + 5] = 7; // April 3rd, 05:00
    const g = monthHourCurtailment(series)!;
    expect(g.hours[0]![5]).toBe(1);
    expect(sum(g.hours)).toBe(1);
    expect(g.energyKwh[0]![5]).toBe(7);
  });
  it("puts the first hour of April and the last hour of March in their own cells", () => {
    const series = new Array<number>(HOURS).fill(0);
    series[0] = 2;
    series[HOURS - 1] = 3;
    const g = monthHourCurtailment(series)!;
    expect([g.energyKwh[0]![0], g.hours[0]![0]]).toEqual([2, 1]);
    expect([g.energyKwh[11]![23], g.hours[11]![23]]).toEqual([3, 1]);
    expect(sum(g.hours)).toBe(2);
  });
  it("is null for a run stored before the profiles", () => {
    expect(monthHourCurtailment(null)).toBeNull();
  });
  it("reconciles, on the fixture's flexible load, to the station's curtailed-energy KPI", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const spec = specOf(base, ["AREA_A/S01"], [part("add_load", "flat", "reverse_flow", "flexible")]);
    const { run_id } = await data.submitScenario(spec);
    for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
    const [one] = loadConnectionsOf((await allKpis(data, run_id))!, "AREA_A/S01", spec.modifications!);
    const h = await data.getScenarioHourly(run_id, "AREA_A/S01");
    expect(sum(monthHourCurtailment(h.load_curtailed_kw)!.energyKwh)).toBeCloseTo(one!.curtailedKwh!, 3);
    expect(sum(monthHourCurtailment(h.pv_curtailed_kw)!.energyKwh)).toBe(0);
  });
});

describe("the curtailment duration curve (#1757)", () => {
  const series = Array.from({ length: HOURS }, (_, h) => (h % 3 === 0 ? (h * 7) % 1001 : 0));
  it("sorts the year highest first, keeps its hours (FY2024's, in the fixture) and its sum, and counts the hours monthHourCurtailment counts", () => {
    const d = curtailmentDuration(series)!;
    expect(d.sorted).toHaveLength(HOURS);
    for (let i = 1; i < HOURS; i++) expect(d.sorted[i]!).toBeLessThanOrEqual(d.sorted[i - 1]!);
    const sum = (a: ArrayLike<number>) => Array.from(a).reduce((s, v) => s + v, 0);
    expect(sum(d.sorted)).toBe(sum(series));
    expect(d.hours).toBe(sum(monthHourCurtailment(series)!.hours.flat()));
  });
  it("reads its marks at the hours exceeded, non-increasing, cut at the profile's curtailed hours", () => {
    const d = curtailmentDuration(series)!;
    expect(d.marks.map((m) => m.hours)).toEqual(EXCEEDANCE_HOURS.filter((n) => n <= d.hours));
    expect(d.marks[0]!.kw).toBe(Math.max(...series));
    for (let i = 1; i < d.marks.length; i++) expect(d.marks[i]!.kw).toBeLessThanOrEqual(d.marks[i - 1]!.kw);
    const few = new Array<number>(HOURS).fill(0);
    for (let h = 0; h < 60; h++) few[h * 100] = 60 - h;
    expect(curtailmentDuration(few)!.marks).toEqual([
      { hours: 1, kw: 60 },
      { hours: 10, kw: 51 },
      { hours: 50, kw: 11 },
    ]);
  });
  it("gives no hour and no mark for a year never curtailed, and null for a run stored before the profiles", () => {
    const d = curtailmentDuration(new Array<number>(HOURS).fill(0))!;
    expect([d.hours, d.marks]).toEqual([0, []]);
    expect(curtailmentDuration(null)).toBeNull();
    expect(exceedanceRows([d])).toEqual([]);
  });
  it("puts two profiles on one table's rows, empty where a profile does not reach a mark", () => {
    const few = new Array<number>(HOURS).fill(0);
    few[5] = 9;
    const rows = exceedanceRows([curtailmentDuration(series)!, curtailmentDuration(few)!]);
    expect(rows[0]).toEqual({ hours: 1, kw: [Math.max(...series), 9] });
    expect(rows.slice(1).every((r) => r.kw[1] === null)).toBe(true);
  });
  it("reconciles, on the fixture's flexible load, to the station's curtailed hours and energy", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const spec = specOf(base, ["AREA_A/S01"], [part("add_load", "flat", "reverse_flow", "flexible")]);
    const { run_id } = await data.submitScenario(spec);
    for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
    const [one] = loadConnectionsOf((await allKpis(data, run_id))!, "AREA_A/S01", spec.modifications!);
    const d = curtailmentDuration((await data.getScenarioHourly(run_id, "AREA_A/S01")).load_curtailed_kw)!;
    expect(d.hours).toBeGreaterThan(0);
    expect(d.hours).toBe(one!.curtailedHours);
    expect(Array.from(d.sorted).reduce((s, v) => s + v, 0)).toBeCloseTo(one!.curtailedKwh!, 0);
  });
});

describe("the scenario assumptions (#1643)", () => {
  const base_case = { model_name: "model-name-not-shown", alias: "champion", weather_year: 2024 };
  const run = (modifications: Modification[]) => ({ modifications, base_case, spec_hash: "abc123" });
  const store: Modification = {
    type: "add_storage",
    station_id: "A/1",
    power_kw: 2000,
    duration_h: 4,
    round_trip_efficiency: 0.9,
    dispatch: "peak_shave",
  };
  const pv: Modification = { type: "add_pv", station_id: "A/1", size_kw: 5000 };
  const load: Modification = {
    type: "add_load",
    station_id: "A/1",
    size_kw: 3000,
    profile: "demand",
    connection: "flexible",
  };
  const sources = async () => (await createFixtureData("member").getRegisterSources())!;
  const rowsOf = async (
    mods: Modification[],
    hourly: { operating_margin: number } | null = { operating_margin: 0.9 },
  ) => {
    const i18n = createI18n(SERVED_COPY, {}, "en");
    const t = i18n.getFixedT("en", "headroom");
    return {
      t,
      rows: assumptionsOf(run(mods), hourly, "2026-10-20T03:00:00Z", await sources(), t, {
        lang: "en",
        nameOf: (k) => (k === "A/1" ? "Station One" : undefined),
      }),
    };
  };
  const find = (rows: Assumption[], label: string) => rows.filter((r) => r.label === label);

  it("lists one part as entered, with its station's name and key, its model's fields and their units", async () => {
    const { t, rows } = await rowsOf([store]);
    expect(rows[0]!.label).toBe(t("What-if, part", { n: "1" }));
    expect(rows[0]!.value).toContain("Station One (A/1)");
    expect(rows[0]!.value).toContain(t("What-if, kind, storage"));
    expect(rows.slice(1, 5).map((r) => [r.value, r.unit])).toEqual([
      ["2,000", "kW"],
      ["4", t("What-if, unit, hours")],
      ["90%", ""],
      [t("What-if, dispatch, peak shave"), ""],
    ]);
    expect(find(rows, t("What-if, assumptions, weather year"))[0]!.value).toBe("2024");
    expect(find(rows, t("What-if, assumptions, data date"))[0]!.value).toBe("20 October 2026");
    expect(find(rows, t("What-if, hourly, margin"))[0]!.value).toBe("90%");
    expect(find(rows, t("What-if, assumptions, spec"))[0]!.value).toBe("abc123");
    expect(rows.at(-1)!.value).toBe(t("Series export, terms", { ns: "workbench" }));
    expect(rows.some((r) => r.value === t("What-if, caveat"))).toBe(true);
    expect(rows.some((r) => r.value === t("Footer, caveat", { ns: "workbench" }))).toBe(true);
  });
  it("lists a combined project's parts in the order entered, each with its own fields", async () => {
    const { t, rows } = await rowsOf([pv, store, load]);
    const heads = rows.filter((r) => r.label.startsWith("Part "));
    expect(heads.map((r) => r.label)).toEqual(["Part 1", "Part 2", "Part 3"]);
    expect(heads.map((r) => r.value)).toEqual(
      [t("What-if, kind, pv"), t("What-if, kind, storage"), t("What-if, kind, demand")].map((k) =>
        expect.stringContaining(k),
      ),
    );
    expect(find(rows, t("What-if, profile"))[0]!.value).toBe(t("What-if, profile, demand"));
    expect(find(rows, t("What-if, assumptions, size")).map((r) => r.value)).toEqual(["5,000", "3,000"]);
    expect(find(rows, t("What-if, connection")).map((r) => r.value)).toEqual([t("What-if, connection, flexible")]);
  });
  it("names a load's connection, firm when the listed run carries none (#1681)", async () => {
    // As GET /v1/scenarios/runs lists a firm load: without the field.
    const listed = { type: "add_load", station_id: "A/1", size_kw: 3000, profile: "demand" } as Modification;
    const { t, rows } = await rowsOf([listed]);
    expect(find(rows, t("What-if, connection"))).toEqual([
      {
        label: t("What-if, connection"),
        value: t("What-if, connection, firm"),
        unit: "",
        source: t("What-if, assumptions, entered"),
      },
    ]);
  });
  it("gives the not-served row and no number when the hours are not served", async () => {
    const { t, rows } = await rowsOf([store], null);
    const margin = find(rows, t("What-if, hourly, margin"));
    expect(margin).toEqual([
      {
        label: t("What-if, hourly, margin"),
        value: t("What-if, assumptions, margin, not served"),
        unit: "",
        source: "",
      },
    ]);
    expect(margin[0]!.value).not.toMatch(/\d/);
  });
  it("gives a source its files' dates where it has them, and what it provides alone where it has none", async () => {
    const { t, rows } = await rowsOf([store]);
    for (const s of await sources()) {
      const row = find(rows, s.en.source)[0]!;
      expect(row.source).toBe(s.en.publisher);
      const dates = Object.values(s.vintage?.en ?? {});
      if (dates.length === 0) expect(row.value).toBe(s.en.provides);
      else for (const d of dates) expect(row.value).toContain(d);
    }
    expect((await sources()).some((s) => s.vintage === undefined)).toBe(true);
    expect((await sources()).some((s) => s.vintage !== undefined)).toBe(true);
    expect(t("What-if, assumptions, vintage")).toContain("{provides}");
  });
  it("names no run id and no model name, and copies as one line per row", async () => {
    const { rows } = await rowsOf([store, pv]);
    const text = assumptionsText(rows);
    expect(text).not.toContain("model-name-not-shown");
    expect(text).not.toMatch(/[0-9a-f]{8}-[0-9a-f]{4}-/);
    for (const r of rows) expect(`${r.label}${r.value}`).not.toContain(base_case.model_name);
    expect(text.split("\n")).toHaveLength(rows.length);
    expect(text.split("\n")[1]).toBe(`${rows[1]!.label}: 2,000 kW (${rows[1]!.source})`);
  });
  it("has every row in both languages", () => {
    const keys = ["", ", intro", ", item", ", value", ", station", ", size", ", power", ", duration", ", weather year"];
    const more = [", data date", ", margin, not served", ", spec", ", vintage", ", entered", ", estimate", ", rule"];
    for (const lang of ["en", "ja"] as const)
      for (const k of [...keys, ...more, ", note", ", terms", ", copy", ", copied"])
        expect(SERVED_COPY.headroom![lang]![`What-if, assumptions${k}`], `${lang} ${k}`).toBeTruthy();
  });
});

describe("the scenario report (#1667)", () => {
  const base_case = { model_name: "model-name-not-shown", alias: "champion", weather_year: 2024 };
  const pv: Modification = { type: "add_pv", station_id: "A/1", size_kw: 3000 };
  const store: Modification = {
    type: "add_storage",
    station_id: "A/1",
    power_kw: 1000,
    duration_h: 2,
    round_trip_efficiency: 0.9,
    dispatch: "reverse_flow",
  };
  const load: Modification = {
    type: "add_load",
    station_id: "A/1",
    size_kw: 2000,
    profile: "flat",
    connection: "firm",
  };
  const kpi = (k: string, value: number): ScenarioKpiRow => ({ station_id: "A/1", kpi: k, value });
  const single = [kpi("overload_hours", 3), kpi("overload_hours_base", 1), kpi("reverse_flow_hours", 0)];
  const combined = [...single, kpi("0.add_pv.added_energy_kwh", 10), kpi("1.add_storage.charged_energy_kwh", 4)];
  const hint = ["power_kw", "energy_kwh", "round_trip_efficiency"].map((k, i) =>
    kpi(`storage_hint.${k}`, [500, 1000, 0.9][i]!),
  );
  const flow = Float32Array.from({ length: HOURS }, (_, h) => 5 + 6 * Math.sin((h / 24) * 2 * Math.PI));
  const report = async ({
    mods = [load],
    kpis = single,
    marginMw = 10 as number | null,
    lang = "en" as "en" | "ja",
    displayName = null as string | null,
    curtailed = { load: new Array<number>(HOURS).fill(0), pv: null } as ReportInput["curtailed"],
  }: {
    mods?: Modification[];
    kpis?: ScenarioKpiRow[];
    marginMw?: number | null;
    lang?: "en" | "ja";
    displayName?: string | null;
    curtailed?: ReportInput["curtailed"];
  } = {}) => {
    const t = createI18n(SERVED_COPY, {}, lang).getFixedT(lang, "headroom");
    const sections = reportOf(
      {
        run: { modifications: mods, base_case, spec_hash: "abc123", display_name: displayName },
        kpis,
        station: "A/1",
        name: "Station One",
        area: "Area A",
        year: { without: flow, with: flow, marginMw },
        hourly: { operating_margin: 0.9 },
        curtailed,
        builtAt: "2026-10-20T03:00:00Z",
        printedOn: "2026-12-22",
        sources: (await createFixtureData("member").getRegisterSources())!,
      },
      t,
      lang,
    );
    return { t, sections, kinds: sections.map((s) => s.kind) };
  };

  it("puts its sections in order: header, parts, KPIs, limiting hour, storage hint, grid, sources, caveat", async () => {
    const { kinds, sections, t } = await report({ kpis: [...single, ...hint] });
    expect(kinds).toEqual(["header", "parts", "kpis", "limiting", "storage", "monthhour", "sources", "caveat"]);
    const header = sections[0]!.kind === "header" ? sections[0]!.rows.map(([, v]) => v) : [];
    expect(header).toEqual(["Station One (A/1)", "Area A", "2024", "20 October 2026", "22 December 2026"]);
    const caveat = sections.at(-1)!;
    expect(caveat.kind === "caveat" && caveat.text).toBe(t("headroom-indicative.caveat", { ns: "claims" }));
  });
  it("starts the header with the run's name when the member gave one, in either language, and leaves the row out when not (#1727)", async () => {
    const name = `Storage 2 h <b>east</b> ${String.fromCodePoint(0x8a66, 0x7b97)}`; // ends with two Japanese characters
    for (const lang of ["en", "ja"] as const) {
      const { sections, t } = await report({ lang, displayName: name });
      const header = sections[0]!.kind === "header" ? sections[0]!.rows : [];
      expect(header[0]).toEqual([t("What-if, report, name"), name]); // the member's words as they are: text, never markup
      expect(header.slice(1).map(([k]) => k)[0]).toBe(t("What-if, report, substation"));
    }
    const { sections, t } = await report();
    const header = sections[0]!.kind === "header" ? sections[0]!.rows : [];
    expect(header.map(([k]) => k)).not.toContain(t("What-if, report, name"));
    expect(header[0]![0]).toBe(t("What-if, report, substation"));
  });
  it("prints the curtailment duration after the grid for a curtailed flexible run, and not for a firm run or a null profile (#1757)", async () => {
    const profile = Array.from({ length: HOURS }, (_, h) => (h % 50 === 0 ? 100 + (h % 7) : 0));
    const flexible = { ...load, connection: "flexible" } as Modification;
    const { kinds, sections } = await report({ mods: [flexible], curtailed: { load: profile, pv: null } });
    expect(kinds).toEqual(["header", "parts", "kpis", "limiting", "monthhour", "curtailment", "sources", "caveat"]);
    const s = sections.find((x) => x.kind === "curtailment");
    expect(s?.kind === "curtailment" && s.sides.map((x) => [x.side, x.curve.hours])).toEqual([
      ["load", profile.filter((v) => v > 0).length],
    ]);
    expect((await report()).kinds).not.toContain("curtailment"); // a firm load: its profile is all zero
    expect((await report({ mods: [flexible], curtailed: { load: null, pv: null } })).kinds).not.toContain(
      "curtailment",
    );
  });
  it("leaves out the grid and the limiting hour with no margin, and the hint when the run has none", async () => {
    const { kinds } = await report({ marginMw: null });
    expect(kinds).toEqual(["header", "parts", "kpis", "sources", "caveat"]);
  });
  it("carries a combined project's part rows beside the scenario's KPIs", async () => {
    const { sections } = await report({ mods: [pv, store, load], kpis: combined });
    const kpis = sections.find((s) => s.kind === "kpis");
    expect(kpis?.kind === "kpis" && kpis.parts.map((p) => [p.position, p.type, p.kpi])).toEqual([
      [0, "add_pv", "added_energy_kwh"],
      [1, "add_storage", "charged_energy_kwh"],
    ]);
    const parts = sections.find((s) => s.kind === "parts");
    expect(parts?.kind === "parts" && parts.rows.filter((r) => r.label.startsWith("Part ")).length).toBe(3);
    // The sources keep the margin and the spec hash, and leave the header's rows and the notes to the header and the caveat.
    const sources = sections.find((s) => s.kind === "sources");
    const labels = sources?.kind === "sources" ? sources.rows.map((r) => r.label) : [];
    expect(labels).toContain("Scenario spec hash");
    expect(labels).not.toContain("Weather year");
    expect(labels).not.toContain("Note");
  });
  it("formats an added load's firm size and curtailment once, as the tab prints them, and a firm load's firm size alone (#1694)", () => {
    const t = createI18n(SERVED_COPY, {}, "en").getFixedT("en", "headroom");
    const own = [
      kpi("0.add_load.firm_size_kw", 1500),
      kpi("0.add_load.load_curtailed_hours", 12),
      kpi("0.add_load.load_curtailed_energy_kwh", 4000),
      kpi("0.add_load.load_curtailed_share", 0.25),
    ];
    const [flexible] = loadConnectionsOf([...single, ...own], "A/1", [{ ...load, connection: "flexible" }]);
    expect(connectionRowsOf(flexible!, t, "en").map((r) => [r.label, r.value])).toEqual([
      [t("What-if, flexible, firm size"), "1,500 kW"],
      [t("What-if, flexible, hours"), `12 ${t("What-if, unit, hours")}`],
      [t("What-if, flexible, energy"), `4,000 ${t("What-if, unit, energy")}`],
      [t("What-if, flexible, share"), "25%"],
    ]);
    const [firm] = loadConnectionsOf([...single, ...own], "A/1", [load]);
    expect(connectionKpis(firm!)).toEqual([{ kpi: "firm_size_kw", value: 1500 }]);
    expect(loadConnectionsOf(single, "A/1", [load])).toEqual([]);
  });
  it("formats the storage-backed firm size after the firm size under the part's own row, in kW, and keeps it out of the report (#1809)", async () => {
    const own = [
      kpi("0.add_pv.firm_size_kw", 1500),
      kpi("0.add_pv.storage_backed_firm_size_kw", 2500),
      kpi("2.add_load.firm_size_kw", 0),
      kpi("2.add_load.storage_backed_firm_size_kw", 1000),
    ];
    for (const lang of ["en", "ja"] as const) {
      const t = createI18n(SERVED_COPY, {}, lang).getFixedT(lang, "headroom");
      const [solar, demand] = loadConnectionsOf([...combined, ...own], "A/1", [pv, store, load]);
      expect(connectionRowsOf(solar!, t, lang).map((r) => [r.kpi, r.label])).toEqual([
        ["firm_size_kw", t("What-if, pv, firm size")],
        ["storage_backed_firm_size_kw", t("What-if, pv, storage-backed firm size")],
      ]);
      const rows = connectionRowsOf(demand!, t, lang);
      expect(rows.map((r) => r.label)).toEqual([
        t("What-if, flexible, firm size"),
        t("What-if, flexible, storage-backed firm size"),
      ]);
      expect(rows[1]!.value).toContain(t("What-if, unit, power"));
      const { sections } = await report({ mods: [pv, store, load], kpis: [...combined, ...own], lang });
      expect(JSON.stringify(sections)).not.toContain(t("What-if, pv, storage-backed firm size"));
    }
  });
  it("formats an added PV's firm size under the PV's own row, in kW, in either language (#1801)", () => {
    for (const lang of ["en", "ja"] as const) {
      const t = createI18n(SERVED_COPY, {}, lang).getFixedT(lang, "headroom");
      const [solar] = loadConnectionsOf([kpi("0.add_pv.firm_size_kw", 1500)], "A/1", [pv]);
      const rows = connectionRowsOf(solar!, t, lang);
      expect(rows.map((r) => [r.kpi, r.label])).toEqual([["firm_size_kw", t("What-if, pv, firm size")]]);
      expect(rows[0]!.label).not.toBe(t("What-if, flexible, firm size"));
      expect(rows[0]!.value).toContain(t("What-if, unit, power"));
    }
  });
  it("words no order and no verdict, and names no model, in either language", async () => {
    for (const lang of ["en", "ja"] as const) {
      const { sections } = await report({ mods: [pv, store, load], kpis: [...combined, ...hint], lang });
      const text = JSON.stringify(sections);
      expect(text).not.toMatch(/rank|best|top \d/i);
      expect(text).not.toContain(base_case.model_name);
    }
  });
  it("has its copy rows in both languages", () => {
    const keys = ["", ", print", ", substation", ", area", ", printed", ", parts", ", kpis", ", limiting", ", storage"];
    for (const lang of ["en", "ja"] as const)
      for (const k of [...keys, ", monthhour", ", curtailment", ", sources", ", caveat", ", footer"])
        expect(SERVED_COPY.headroom![lang]![`What-if, report${k}`], `${lang} ${k}`).toBeTruthy();
  });
});

describe("a flexible load's non-firm share (#1793)", () => {
  const flexible = (share: string): Part => ({
    ...part("add_load", "flat", "reverse_flow", "flexible"),
    values: { ...values, [SHARE]: share },
  });
  it("is a field of a flexible load alone, in percent within the contract's bound, 100 by default", () => {
    expect(boundOf("add_load", SHARE)).toEqual({ exclusiveMinimum: 0, maximum: 100, default: 100 });
    expect(NEW_PART.values[SHARE]).toBe("100");
    expect(fieldsOf(flexible("50"))).toEqual(["size_kw", SHARE]);
    expect(fieldsOf(part("add_load"))).toEqual(["size_kw"]);
    expect(fieldsOf(part("add_pv", "flat", "reverse_flow", "flexible"))).toEqual(["size_kw"]);
    for (const bad of ["0", "-5", "100.5", ""])
      expect(blockers([flexible(bad)]), bad).toEqual([{ position: 0, field: SHARE }]);
    expect(blockers([flexible("0.5"), flexible("100")])).toEqual([]);
    // A firm load never draws the field, so a share it kept from being flexible blocks nothing.
    expect(blockers([{ ...flexible("0"), connection: "firm" }])).toEqual([]);
  });
  it("is sent as a fraction only under 100 percent and on a flexible load, and a re-opened run gives it back", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    const sent = (p: Part) => specOf(base, ["A/1"], [p]).modifications![0]!;
    const whole = { type: "add_load", station_id: "A/1", size_kw: 5000, profile: "flat", connection: "flexible" };
    expect(sent(flexible("100"))).toEqual(whole);
    expect(sent(flexible("30"))).toEqual({ ...whole, non_firm_share: 0.3 });
    expect(sent({ ...flexible("30"), connection: "firm" })).toEqual({
      type: "add_load",
      station_id: "A/1",
      size_kw: 5000,
      profile: "flat",
    });
    expect(partOf(sent(flexible("30"))).values[SHARE]).toBe("30");
    expect(partOf(sent(flexible("12.5"))).values[SHARE]).toBe("12.5");
    expect(partOf(sent(flexible("100"))).values[SHARE]).toBe("100");
  });
  it("is named in the assumptions under 1, and a load without one keeps its rows", async () => {
    const t = createI18n(SERVED_COPY, {}, "en").getFixedT("en", "headroom");
    const load = { type: "add_load", station_id: "A/1", size_kw: 3000, profile: "flat", connection: "flexible" };
    const rowsOf = async (m: object) =>
      assumptionsOf(
        { modifications: [m as Modification], base_case: null, spec_hash: "abc123" },
        null,
        undefined,
        [],
        t,
        { lang: "en" },
      );
    const without = await rowsOf(load);
    expect(await rowsOf({ ...load, non_firm_share: 1 })).toEqual(without);
    const partial = await rowsOf({ ...load, non_firm_share: 0.3 });
    const at = partial.findIndex((r) => r.label === t("What-if, connection, share"));
    expect(partial[at]).toEqual({
      label: t("What-if, connection, share"),
      value: "30",
      unit: "",
      source: t("What-if, assumptions, entered"),
    });
    expect(partial[at - 1]!.label).toBe(t("What-if, connection"));
    expect([...partial.slice(0, at), ...partial.slice(at + 1)]).toEqual(without);
  });
  it("reads each load's needed share by position, or the bare row of a run of one part, at the station alone", () => {
    const row = (kpi: string, value: number, station_id = "A/1"): ScenarioKpiRow => ({ station_id, kpi, value });
    const own = [
      row("0.add_pv.curtailed_energy_kwh", 5),
      row("1.add_load.non_firm_share_needed", 0.6),
      row("2.add_load.non_firm_share_needed", 0),
      row("1.add_load.non_firm_share_needed", 1, "B/2"),
    ];
    expect([...nonFirmNeededOf(own, "A/1")]).toEqual([
      [1, 0.6],
      [2, 0],
    ]);
    expect([...nonFirmNeededOf([row("non_firm_share_needed", 1)], "A/1")]).toEqual([[0, 1]]);
    expect(nonFirmNeededOf([row("firm_size_kw", 20)], "A/1").size).toBe(0);
  });
  it("leaves overload on the fixture's flexible load at 50 percent, curtails less, and needs all of it non-firm", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const kpisOf = async (p: Part) => {
      const { run_id } = await data.submitScenario(specOf(base, ["AREA_A/S01"], [p]));
      for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
      return new Map((await allKpis(data, run_id))!.map((r) => [r.kpi, r.value]));
    };
    const [whole, half] = [await kpisOf(flexible("100")), await kpisOf(flexible("50"))];
    expect(whole.get("overload_hours")).toBe(0);
    expect(half.get("overload_hours")).toBeGreaterThan(0);
    expect(half.get("overload_energy_kwh")).toBeGreaterThan(0);
    expect(half.get(LOAD_CURTAILED)).toBeLessThan(whole.get(LOAD_CURTAILED)!);
    expect(half.get(LOAD_CURTAILED)! + half.get("overload_energy_kwh")!).toBeCloseTo(whole.get(LOAD_CURTAILED)!, 3);
    expect([whole.get("non_firm_share_needed"), half.get("non_firm_share_needed")]).toEqual([1, 1]);
  });
  it("has a copy row for the field, its hint and the needed share in both languages", () => {
    for (const lang of ["en", "ja"] as const)
      for (const row of [
        "What-if, connection, share",
        "What-if, connection, share, hint",
        "What-if, flexible, share needed",
      ])
        expect(SERVED_COPY.headroom![lang]![row], `${lang} ${row}`).toBeTruthy();
  });
});
