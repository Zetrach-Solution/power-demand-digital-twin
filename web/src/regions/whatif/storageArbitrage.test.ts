import { describe, expect, it } from "vitest";
import { ApiError } from "@/data/api";
import { createFixtureData } from "@/data/fixture";
import BOUNDS from "@/data/scenarioBounds.json" with { type: "json" };
import type { ScenarioKpiRow } from "@/data/types";
import { PRICE_BOUNDS, fiscalYearHours, parseLoadProfile, profileRefusal } from "./customProfile";
import { compareRows, partRows } from "./compare";
import {
  NEW_PART,
  assumptionsOf,
  blockers,
  dispatchesOf,
  figuresOf,
  hourlyFileOf,
  partOf,
  priceUsedOf,
  specOf,
  type Part,
} from "./whatIf";

// #2048: arbitrage dispatch, added storage's fifth (pddt_scenarios.d3_added_storage's `arbitrage`): the developer's own hourly price curve read from a CSV
// with signed values within the API's price bounds, carried through the form's part and back, and its four revenue rows only where the run has them.

const ARBITRAGE = [
  "arbitrage_revenue_yen",
  "arbitrage_revenue_unconstrained_yen",
  "arbitrage_revenue_lost_to_margin_yen",
  "arbitrage_hours_limited",
];

const store = (fields: Partial<Part> = {}): Part => ({
  ...NEW_PART,
  kind: "add_storage",
  values: { ...NEW_PART.values, power_kw: "500", duration_h: "2" },
  dispatch: "arbitrage",
  ...fields,
});
const pv: Part = { ...NEW_PART, kind: "add_pv", values: { ...NEW_PART.values, size_kw: "500" } };
// Cheap in hours 0 and 1, dear in 18 and 19, every day.
const curveOf = (hours: number) =>
  Array.from({ length: hours }, (_, h) => [5, 5, ...new Array(16).fill(15), 30, 30, 15, 15, 15, 15][h % 24]!);

describe("a price curve's file", () => {
  it("is read signed within the API's own price bounds, a negative price taken and one past the bound named by its line", () => {
    expect(PRICE_BOUNDS).toEqual(BOUNDS.add_storage.price_yen_per_kwh);
    const values: (string | number)[] = ["yen/kWh", ...curveOf(24)];
    values[2] = -3.5;
    expect(parseLoadProfile(values.join("\n"), 24, { signed: true, bounds: PRICE_BOUNDS })).toMatchObject({
      header: true,
      shape_kw: [5, -3.5, ...curveOf(24).slice(2)],
    });
    values[3] = PRICE_BOUNDS.maximum * 2;
    expect(parseLoadProfile(values.join("\n"), 24, { signed: true, bounds: PRICE_BOUNDS })).toEqual({
      header: true,
      problems: [{ row: 4, rule: "above" }],
    });
  });
  it("maps the API's refused hour of the curve back to its file's row", () => {
    const e = new ApiError(422, { code: "invalid", errors: [{ pointer: "/modifications/1/price_yen_per_kwh/17" }] });
    expect(profileRefusal(e, [null, { header: true }])?.parts.get(1)).toEqual([{ row: 19, rule: "refused" }]);
  });
});

describe("an arbitrage store's part", () => {
  it("is offered at every place, sends its curve as its hourly file, needs none (#2102), and blocks Run on a bad file or while a PV comes after it", () => {
    expect(dispatchesOf([store()], 0)).toContain("arbitrage");
    expect(hourlyFileOf(store())).toBe("price_yen_per_kwh");
    expect(blockers([store()])).toEqual([]);
    const bad = {
      name: "p.csv",
      header: false,
      rows: 0,
      peakHour: null,
      problems: [{ row: 3, rule: "above" as const }],
    };
    expect(blockers([store({ upload: bad })])).toEqual([{ position: 0, file: "price_yen_per_kwh" }]);
    expect(blockers([pv, store({ price_yen_per_kwh: [1, 2] })])).toEqual([]);
    expect(blockers([store({ price_yen_per_kwh: [1, 2] }), pv])).toEqual([{ position: 1, rule: "pv_after_store" }]);
  });
  it("sends its curve only with its dispatch, and comes back from the run with it, so a re-opened run trades the same curve", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    const curve = curveOf(fiscalYearHours(base.weather_year));
    const [sent] = specOf(base, ["AREA_A/S01"], [store({ price_yen_per_kwh: curve })]).modifications!;
    expect(sent).toMatchObject({ type: "add_storage", dispatch: "arbitrage", price_yen_per_kwh: curve });
    expect(sent).not.toHaveProperty("schedule_kw");
    const again = partOf(sent!);
    expect(again).toMatchObject({ kind: "add_storage", dispatch: "arbitrage", price_yen_per_kwh: curve });
    expect(specOf(base, ["AREA_A/S01"], [again]).modifications![0]).toEqual(sent);
    expect(
      specOf(base, ["AREA_A/S01"], [store({ price_yen_per_kwh: curve, dispatch: "peak_shave" })]).modifications![0],
    ).not.toHaveProperty("price_yen_per_kwh");
  });
});

describe("an area screening with arbitrage (#2118)", () => {
  const stations = ["AREA_A/S01", "AREA_A/S02", "AREA_A/S03"];
  it("sends the one file as the spec's price curve and no store carries its own, and nothing blocks Run", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    const curve = curveOf(fiscalYearHours(base.weather_year));
    const parts = [pv, store({ price_yen_per_kwh: curve })];
    const spec = specOf(base, stations, parts, true);
    expect(spec.price_yen_per_kwh).toEqual(curve);
    expect(spec.modifications).toHaveLength(stations.length * parts.length);
    for (const m of spec.modifications!) expect(m).not.toHaveProperty("price_yen_per_kwh");
    expect(spec.modifications!.filter((m) => m.type === "add_storage")).toMatchObject(
      stations.map((station_id) => ({ station_id, dispatch: "arbitrage" })),
    );
    expect(blockers(parts, stations.length, true)).toEqual([]);
  });
  it("runs with no file (#2102): nothing blocks, and the spec carries no curve, so each store trades its area's JEPX price", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    expect(blockers([pv, store()], stations.length, true)).toEqual([]);
    const spec = specOf(base, stations, [pv, store()], true);
    expect(spec).not.toHaveProperty("price_yen_per_kwh");
    for (const m of spec.modifications!) expect(m).not.toHaveProperty("price_yen_per_kwh");
  });
  it("names the curve each station was priced on, on the stand-in: its area's JEPX price, none in the unpriced area, or the upload", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const t = ((k: string, o?: Record<string, string>) => (o ? `${k} ${o.area} ${o.year}` : k)) as never;
    const at = ["AREA_A/S01", "AREA_C/S01"];
    const screen = async (parts: Part[], area: boolean) => {
      const { run_id } = await data.submitScenario(specOf(base, at, parts, area));
      while ((await data.getScenarioRun(run_id)).status !== "succeeded");
      return (await data.getScenarioStations(run_id, "overload_hours")).stations;
    };
    const market = await screen([store()], true);
    expect(market.map((s) => [s.station_id, priceUsedOf(s, s.station_id.split("/")[0], t)])).toEqual([
      ["AREA_A/S01", "What-if, price, used, market AREA_A 2024"],
      ["AREA_C/S01", "What-if, price, used, none"],
    ]);
    const uploaded = await screen([store({ price_yen_per_kwh: curveOf(fiscalYearHours(base.weather_year)) })], true);
    expect(uploaded.map((s) => priceUsedOf(s, undefined, t))).toEqual([
      "What-if, price, used, uploaded",
      "What-if, price, used, uploaded",
    ]);
    expect((await screen([pv], true)).map((s) => priceUsedOf(s, undefined, t))).toEqual([null, null]);
  });
  it("leaves a run at chosen substations as it was: each store sends its own curve and the spec none", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    const curve = curveOf(fiscalYearHours(base.weather_year));
    const parts = [store({ price_yen_per_kwh: curve })];
    for (const spec of [specOf(base, ["AREA_A/S01"], parts), specOf(base, stations, parts, false)]) {
      expect(spec).not.toHaveProperty("price_yen_per_kwh");
      for (const m of spec.modifications!) expect(m).toMatchObject({ dispatch: "arbitrage", price_yen_per_kwh: curve });
    }
    expect(specOf(base, stations, [pv], true)).not.toHaveProperty("price_yen_per_kwh");
  });
  it("runs on the stand-in, every store trading the run's curve, and its stores are listed without it", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const curve = curveOf(fiscalYearHours(base.weather_year));
    const { run_id } = await data.submitScenario(
      specOf(base, stations.slice(0, 2), [store({ price_yen_per_kwh: curve })], true),
    );
    let run = await data.getScenarioRun(run_id);
    while (run.status !== "succeeded") run = await data.getScenarioRun(run_id);
    for (const m of run.modifications ?? []) expect(m).toMatchObject({ price_yen_per_kwh: undefined });
    const rows: ScenarioKpiRow[] = [];
    let cursor: string | undefined;
    do {
      const page = await data.getScenarioKpis(run_id, cursor);
      rows.push(...page.rows);
      cursor = page.next ?? undefined;
    } while (cursor);
    for (const s of stations.slice(0, 2))
      expect(rows.find((r) => r.station_id === s && r.kpi === "arbitrage_revenue_yen")!.value).toBeGreaterThan(0);
  });
});

describe("the revenue rows", () => {
  it("are rows of the fixture's arbitrage run, alone and as a part, in yen and hours, and of no other run", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const curve = curveOf(fiscalYearHours(base.weather_year));
    const run = async (parts: Part[]) => {
      const { run_id } = await data.submitScenario(specOf(base, ["AREA_A/S01"], parts));
      while ((await data.getScenarioRun(run_id)).status !== "succeeded");
      const rows: ScenarioKpiRow[] = [];
      let cursor: string | undefined;
      do {
        const page = await data.getScenarioKpis(run_id, cursor);
        rows.push(...page.rows);
        cursor = page.next ?? undefined;
      } while (cursor);
      return rows;
    };
    const alone = compareRows(await run([store({ price_yen_per_kwh: curve })]), "AREA_A/S01");
    expect(alone.slice(-4).map((r) => r.kpi)).toEqual(ARBITRAGE);
    const at = (kpi: string) => alone.find((r) => r.kpi === kpi)!;
    expect(at("arbitrage_revenue_yen")).toMatchObject({ base: null });
    expect(at("arbitrage_revenue_yen").scenario).toBeGreaterThan(0);
    expect(at("arbitrage_revenue_lost_to_margin_yen").scenario).toBeCloseTo(
      at("arbitrage_revenue_unconstrained_yen").scenario - at("arbitrage_revenue_yen").scenario,
    );
    const combined = await run([pv, store({ price_yen_per_kwh: curve })]);
    expect(partRows(combined, "AREA_A/S01").slice(-4)).toMatchObject(ARBITRAGE.map((kpi) => ({ position: 1, kpi })));
    const plain = await run([store({ dispatch: "peak_shave" })]);
    expect(compareRows(plain, "AREA_A/S01").some((r) => r.kpi.startsWith("arbitrage"))).toBe(false);
    const t = ((k: string) => k) as never;
    const { figure } = figuresOf(t, "en");
    expect(figure(1200, "arbitrage_revenue_yen")).toBe("1,200 What-if, unit, yen");
    expect(figure(3, "arbitrage_hours_limited")).toBe("3 What-if, unit, hours");
  });
  it("go with assumptions that name the dispatch and the member's own price curve", () => {
    const t = ((k: string) => k) as never;
    const rows = assumptionsOf(
      {
        base_case: null,
        spec_hash: "h",
        modifications: [
          {
            type: "add_storage",
            station_id: "S1",
            power_kw: 1,
            duration_h: 1,
            round_trip_efficiency: 1,
            dispatch: "arbitrage",
            price_yen_per_kwh: [1],
          },
        ],
      },
      null,
      undefined,
      [],
      t,
      { lang: "en" },
    );
    expect(rows.find((r) => r.label === "What-if, dispatch")?.value).toBe("What-if, dispatch, arbitrage");
    expect(rows.find((r) => r.label === "What-if, price, file")?.value).toBe("What-if, price, own");
  });
  it("name the run's one price curve for a store that took it (#2118)", () => {
    const t = ((k: string) => k) as never;
    const store = {
      type: "add_storage" as const,
      station_id: "S1",
      power_kw: 1,
      duration_h: 1,
      round_trip_efficiency: 1,
      dispatch: "arbitrage" as const,
    };
    const rows = assumptionsOf(
      { base_case: null, spec_hash: "h", modifications: [store, { ...store, station_id: "S2" }] },
      null,
      undefined,
      [],
      t,
      { lang: "en" },
    );
    expect(rows.filter((r) => r.label === "What-if, price, file").map((r) => r.value)).toEqual([
      "What-if, price, shared",
      "What-if, price, shared",
    ]);
    // #2102: given the curve the stations route says priced the station, a store with none of its own names it.
    const priced = assumptionsOf({ base_case: null, spec_hash: "h", modifications: [store] }, null, undefined, [], t, {
      lang: "en",
      price: "JEPX Tokyo FY2024",
    });
    expect(priced.find((r) => r.label === "What-if, price, used")?.value).toBe("JEPX Tokyo FY2024");
    expect(priced.some((r) => r.label === "What-if, price, file")).toBe(false);
  });
});
