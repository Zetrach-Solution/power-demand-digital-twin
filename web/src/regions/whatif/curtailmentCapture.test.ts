import { describe, expect, it } from "vitest";
import cases from "../../../../tests/fixtures/scenario_compare_cases.json";
import { SERVED_COPY } from "@/data/strings.served";
import type { ScenarioKpiRow } from "@/data/types";
import { createI18n } from "@/i18n";
import { compareRunParts, partRows } from "./compare";
import { DISPATCH_ROW, DISPATCHES, dispatchesOf, figuresOf, NEW_PART, type Part } from "./whatIf";

// #1846: curtailment capture, added storage's third dispatch (pddt_scenarios.d3_added_storage's `capture`): offered after an added PV, and its captured
// energy and share as the store's part rows after its storage rows, the share in percent.

const row = (kpi: string, value: number): ScenarioKpiRow => ({ station_id: "S1", kpi, value });
const part = (kind: Part["kind"]): Part => ({ ...NEW_PART, kind });

describe("curtailment capture", () => {
  it("is offered only on a storage part an added PV comes before", () => {
    // The storage operating schedule (#1968) reads no flow, so it is offered at every place; so is arbitrage (#2048), whose order rule is peak shaving's.
    expect(DISPATCHES).toEqual(["reverse_flow", "peak_shave", "capture", "schedule", "arbitrage"]);
    expect(DISPATCH_ROW.capture).toBe("What-if, dispatch, capture");
    expect(dispatchesOf([part("add_pv"), part("add_storage")], 1)).toEqual(DISPATCHES);
    expect(dispatchesOf([part("add_load"), part("add_pv"), part("add_storage")], 2)).toEqual(DISPATCHES);
    const unpaired = ["reverse_flow", "peak_shave", "schedule", "arbitrage"];
    expect(dispatchesOf([part("add_storage")], 0)).toEqual(unpaired);
    expect(dispatchesOf([part("add_storage"), part("add_pv")], 0)).toEqual(unpaired);
  });

  it("gives the store's captured energy and share as part rows after its storage rows, and a run without them none", () => {
    const capture = cases.cases.find((c) => c.name.startsWith("a PV then a capture store"))!;
    const rows = capture.rows.map(([station_id, kpi, value]) => ({
      station_id: String(station_id),
      kpi: String(kpi),
      value: Number(value),
    }));
    expect(
      partRows(rows, "S1")
        .filter((p) => p.position === 1)
        .map((p) => p.kpi),
    ).toEqual(["charged_energy_kwh", "discharged_energy_kwh", "captured_energy_kwh", "captured_share"]);
    const plain = [row("0.add_pv.added_energy_kwh", 10), row("1.add_storage.charged_energy_kwh", 5)];
    expect(partRows(plain, "S1").some((p) => p.kpi.startsWith("captured"))).toBe(false);
    // Two runs side by side: a run without the rows is empty on its side, never a zero.
    const base = { model_name: "estimate", alias: "champion", weather_year: 2024 };
    const parts = compareRunParts({ kpis: plain, base_case: base }, { kpis: rows, base_case: base }, "S1")!;
    expect(parts.find((p) => p.kpi === "captured_share")).toMatchObject({
      first: null,
      second: 0.25,
      difference: null,
    });
  });

  it("prints the captured energy in kWh and the share in percent under their own rows, in either language", () => {
    for (const lang of ["en", "ja"] as const) {
      const t = createI18n(SERVED_COPY, {}, lang).getFixedT(lang, "headroom");
      const { figure, change } = figuresOf(t, lang);
      expect(figure(10_950, "captured_energy_kwh")).toBe(`10,950 ${t("What-if, unit, energy")}`);
      expect(figure(0.25, "captured_share")).toBe("25%");
      expect(figure(0.125, "captured_share")).toBe("12.5%");
      expect(change(0.125, "captured_share")).toBe("+12.5%");
      for (const key of [
        "What-if, dispatch, capture",
        "What-if, kpi, captured_energy_kwh",
        "What-if, kpi, captured_share",
      ])
        expect(t(key)).not.toBe(key);
    }
  });
});
