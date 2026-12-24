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
  it("is offered at every place, sends its curve as its hourly file, and blocks Run until it has one or while a PV comes after it", () => {
    expect(dispatchesOf([store()], 0)).toContain("arbitrage");
    expect(hourlyFileOf(store())).toBe("price_yen_per_kwh");
    expect(blockers([store()])).toEqual([{ position: 0, file: "price_yen_per_kwh" }]);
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
});
