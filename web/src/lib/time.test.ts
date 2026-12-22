import { expect, test } from "vitest";
import { detailDomain, hourParts, nf, windowEnds, windowTicks } from "./time";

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
  expect(detailDomain(100, 24, 8760)).toEqual([96, 119]);
  expect(detailDomain(96, 24, 8760)).toEqual([96, 119]);
  expect(detailDomain(0, 24, 8760)).toEqual([0, 23]);
  expect(detailDomain(8759, 168, 8760)).toEqual([8592, 8759]);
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
  const year = windowTicks([0, 8759], "en");
  expect(year).toHaveLength(12);
  expect(year[0]).toEqual({ hour: 0, label: "Apr" });
  const weeks = windowTicks([720, 720 + 21 * 24 - 1], "en");
  expect(weeks.length).toBeLessThanOrEqual(8);
  expect(weeks.every((t) => t.hour % 24 === 0 && t.hour >= 720 && t.hour < 720 + 21 * 24)).toBe(true);
  expect(weeks[0]!.label).toBe("1 May");
  const day = windowTicks([30, 53], "en");
  expect(day.map((t) => t.label)).toEqual(["06:00", "12:00", "18:00", "3 Apr"]);
  for (const w of [
    [0, 8759],
    [100, 4000],
    [720, 1300],
    [30, 53],
  ] as const)
    for (const t of windowTicks(w, "ja")) expect(t.hour >= w[0] && t.hour <= w[1]).toBe(true);
});
