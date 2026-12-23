import { describe, expect, it } from "vitest";
import { SERVED_COPY } from "@/data/strings.served";
import type { ScenarioKpiRow } from "@/data/types";
import { createI18n } from "@/i18n";
import { connectionKpiRow, connectionKpis, loadConnectionsOf } from "./compare";
import { connectionRowsOf, type Modification } from "./whatIf";

// #1840: an added PV's curtailed hours and the share of its annual energy curtailed (pddt_scenarios.d1_added_pv), as its connection rows after its sizes.

const row = (kpi: string, value: number): ScenarioKpiRow => ({ station_id: "A/1", kpi, value });
const pv: Modification = { type: "add_pv", station_id: "A/1", size_kw: 150 };
const load: Modification = {
  type: "add_load",
  station_id: "A/1",
  size_kw: 60,
  profile: "flat",
  connection: "flexible",
};

describe("an added PV's curtailment rows", () => {
  it("read its curtailed hours and share by the engine's names, its energy left to the run's own row", () => {
    const rows = [
      row("0.add_pv.firm_size_kw", 30),
      row("0.add_pv.curtailed_energy_kwh", 43_800),
      row("0.add_pv.curtailed_hours", 365),
      row("0.add_pv.curtailed_share", 0.25),
      row("1.add_load.firm_size_kw", 0),
    ];
    const [solar] = loadConnectionsOf(rows, "A/1", [pv, load]);
    expect(solar).toMatchObject({ connection: null, curtailedHours: 365, curtailedKwh: null, curtailedShare: 0.25 });
    expect(connectionKpis(solar!)).toEqual([
      { kpi: "firm_size_kw", value: 30 },
      { kpi: "curtailed_hours", value: 365 },
      { kpi: "curtailed_share", value: 0.25 },
    ]);
    expect(connectionKpiRow("add_pv", "curtailed_hours")).toBe("What-if, flexible, hours");
    expect(connectionKpiRow("add_pv", "curtailed_share")).toBe("What-if, pv, share");
    // A run of one PV reads the bare rows the fixture serves.
    const [alone] = loadConnectionsOf(
      [row("firm_size_kw", 30), row("curtailed_hours", 0), row("curtailed_share", 0)],
      "A/1",
      [pv],
    );
    expect(connectionKpis(alone!).map((k) => k.kpi)).toEqual(["firm_size_kw", "curtailed_hours", "curtailed_share"]);
  });

  it("print the hours under 'Hours curtailed' and the share in percent, in either language", () => {
    const rows = [row("firm_size_kw", 1500), row("curtailed_hours", 365), row("curtailed_share", 0.125)];
    for (const lang of ["en", "ja"] as const) {
      const t = createI18n(SERVED_COPY, {}, lang).getFixedT(lang, "headroom");
      const [solar] = loadConnectionsOf(rows, "A/1", [pv]);
      expect(connectionRowsOf(solar!, t, lang).map((r) => [r.kpi, r.label, r.value])).toEqual([
        ["firm_size_kw", t("What-if, pv, firm size"), `1,500 ${t("What-if, unit, power")}`],
        ["curtailed_hours", t("What-if, flexible, hours"), `365 ${t("What-if, unit, hours")}`],
        ["curtailed_share", t("What-if, pv, share"), "12.5%"],
      ]);
      expect(t("What-if, pv, share")).not.toBe("What-if, pv, share");
    }
  });

  it("show a run from before #1840 its sizes alone, never a zero", () => {
    const t = createI18n(SERVED_COPY, {}, "en").getFixedT("en", "headroom");
    const [solar] = loadConnectionsOf(
      [row("0.add_pv.firm_size_kw", 30), row("0.add_pv.curtailed_energy_kwh", 5)],
      "A/1",
      [pv, load],
    );
    expect(solar).toMatchObject({ curtailedHours: null, curtailedShare: null });
    expect(connectionRowsOf(solar!, t, "en").map((r) => r.kpi)).toEqual(["firm_size_kw"]);
  });

  it("leave a flexible load's rows as they were", () => {
    const rows = [
      row("firm_size_kw", 0),
      row("load_curtailed_hours", 12),
      row("load_curtailed_energy_kwh", 4000),
      row("load_curtailed_share", 0.25),
      row("curtailed_hours", 99),
      row("curtailed_share", 0.9),
    ];
    const [flexible] = loadConnectionsOf(rows, "A/1", [load]);
    expect(connectionKpis(flexible!).map((k) => k.kpi)).toEqual([
      "firm_size_kw",
      "load_curtailed_hours",
      "load_curtailed_energy_kwh",
      "load_curtailed_share",
    ]);
  });
});
