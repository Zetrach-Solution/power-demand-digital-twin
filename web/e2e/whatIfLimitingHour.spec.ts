import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { hourParts } from "../src/lib/time";
import type { LimitingHour } from "../src/regions/whatif/whatIf";
import { open, show } from "./helpers";

// The What-if tab's limiting hour (#1625) on the fixture's scenario routes: a member runs a flat added load and, under the hourly result's intro, reads the
// side of the operating margin and the date and hour the year with the project comes nearest to or goes past it. The test computes the same limiting hour
// from the fixture's year and the run's hourly delta. English and Japanese; axe finds nothing serious.

const SIZE_KW = 5000;
const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

/**
 * The limiting hour the page should show, from the fixture's own year, headroom record and hourly route for the same project. The functions run in the
 * page, through Vite, which loads the module's JSON import that Node refuses.
 */
async function expected(page: Page, key: string): Promise<LimitingHour> {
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
        { net_flow_kw: delta, operating_margin: margin, baseCase, current: true },
      );
      return m.limitingHour(year!)!;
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

for (const lang of ["en", "ja"] as const)
  test(`a member runs a flat added load and reads its limiting hour: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name !== "desktop", "one layout carries the view");
    const rows = SERVED_COPY.headroom![lang]!;
    const key = await stationWithLoad();
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(key)}`);
    await show(page, "display");
    const limit = await expected(page, key);
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill(String(SIZE_KW));
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const list = page.getByTestId("whatif-limiting");
    await expect(list).toHaveAttribute("data-side", limit.side);
    const { date, hh } = hourParts(limit.hour, lang);
    const side = rows[limit.side === "forward" ? "Headroom, side, load" : "Headroom, side, reverse flow"]!;
    await expect(list.locator("dd").nth(0)).toHaveText(side);
    await expect(list.locator("dd").nth(1)).toHaveText(
      rows["What-if, limiting, at"]!.replace("{date}", date).replace("{hh}", hh),
    );
    await expect(list.locator("dt").nth(0)).toHaveText(rows["What-if, limiting, side"]!);
    await expect(list.locator("dt").nth(1)).toHaveText(rows["What-if, limiting, hour"]!);
    await expect(list.locator("dt")).toHaveCount(7);
    await expect(list).not.toContainText(/headroom|available|fits|hosting capacity/i);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
