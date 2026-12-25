import { describe, expect, it, vi } from "vitest";
import { SERVED_COPY } from "@/data/strings.served";
import type { ScenarioRunStations } from "@/data/types";
import { createI18n } from "@/i18n";
import { openingOrder, printedRows } from "./ReportScreened";
import { STATIONS_MAX } from "./whatIf";

// The printed "Substations screened" (#2128): the screen's opening order, and the first STATIONS_MAX rows in the route's order, numbered.

// The data client reads the browser's address at import; these functions take no query, so it is not loaded here.
vi.mock("@/data/index", () => ({}));

type Row = ScenarioRunStations["stations"][number];
const value = (base: number) => ({ base, scenario: base + 1, change: 1 });
const row = (i: number, counted = true, reason: string | null = null): Row => ({
  station_id: `K/${i}`,
  counted,
  reason,
  firm_size_kw: 100 * i,
  arbitrage_revenue_yen: null,
  arbitrage_revenue_lost_to_margin_yen: null,
  price_curve: null,
  price_area: null,
  fiscal_year: null,
  kpis: {
    overload_hours: value(i),
    overload_energy_kwh: value(i),
    reverse_flow_hours: value(i),
    curtailed_energy_kwh: value(i),
  },
});
const i18n = createI18n(SERVED_COPY, {}, "en");
const nameOf = (key: string) => `Name ${key}`;

describe("openingOrder", () => {
  it("opens on the revenue for an arbitrage store, the firm size for an added load or PV, on the overload hours otherwise", () => {
    expect(openingOrder({ type: "add_storage", dispatch: "arbitrage" })).toBe("arbitrage_revenue_yen");
    expect(openingOrder({ type: "add_load" })).toBe("firm_size_kw");
    expect(openingOrder({ type: "add_pv" })).toBe("firm_size_kw");
    expect(openingOrder({ type: "add_storage" })).toBe("overload_hours");
    expect(openingOrder(undefined)).toBe("overload_hours");
  });
});

describe("printedRows", () => {
  // The route's order, deliberately not the keys' own order: the page keeps it.
  const all = [7, 2, 11, 0, 5, 9, 1, 3, 10, 4, 8, 6].map((i) => row(i));
  it("prints the first STATIONS_MAX rows of a 12-row answer, numbered from 1, in the route's order", () => {
    expect(STATIONS_MAX).toBeLessThan(all.length);
    const printed = printedRows(all, "firm_size_kw", nameOf, i18n, "en");
    expect(printed.map((r) => r.key)).toEqual(all.slice(0, STATIONS_MAX).map((r) => r.station_id));
    expect(printed.map((r) => r.n)).toEqual(Array.from({ length: STATIONS_MAX }, (_, i) => String(i + 1)));
    expect(printed[0]!.name).toBe("Name K/7");
    expect(printed[0]!.cells).toEqual(["700 kW"]);
  });
  it("prints the two revenues in yen by the revenue order, a null as an empty cell", () => {
    const rich = { ...row(1), arbitrage_revenue_yen: 12000, arbitrage_revenue_lost_to_margin_yen: 0 };
    const printed = printedRows([rich, row(2)], "arbitrage_revenue_yen", nameOf, i18n, "en");
    expect(printed[0]!.cells).toEqual(["12,000 yen", "0 yen"]);
    expect(printed[1]!.cells).toEqual(["", ""]);
  });
  it("prints base, scenario and change by a constraint KPI", () => {
    expect(printedRows(all, "overload_hours", nameOf, i18n, "en")[0]!.cells).toHaveLength(3);
  });
  it("keeps a not-counted row's reason, and a counted row has none", () => {
    const t = i18n.getFixedT("en", "grid-web");
    const printed = printedRows(
      [row(1), row(2, false, "series-shared"), row(3, false, null)],
      "firm_size_kw",
      nameOf,
      i18n,
      "en",
    );
    expect(printed.map((r) => r.reason)).toEqual([null, t("notCounted.series-shared"), t("Card, not counted")]);
  });
});
