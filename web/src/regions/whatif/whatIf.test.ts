import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { ApiError } from "@/data/api";
import { createFixtureData } from "@/data/fixture";
import { SERVED_COPY } from "@/data/strings.served";
import type { ScenarioKpiRow } from "@/data/types";
import { createI18n } from "@/i18n";
import {
  type CompareRow,
  FIELDS,
  HEADROOM_KINDS,
  KINDS,
  KPIS,
  alreadyRun,
  boundOf,
  compareRows,
  compareRuns,
  outOfRange,
  projectOf,
  refusalRow,
  specOf,
  type Values,
} from "./whatIf";

const values: Values = { size_kw: "5000", power_kw: "2000", duration_h: "4", round_trip_efficiency: "0.9" };

describe("a listed run's project", () => {
  it("names the kind, the station and the size the form took for that kind: a store's power", () => {
    const base = { model_name: "m", alias: "champion" as const, weather_year: 2024 };
    const named = KINDS.map((k) => projectOf(specOf(base, "AREA_A/S01", k, values, "flat").modifications![0]!));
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
    expect(outOfRange("0.5", eff)).toBeNull();
  });
});

describe("the spec the tab submits", () => {
  it("names the served base case, the selected station and one modification of the chosen kind", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    expect(specOf(base, "A/1", "add_load", values, "flat")).toEqual({
      base_case: base,
      modifications: [{ type: "add_load", station_id: "A/1", size_kw: 5000, profile: "flat" }],
    });
    expect(specOf(base, "A/1", "add_storage", values, "flat").modifications).toEqual([
      { type: "add_storage", station_id: "A/1", power_kw: 2000, duration_h: 4, round_trip_efficiency: 0.9 },
    ]);
    expect(specOf(base, "A/1", "add_pv", values, "demand").modifications).toEqual([
      { type: "add_pv", station_id: "A/1", size_kw: 5000 },
    ]);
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
    const spec = specOf(await data.getScenarioBaseCase(), "A/1", "add_load", values, "flat");
    const first = await data.submitScenario(spec);
    expect(alreadyRun(first)).toBe(false);
    await data.getScenarioRun(first.run_id);
    await data.getScenarioRun(first.run_id); // the fixture moves the run on: queued, then running
    const second = await data.submitScenario(spec);
    expect(second.run_id).toBe(first.run_id);
    expect(alreadyRun(second)).toBe(true);
  });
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
    const rows = compareRuns({ kpis: pv, base_case: base }, { kpis: bigger, base_case: { ...base } }, "A/1")!;
    expect(rows.find((r) => r.kpi === "reverse_flow_hours")).toEqual({
      kpi: "reverse_flow_hours",
      base: 100,
      first: 300,
      second: 250,
      difference: -50,
    });
    expect(rows.find((r) => r.kpi === "overload_hours")!.difference).toBe(25);
    const swapped = compareRuns({ kpis: bigger, base_case: base }, { kpis: pv, base_case: base }, "A/1")!;
    expect(swapped.find((r) => r.kpi === "reverse_flow_hours")!.difference).toBe(50);
  });
  it("leave a KPI one run lacks empty on that side and in the difference, never zero", () => {
    for (const [a, b, side] of [
      [pv, bigger, "first"],
      [bigger, pv, "second"],
    ] as const) {
      const row = compareRuns({ kpis: a, base_case: base }, { kpis: b, base_case: base }, "A/1")!.find(
        (r) => r.kpi === "charged_energy_kwh",
      )!;
      expect(row[side]).toBeNull();
      expect(row.difference).toBeNull();
      expect(row[side === "first" ? "second" : "first"]).toBe(900);
    }
  });
  it("have no rows at a station neither run names", () => {
    expect(compareRuns({ kpis: pv, base_case: base }, { kpis: bigger, base_case: base }, "B/2")).toEqual([]);
  });
  it("are no table on different base cases, or when a run names none", () => {
    const other = [
      { ...base, weather_year: 2023 },
      { ...base, model_name: "n" },
      { ...base, alias: "challenger" },
      null,
    ];
    for (const b of other)
      expect(compareRuns({ kpis: pv, base_case: base }, { kpis: bigger, base_case: b }, "A/1")).toBeNull();
  });
});

describe("the compare view's rows", () => {
  // The case table the result file is held to as well (tests/unit/test_api_scenario_runs.py), so the tab and the file pair the KPIs alike.
  const { cases } = JSON.parse(
    readFileSync(join(__dirname, "../../../../tests/fixtures/scenario_compare_cases.json"), "utf8"),
  ) as { cases: { name: string; station: string; rows: [string, string, number][]; want: CompareRow[] }[] };
  it("pair a KPI with its base, show one without a base alone, read a modification's own KPI by its name, and keep the station's rows only", () => {
    expect(cases.length).toBeGreaterThan(0);
    for (const c of cases) {
      const rows: ScenarioKpiRow[] = c.rows.map(([station_id, kpi, value]) => ({ station_id, kpi, value }));
      expect(compareRows(rows, c.station), c.name).toEqual(c.want);
    }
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
