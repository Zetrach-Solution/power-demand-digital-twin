import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { nf } from "../src/lib/time";
import type { GridSide, MonthHourGrid } from "../src/regions/whatif/whatIf";
import { open, show } from "./helpers";

// The What-if tab's month-by-hour headroom (#1659) on the fixture's scenario routes: a member runs a flat added load and, under the limiting hour, reads a
// 12 × 24 table of the least headroom with the project, opening on the limiting hour's side, and switches it to the other side. The test computes the same
// grid from the fixture's year and the run's hourly delta. English and Japanese; axe finds nothing serious.

const SIZE_KW = 5000;
const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

/** The grid and its opening side the page should show, from the fixture's own routes; the functions run in the page, through Vite, as whatIfLimitingHour's do. */
async function expected(page: Page, key: string): Promise<{ grid: MonthHourGrid; side: GridSide }> {
  const base = await data.getScenarioBaseCase();
  const { run_id } = await data.submitScenario({
    base_case: base,
    modifications: [{ type: "add_load", station_id: key, size_kw: SIZE_KW, profile: "flat", connection: "firm" }],
  });
  while ((await data.getScenarioRun(run_id)).status !== "succeeded");
  const capacityMw = (await data.getHeadroom(key, "load"))!.operatingCapacityMw ?? null;
  const net = Array.from((await data.getYear(key)).net);
  const { net_flow_kw, operating_margin } = await data.getScenarioHourly(run_id, key);
  return page.evaluate(
    async ([net, delta, margin, capacityMw, baseCase]) => {
      const path = "/src/regions/whatif/whatIf.ts";
      const m = (await import(/* @vite-ignore */ path)) as typeof import("../src/regions/whatif/whatIf");
      const year = m.hourlyWithProject(
        { net, baseCase, capacityMw },
        { net_flow_kw: delta, operating_margin: margin, baseCase },
      )!;
      return { grid: m.monthHourHeadroom(year)!, side: m.GRID_SIDE[m.limitingHour(year)!.side] };
    },
    [net, Array.from(net_flow_kw), operating_margin, capacityMw, base] as const,
  );
}

async function signInWithOrganisation(page: Page) {
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    m.setSignedIn({ account: "Test User", organisation: "fixture-org", signOut: async () => undefined });
  });
}

const ROW = { load: "What-if, monthhour, forward", reverse: "What-if, monthhour, reverse" } as const;

for (const lang of ["en", "ja"] as const)
  test(`a member runs a flat added load and reads its month-by-hour headroom: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name !== "desktop", "one layout carries the view; the table scrolls in its own box");
    const rows = SERVED_COPY.headroom![lang]!;
    const key = await stationWithLoad();
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(key)}`);
    await show(page, "display");
    const want = await expected(page, key);
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill(String(SIZE_KW));
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const view = page.getByTestId("whatif-monthhour");
    const table = view.locator("table");
    for (const side of [want.side, want.side === "load" ? "reverse" : "load"] as const) {
      if (side !== want.side) await view.getByTestId(`whatif-monthhour-${side}`).click();
      await expect(view).toHaveAttribute("data-side", side);
      await expect(view.getByTestId(`whatif-monthhour-${side}`)).toHaveAttribute("aria-pressed", "true");
      await expect(table.locator("caption")).toHaveText(
        rows["What-if, monthhour"]!.replace("{side}", rows[ROW[side]]!),
      );
      await expect(table.locator("tbody tr")).toHaveCount(12);
      await expect(table.locator("thead th[scope=col]")).toHaveCount(25);
      await expect(table.getByTestId("whatif-monthhour-cell")).toHaveCount(12 * 24);
      // April at 18:00, the fixture's evening: its value as the helper gives it, to one decimal.
      const v = want.grid[side][0]![18]!;
      await expect(table.locator("tbody tr").nth(0).getByTestId("whatif-monthhour-cell").nth(18)).toContainText(
        nf(v, lang, 1),
      );
    }
    await expect(view).not.toContainText(/best|fits|available|hosting capacity/i);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
