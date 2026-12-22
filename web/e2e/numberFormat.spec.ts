import type { Locator } from "@playwright/test";
import { expect, test } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { expected, open, show, signInWithOrganisation } from "./helpers";

// MW figures are written one way (#1689): the true minus (U+2212) and never a signed zero, and one number of decimals down each number table. A member who
// runs a What-if reads the month-by-hour grid and the monthly extremes in it, and a member who opens the station grid reads its capacity column. English and
// Japanese.

const SIZE_KW = 5000;
const data = createFixtureData("member");

async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

/** A figure as the tables write it: grouped thousands, the true minus, and exactly `digits` decimals. */
const figure = (digits: number) => new RegExp(`^−?\\d{1,3}(,\\d{3})*\\.\\d{${digits}}$`, "u");

/** Every non-empty number in the cells: the text before a cell's ▲ mark of days past the margin. */
async function numbers(cells: Locator): Promise<string[]> {
  const texts = await cells.allTextContents();
  return texts.map((s) => s.split("▲")[0]!.trim()).filter((s) => s !== "");
}

for (const lang of ["en", "ja"] as const) {
  test(`the What-if month-by-hour grid and monthly extremes write one minus and fixed decimals: ${lang}`, async ({
    page,
  }) => {
    test.skip(test.info().project.name !== "desktop", "one layout carries the view; the table scrolls in its own box");
    const key = await stationWithLoad();
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(key)}`);
    await show(page, "display");
    const want = await expected(page, key, SIZE_KW);
    // The precondition: the opening side has a cell below zero, so a sign is drawn.
    expect(want.grid[want.side].flat().some((v) => Number.isFinite(v) && v < -0.05)).toBe(true);
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill(String(SIZE_KW));
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const view = page.getByTestId("whatif-monthhour");
    await expect(view).toHaveAttribute("data-side", want.side);
    const cells = view.getByTestId("whatif-monthhour-cell");
    await expect(cells).toHaveCount(12 * 24);
    const grid = await numbers(cells);
    expect(grid.length).toBeGreaterThan(0);
    for (const s of grid) {
      expect(s).not.toContain("-");
      expect(s).toMatch(figure(1));
    }
    expect(grid.some((s) => s.startsWith("−"))).toBe(true);

    for (const id of ["whatif-hourly-duration-table", "whatif-hourly-heat-table"]) {
      const table = page.getByTestId(id);
      await expect(table.getByTestId("whatif-hourly-month")).toHaveCount(12);
      for (const s of await numbers(table.locator("tbody td"))) {
        expect(s).not.toContain("-");
        expect(s).toMatch(figure(2));
      }
    }
  });

  test(`the station grid writes a whole capacity with its decimal: ${lang}`, async ({ page }) => {
    const units = (await data.getBundle()).units;
    const whole = units.find(
      (u) => u.operatingCapacityMw !== null && Number.isInteger(Math.round(u.operatingCapacityMw * 10) / 10),
    );
    // The precondition: a unit whose capacity rounds to a whole number at one decimal.
    expect(whole).toBeDefined();
    const n = Math.round(whole!.operatingCapacityMw!);
    const text = `${new Intl.NumberFormat("en-GB").format(n)}.0`;
    await page.goto(`/data/stations?lang=${lang}&g.q=${encodeURIComponent(whole!.key)}`);
    await expect(page.getByTestId("station-grid")).toBeVisible();
    if (test.info().project.name === "phone")
      await expect(page.getByTestId(`grid-card-${whole!.key}`)).toContainText(
        new RegExp(`: ${text.replace(/[.,]/g, "\\$&")}(?![\\d.,])`, "u"),
      );
    else await expect(page.getByTestId(`grid-row-${whole!.key}`).locator("td.tabular-nums").first()).toHaveText(text);
  });
}
