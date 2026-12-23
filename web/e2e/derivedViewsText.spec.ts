import { createFixtureData } from "../src/data/fixture";
import { expect, test } from "./base";
import { open } from "./helpers";

// The time dock's daily profile as text beside the chart (WCAG 2.2 SC 1.1.1, #1941): one list per drawn station, the highlighted station's first and named by the station, with the 24 hourly
// means and, for the highlighted station, its 10–90% band. The lists stand beside the named image, never inside it, and follow the window.

const HOURS = Array.from({ length: 24 }, (_, h) => `${String(h).padStart(2, "0")}:00`);
const NUM = "−?[\\d,]+\\.\\d";
const plain = new RegExp(`^\\d\\d:00: (—|${NUM}\u00a0MW)$`);
const banded = new RegExp(`^\\d\\d:00: (—|${NUM}\u00a0MW \\(${NUM}–${NUM}\u00a0MW\\))$`);

/** Brushes the year track from one fraction of its width to another, as a member drags it (as derivedViews.spec.ts does). */
const brush = async (page: import("@playwright/test").Page, a: number, b: number) => {
  const bed = (await page.getByTestId("window-track-bed").boundingBox())!;
  const y = bed.y + bed.height / 2;
  await page.mouse.move(bed.x + bed.width * a, y);
  await page.mouse.down();
  await page.mouse.move(bed.x + bed.width * ((a + b) / 2), y, { steps: 4 });
  await page.mouse.move(bed.x + bed.width * b, y, { steps: 4 });
  await page.mouse.up();
  const w = await page.getByTestId("time-region").getAttribute("data-window");
  expect(w).toMatch(/^\d+,\d+$/);
  return w!.split(",").map(Number) as [number, number];
};

for (const lang of ["en", "ja"] as const)
  test(`the daily profile writes each station's 24 hourly means, and the highlighted station's band, as text beside the chart: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "the dock's derived views are a wide screen's");
    const units = (await createFixtureData("member").getBundle()).units;
    const nameOf = (key: string) => units.find((u) => u.key === key)?.name ?? key;
    await open(page, `/map?lang=${lang}`);
    const map = page.getByTestId("map-region");
    const first = (await map.getAttribute("data-selected"))!;
    // A second station, so the profile draws two.
    const px = await page.evaluate(() => window.__pgdtMap!.project([136.7, 34.3]));
    await page.keyboard.down("Shift");
    await page.mouse.click(px[0], px[1]);
    await page.keyboard.up("Shift");
    await expect(map).toHaveAttribute("data-stations", `${first},AREA_B/S06`);
    const focus = (await map.getAttribute("data-selected"))!;
    const other = focus === first ? "AREA_B/S06" : first;

    const view = page.getByTestId("analysis-daily-profile");
    const lists = view.getByTestId("profile-chart-values");
    await expect(lists).toHaveCount(2);
    // The highlighted station's list first, each named by its station.
    for (const [i, key] of [focus, other].entries()) {
      await expect(lists.nth(i)).toHaveAttribute("data-station", key);
      await expect(lists.nth(i)).toHaveAttribute("aria-label", nameOf(key));
    }
    // Never inside the named image.
    await expect(view.locator('[role="img"] [data-testid="profile-chart-values"]')).toHaveCount(0);
    for (const [i, shape] of [banded, plain].entries()) {
      const items = await lists.nth(i).locator("li").allTextContents();
      expect(items.map((s) => s.slice(0, 5))).toEqual(HOURS);
      for (const s of items) expect(s).toMatch(shape);
      expect(items.some((s) => !s.endsWith("—"))).toBe(true);
    }

    // The highlighted list follows the window, and Escape returns the whole year's text.
    const lit = lists.nth(0);
    const year = (await lit.locator("li").allTextContents()).join("|");
    await brush(page, 0.3, 0.42);
    await expect.poll(async () => (await lit.locator("li").allTextContents()).join("|")).not.toBe(year);
    await page.keyboard.press("Escape");
    await expect(view).toHaveAttribute("data-window", "0,8759");
    await expect.poll(async () => (await lit.locator("li").allTextContents()).join("|")).toBe(year);
  });

// The duration curve and the heat map as text beside the chart (WCAG 2.2 SC 1.1.1, Technique G73, #1945): the curve as seven exceedance points per drawn station, the heat map as the highlighted
// station's mean and range for each period (a month over the year, a day in a window of 31 days or fewer).
const SHARES = ["0%", "10%", "25%", "50%", "75%", "90%", "100%"];
const exceed = new RegExp(`^\\d+%: (—|${NUM}\u00a0MW)$`);
const period = new RegExp(`^.+: (—|${NUM}\u00a0MW \\(${NUM}–${NUM}\u00a0MW\\))$`);
const parse = (s: string) => parseFloat(s.replace("−", "-").replace(/,/g, ""));
const texts = async (l: import("@playwright/test").Locator) => (await l.locator("li").allTextContents()).join("|");

for (const lang of ["en", "ja"] as const)
  test(`the duration curve writes each station's exceedance points, and the heat map its highlighted station's periods, as text beside the chart: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "the dock's derived views are a wide screen's");
    const units = (await createFixtureData("member").getBundle()).units;
    const nameOf = (key: string) => units.find((u) => u.key === key)?.name ?? key;
    await open(page, `/map?lang=${lang}`);
    const map = page.getByTestId("map-region");
    const first = (await map.getAttribute("data-selected"))!;
    const px = await page.evaluate(() => window.__pgdtMap!.project([136.7, 34.3]));
    await page.keyboard.down("Shift");
    await page.mouse.click(px[0], px[1]);
    await page.keyboard.up("Shift");
    await expect(map).toHaveAttribute("data-stations", `${first},AREA_B/S06`);
    const focus = (await map.getAttribute("data-selected"))!;
    const other = focus === first ? "AREA_B/S06" : first;

    const curve = page.getByTestId("analysis-duration-curve");
    const lists = curve.getByTestId("duration-chart-values");
    await expect(lists).toHaveCount(2);
    await expect(curve.locator('[role="img"] [data-testid="duration-chart-values"]')).toHaveCount(0);
    for (const [i, key] of [focus, other].entries()) {
      await expect(lists.nth(i)).toHaveAttribute("data-station", key);
      await expect(lists.nth(i)).toHaveAttribute("aria-label", nameOf(key));
      const items = await lists.nth(i).locator("li").allTextContents();
      expect(items.map((s) => s.split(":")[0])).toEqual(SHARES);
      for (const s of items) expect(s).toMatch(exceed);
      // A duration curve never rises.
      const vs = items.filter((s) => !s.endsWith("—")).map((s) => parse(s.split(": ")[1]!));
      expect(vs.length).toBeGreaterThan(0);
      for (let j = 1; j < vs.length; j++) expect(vs[j]!).toBeLessThanOrEqual(vs[j - 1]!);
    }

    const heat = page.getByTestId("analysis-heat-map");
    const box = heat.getByTestId("heatmap");
    const periods = heat.getByTestId("heatmap-values");
    await expect(periods).toHaveCount(1);
    await expect(heat.locator('[role="img"] [data-testid="heatmap-values"]')).toHaveCount(0);
    await expect(periods).toHaveAttribute("data-station", focus);
    await expect(periods).toHaveAttribute("aria-label", nameOf(focus));
    await expect(periods.locator("li")).toHaveCount(12);
    for (const s of await periods.locator("li").allTextContents()) expect(s).toMatch(period);

    // Both follow the window, and Escape returns the whole year's text.
    const curveYear = await texts(lists.nth(0));
    const heatYear = await texts(periods);
    await brush(page, 0.3, 0.36);
    await expect.poll(() => texts(lists.nth(0))).not.toBe(curveYear);
    await expect.poll(() => texts(periods)).not.toBe(heatYear);
    const days = Number(await box.getAttribute("data-days"));
    expect(days).toBeLessThanOrEqual(31);
    await expect(periods.locator("li")).toHaveCount(days);
    for (const s of await periods.locator("li").allTextContents()) expect(s).toMatch(period);
    await page.keyboard.press("Escape");
    await expect(curve).toHaveAttribute("data-window", "0,8759");
    await expect.poll(() => texts(lists.nth(0))).toBe(curveYear);
    await expect.poll(() => texts(periods)).toBe(heatYear);
  });
