import { describe, expect, it } from "vitest";
import cases from "../../../../tests/fixtures/scenario_order_cases.json";
import { ApiError } from "@/data/api";
import { createFixtureData } from "@/data/fixture";
import { orderProblems, type OrderedPart } from "@/data/scenarioOrder";
import { SERVED_COPY } from "@/data/strings.served";
import {
  blockers,
  dispatchOptions,
  dispatchesOf,
  NEW_PART,
  ORDER_ROW,
  specOf,
  type Dispatch,
  type Part,
} from "./whatIf";

// The order of parts the API refuses (#1857): the shared vectors, which tests/unit/test_scenario_order_cases.py holds to the pydantic rule, through the
// form's and the fixture's one rule.

const part = (kind: Part["kind"], dispatch: Dispatch = "reverse_flow"): Part => ({
  ...NEW_PART,
  kind,
  dispatch,
  values: { ...NEW_PART.values, size_kw: "500", power_kw: "300", duration_h: "2" },
  // A schedule store (#1968) carries its plan, and an arbitrage store (#2048) its price curve, so only the order can block it.
  ...(dispatch === "schedule" ? { schedule_kw: [1, -1] } : {}),
  ...(dispatch === "arbitrage" ? { price_yen_per_kwh: [5, 30] } : {}),
});
const partsOf = (parts: OrderedPart[]) =>
  parts.map((p) => part(p.type as Part["kind"], (p.dispatch ?? "reverse_flow") as Dispatch));

describe("orderProblems, on the shared vectors", () => {
  for (const c of cases.cases as {
    name: string;
    parts: OrderedPart[];
    accepted: boolean;
    position?: number;
    rule?: string;
  }[])
    it(c.name, () => {
      const problems = orderProblems(c.parts);
      if (c.accepted) expect(problems).toEqual([]);
      else expect(problems[0]).toEqual({ position: c.position, rule: c.rule });
      // The form blocks the same parts, with no field in the way.
      expect(blockers(partsOf(c.parts))).toEqual(problems);
    });
});

describe("the fixture refuses what the API refuses", () => {
  it("throws 422 for a refused order and accepts the order moved", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const refused = specOf(base, ["A/1"], [part("add_storage", "peak_shave"), part("add_pv")]);
    await expect(data.submitScenario(refused)).rejects.toSatisfy((e) => e instanceof ApiError && e.status === 422);
    const moved = specOf(base, ["A/1"], [part("add_pv"), part("add_storage", "peak_shave")]);
    await expect(data.submitScenario(moved)).resolves.toMatchObject({ status: "queued" });
  });
});

describe("the dispatch select", () => {
  it("keeps a current dispatch no longer offered, so it shows what the request sends", () => {
    const parts = [part("add_load"), part("add_storage", "capture")];
    const offered = dispatchesOf(parts, 1);
    expect(offered).not.toContain("capture");
    expect(dispatchOptions(offered, "capture")).toEqual([
      "reverse_flow",
      "peak_shave",
      "capture",
      "schedule",
      "arbitrage",
    ]);
    expect(dispatchOptions(offered, "peak_shave")).toEqual(offered);
    expect(blockers(parts)).toEqual([{ position: 1, rule: "capture_without_pv" }]);
  });
});

describe("the copy", () => {
  it("has the lead-in and a row for each rule in both languages", () => {
    for (const lang of ["en", "ja"] as const)
      for (const row of ["What-if, submit, order", ...Object.values(ORDER_ROW)])
        expect(SERVED_COPY.headroom![lang]![row], `${lang} ${row}`).toBeTruthy();
    expect(SERVED_COPY.headroom!.en!["What-if, submit, order"]).toContain("{problems}");
    expect(SERVED_COPY.headroom!.ja!["What-if, submit, order"]).toContain("{problems}");
  });
});
