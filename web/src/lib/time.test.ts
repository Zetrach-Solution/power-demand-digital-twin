import { beforeEach, describe, expect, test } from "vitest";
import { FIXTURE_YEAR } from "@/data/fixture";
import { initialState, isWholeYear, normaliseWindow, useGrid, wholeYear } from "@/state/store";
import { fromParams } from "@/state/url";
import { detailDomain, hourParts, nf, windowEnds, windowTicks } from "./time";

// The fixture's FY2024, as its bundle serves it; the FY2027 tests below name their own year.
const HOURS = FIXTURE_YEAR.hours;
beforeEach(() => {
  useGrid.setState({ ...initialState });
  useGrid.getState().setYear(FIXTURE_YEAR);
});

test("a figure writes the true minus and never a signed zero, in either language (#1689)", () => {
  for (const lang of ["en", "ja"] as const) {
    expect(nf(-0.04, lang, 1, true)).toBe("0.0");
    expect(nf(-0.04, lang, 1)).toBe("0");
    expect(nf(-0, lang, 0)).toBe("0");
    expect(nf(-3.21, lang, 1)).toBe("−3.2");
    expect(nf(-0.1, lang, 1, true)).toBe("−0.1");
    expect(nf(-10, lang, 1, true)).toBe("−10.0");
    expect(nf(-1234.5, lang, 1)).toBe("−1,234.5");
    expect(nf(1.5, lang, 1)).toBe("1.5");
    expect(nf(20, lang, 1, true)).toBe("20.0");
    expect(nf(-3.21, lang, 1)).not.toContain("-");
  }
});

test("a signed figure carries + or − off zero and no sign at zero (#1689)", () => {
  for (const lang of ["en", "ja"] as const) {
    expect(nf(12, lang, 0, false, true)).toBe("+12");
    expect(nf(-12, lang, 0, false, true)).toBe("−12");
    expect(nf(0, lang, 0, false, true)).toBe("0");
    expect(nf(0.3, lang, 0, false, true)).toBe("0");
    expect(nf(-0.3, lang, 0, false, true)).toBe("0");
    expect(nf(-0.04, lang, 1, true, true)).toBe("0.0");
  }
});

test("hour 0 is 1 April 2024, 00:00", () => {
  expect(hourParts(0, "en").hh).toBe("00");
  expect(hourParts(24 * 30 + 13, "en").hh).toBe("13");
});

test("the detail window is the day or week that holds the cursor, and stays inside the year", () => {
  expect(detailDomain(100, 24, HOURS)).toEqual([96, 119]);
  expect(detailDomain(96, 24, HOURS)).toEqual([96, 119]);
  expect(detailDomain(0, 24, HOURS)).toEqual([0, 23]);
  expect(detailDomain(HOURS - 1, 168, HOURS)).toEqual([HOURS - 168, HOURS - 1]);
});

// Day indices from 1 April 2024: 23 June is day 83, 10 July day 100, 3 May day 32, 23 December day 266 and 10 January 2025 day 284.
const day = (d: number, h = 0) => d * 24 + h;
test("the time window's ends write the year once, at the end in English and on the first date in Japanese", () => {
  expect(windowEnds([day(83), day(100, 23)], "en")).toEqual({ from: "23 Jun", to: "10 Jul 2024" });
  expect(windowEnds([day(83), day(100, 23)], "ja")).toEqual({ from: "2024年6月23日", to: "7月10日" }); // cjk-ok: ja-ui
});
test("an end not at midnight carries its hour; the end, an inclusive hour, is at midnight when it closes a day", () => {
  expect(windowEnds([day(32, 11), day(100, 23)], "en")).toEqual({ from: "3 May 11:00", to: "10 Jul 2024" });
  expect(windowEnds([day(83), day(100, 11)], "en")).toEqual({ from: "23 Jun", to: "10 Jul 2024 11:00" });
  expect(windowEnds([day(32, 11), day(33, 5)], "ja")).toEqual({ from: "2024年5月3日 11:00", to: "5月4日 05:00" }); // cjk-ok: ja-ui
});
// The Designer's ruling on Zetrach-Solution/power-grid-dt-history#1538: one statement of the year where the language puts it, and across 1 January the second year too. 28 December is day 271, 3 January day 277.
test("a window across the new year writes the year on both ends", () => {
  expect(windowEnds([day(271), day(277, 23)], "en")).toEqual({ from: "28 Dec 2024", to: "3 Jan 2025" });
  expect(windowEnds([day(271), day(277, 23)], "ja")).toEqual({ from: "2024年12月28日", to: "2025年1月3日" }); // cjk-ok: ja-ui
  expect(windowEnds([day(266), day(284, 23)], "en")).toEqual({ from: "23 Dec 2024", to: "10 Jan 2025" });
  expect(windowEnds([day(266), day(284, 23)], "ja")).toEqual({ from: "2024年12月23日", to: "2025年1月10日" }); // cjk-ok: ja-ui
});
test("across the new year an end that is not at midnight still carries its hour", () => {
  expect(windowEnds([day(271, 11), day(277, 5)], "en")).toEqual({ from: "28 Dec 2024 11:00", to: "3 Jan 2025 05:00" });
  expect(windowEnds([day(271, 11), day(277, 5)], "ja")).toEqual({
    from: "2024年12月28日 11:00", // cjk-ok: ja-ui
    to: "2025年1月3日 05:00", // cjk-ok: ja-ui
  });
});

test("the time bar's labels follow the window: months for the year, dates for weeks, hours for a day or two", () => {
  const year = windowTicks([0, HOURS - 1], "en");
  expect(year).toHaveLength(12);
  expect(year[0]).toEqual({ hour: 0, label: "Apr" });
  const weeks = windowTicks([720, 720 + 21 * 24 - 1], "en");
  expect(weeks.length).toBeLessThanOrEqual(8);
  expect(weeks.every((t) => t.hour % 24 === 0 && t.hour >= 720 && t.hour < 720 + 21 * 24)).toBe(true);
  expect(weeks[0]!.label).toBe("1 May");
  const day = windowTicks([30, 53], "en");
  expect(day.map((t) => t.label)).toEqual(["06:00", "12:00", "18:00", "3 Apr"]);
  for (const w of [
    [0, HOURS - 1],
    [100, 4000],
    [720, 1300],
    [30, 53],
  ] as const)
    for (const t of windowTicks(w, "ja")) expect(t.hour >= w[0] && t.hour <= w[1]).toBe(true);
});

// FY2027 runs from 1 April 2027 to 31 March 2028 and holds 29 February 2028: 366 days. Its length is the bundle's, never the page's.
describe("a fiscal year of 8,784 hours (FY2027)", () => {
  const FY2027 = { fiscalYear: 2027, start: "2027-04-01", hours: 24 * 366 };
  const last = FY2027.hours - 1;
  // 29 February 2028 is day 334 from 1 April 2027 (30 + 31 + 30 + 31 + 31 + 30 + 31 + 30 + 31 + 31 + 28 days before it).
  const leapDay = 334 * 24;
  beforeEach(() => useGrid.getState().setYear(FY2027));

  test("the whole-year window ends at hour 8,783", () => {
    expect(last).toBe(8783);
    expect(wholeYear()).toEqual([0, last]);
    expect(isWholeYear([0, last])).toBe(true);
    expect(normaliseWindow([0, 99_999])).toEqual([0, last]);
    useGrid.getState().resetTimeWindow();
    expect(useGrid.getState().timeWindow).toEqual([0, last]);
  });

  test("the address accepts hour 8,783 and refuses hour 8,784", () => {
    expect(fromParams(new URLSearchParams(`t=${last}`))).toEqual({ cursor: last });
    expect(fromParams(new URLSearchParams(`t=${last + 1}`))).toEqual({});
    expect(fromParams(new URLSearchParams(`window=8000,${last}`)).timeWindow).toEqual([8000, last]);
  });

  test("an address read before the bundle names the year keeps hour 8,783 until the year holds it", () => {
    useGrid.setState({ ...initialState });
    useGrid.getState().hydrate(fromParams(new URLSearchParams(`t=${last}&window=8000,${last}`)));
    useGrid.getState().setYear(FY2027);
    expect(useGrid.getState().timeWindow).toEqual([8000, last]);
    expect(useGrid.getState().cursor).toBe(last);
  });

  test("29 February 2028 is labelled, and the year's last hour is 31 March 2028, 23:00", () => {
    expect(hourParts(leapDay, "en").date).toContain("29 Feb 2028");
    expect(hourParts(last, "en")).toMatchObject({ hh: "23" });
    expect(hourParts(last, "en").date).toContain("31 Mar 2028");
    const days = windowTicks([leapDay - 3 * 24, leapDay + 4 * 24 - 1], "en").map((t) => t.label);
    expect(days).toContain("29 Feb");
    expect(days).toContain("1 Mar");
    const months = windowTicks([0, last], "en");
    expect(months).toHaveLength(12);
    expect([months[0]!.label, months[10]!.label, months[11]!.label]).toEqual(["Apr", "Feb", "Mar"]);
    // February holds 29 days, so March opens 31 days before the year's end and 29 days after February.
    expect(months[11]!.hour).toBe(FY2027.hours - 31 * 24);
    expect(months[11]!.hour - months[10]!.hour).toBe(29 * 24);
  });
});
