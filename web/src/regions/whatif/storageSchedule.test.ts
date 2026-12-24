import { describe, expect, it } from "vitest";
import { ApiError } from "@/data/api";
import { createFixtureData } from "@/data/fixture";
import BOUNDS from "@/data/scenarioBounds.json" with { type: "json" };
import type { ScenarioKpiRow } from "@/data/types";
import { SCHEDULE_BOUNDS, fiscalYearHours, parseLoadProfile, profileRefusal } from "./customProfile";
import { compareRows, partRows } from "./compare";
import { NEW_PART, assumptionsOf, blockers, dispatchesOf, partOf, specOf, type Part } from "./whatIf";

// #1968: a storage operating schedule, added storage's fourth dispatch (pddt_scenarios.d3_added_storage's `schedule`): the developer's own hourly plan read
// from a CSV with signed values, carried through the form's part and back, and its clipped energy as a row only where the run has it.

const H = 24;
const lines = (values: (string | number)[]) => values.join("\n");
const signed = (text: string, hours = H) => parseLoadProfile(text, hours, { signed: true });

describe("parseLoadProfile, signed", () => {
  it("reads a discharge below zero, and gives the largest charge or discharge as its peak hour", () => {
    const values = Array.from({ length: H }, (_, h) => (h < 6 ? 2 : h === 19 ? -7.5 : h > 17 ? -2 : 0));
    expect(signed(lines(values))).toEqual({ shape_kw: values, header: false, peakHour: 19 });
    // The same file as a load profile refuses each value below zero.
    const load = parseLoadProfile(lines(values), H);
    expect("problems" in load && load.problems.every((p) => p.rule === "below")).toBe(true);
  });
  it("refuses a schedule that is zero in every hour, never one that only discharges", () => {
    expect(signed(lines(new Array(H).fill(0)))).toMatchObject({ problems: [{ row: null, rule: "zero" }] });
    expect(signed(lines(new Array(H).fill(-1)))).toMatchObject({ shape_kw: new Array(H).fill(-1) });
  });
  it("names a value past the API's own bounds by its line, below as above", () => {
    expect(SCHEDULE_BOUNDS).toEqual(BOUNDS.add_storage.schedule_kw);
    expect(SCHEDULE_BOUNDS.minimum).toBe(-SCHEDULE_BOUNDS.maximum);
    const values: (string | number)[] = ["kW", ...new Array<number>(H).fill(1)];
    values[3] = SCHEDULE_BOUNDS.minimum * 2;
    values[4] = SCHEDULE_BOUNDS.maximum * 2;
    expect(signed(lines(values))).toEqual({
      header: true,
      problems: [
        { row: 4, rule: "below" },
        { row: 5, rule: "above" },
      ],
    });
  });
});

const store = (fields: Partial<Part> = {}): Part => ({
  ...NEW_PART,
  kind: "add_storage",
  values: { ...NEW_PART.values, power_kw: "500", duration_h: "2" },
  dispatch: "schedule",
  ...fields,
});

describe("a schedule store's part", () => {
  it("is offered at every place in the order, and blocks Run until it has hours to send", () => {
    expect(dispatchesOf([store()], 0)).toContain("schedule");
    expect(blockers([store()])).toEqual([{ position: 0, file: "schedule_kw" }]);
    expect(blockers([store({ schedule_kw: [1, -1] })])).toEqual([]);
    expect(blockers([store({ schedule_kw: [1, -1], dispatch: "peak_shave" })])).toEqual([]);
  });
  it("sends its plan only with its dispatch, and comes back from the run with it, so a re-opened run runs the same plan", async () => {
    const base = await createFixtureData("member").getScenarioBaseCase();
    const plan = Array.from({ length: fiscalYearHours(base.weather_year) }, (_, h) =>
      h % 24 < 4 ? 1 : h % 24 > 19 ? -1 : 0,
    );
    const [sent] = specOf(base, ["AREA_A/S01"], [store({ schedule_kw: plan })]).modifications!;
    expect(sent).toMatchObject({ type: "add_storage", dispatch: "schedule", schedule_kw: plan });
    const again = partOf(sent!);
    expect(again).toMatchObject({ kind: "add_storage", dispatch: "schedule", schedule_kw: plan });
    expect(specOf(base, ["AREA_A/S01"], [again]).modifications![0]).toEqual(sent);
    // Another dispatch sends no plan, as the API refuses one with it.
    expect(
      specOf(base, ["AREA_A/S01"], [store({ schedule_kw: plan, dispatch: "peak_shave" })]).modifications![0],
    ).not.toHaveProperty("schedule_kw");
  });
  it("reads the API's refused hour of the schedule as its file's row", () => {
    const e = new ApiError(422, { code: "invalid", errors: [{ pointer: "/modifications/0/schedule_kw/17" }] });
    expect(profileRefusal(e, [{ header: true }])?.parts.get(0)).toEqual([{ row: 19, rule: "refused" }]);
  });
});

describe("the clipped energy", () => {
  it("is a row of the fixture's schedule run, alone and as a part, and of no other run", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const plan = new Array<number>(fiscalYearHours(base.weather_year)).fill(1);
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
    const alone = await run([store({ schedule_kw: plan })]);
    const clipped = compareRows(alone, "AREA_A/S01").find((r) => r.kpi === "schedule_clipped_energy_kwh");
    // An all-charge plan finds its kept year's store full: all of it is refused.
    expect(clipped).toMatchObject({ base: null });
    expect(clipped!.scenario).toBeGreaterThan(0);
    const pv = { ...NEW_PART, kind: "add_pv" as const, values: { ...NEW_PART.values, size_kw: "500" } };
    const combined = await run([pv, store({ schedule_kw: plan })]);
    expect(partRows(combined, "AREA_A/S01").at(-1)).toMatchObject({ position: 1, kpi: "schedule_clipped_energy_kwh" });
    const plain = await run([store({ dispatch: "peak_shave" })]);
    expect(compareRows(plain, "AREA_A/S01").some((r) => r.kpi === "schedule_clipped_energy_kwh")).toBe(false);
  });
  it("is named by the assumptions as the store's dispatch", () => {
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
            dispatch: "schedule",
            schedule_kw: [1],
          },
        ],
      },
      null,
      undefined,
      [],
      t,
      { lang: "en" },
    );
    expect(rows.find((r) => r.label === "What-if, dispatch")?.value).toBe("What-if, dispatch, schedule");
  });
});
