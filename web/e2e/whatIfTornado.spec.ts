import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show, signInWithOrganisation } from "./helpers";

// The What-if tab's input sensitivity (#1821) on the fixture's scenario routes: a member runs an added load with a store and, under the sensitivity curve,
// reads one row per input moved, widest swing first, as a table and then a chart; a PV run alone has none. English and Japanese, desktop and phone; axe
// finds nothing serious. The fixture's figures are synthetic: the test reads the page, never a typed figure.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function run(page: Page, lang: "en" | "ja", withStore: boolean) {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  const part = (i: number) => page.locator(`[data-testid="whatif-part"][data-position="${i}"]`);
  await part(0)
    .getByTestId("whatif-kind")
    .selectOption(withStore ? "add_load" : "add_pv");
  await part(0).getByTestId("whatif-size_kw").fill("3000");
  if (withStore) {
    await page.getByTestId("whatif-add-part").click();
    await part(1).getByTestId("whatif-kind").selectOption("add_storage");
    await part(1).getByTestId("whatif-power_kw").fill("1000");
    await part(1).getByTestId("whatif-duration_h").fill("2");
  }
  await page.getByTestId("whatif-submit").click();
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
  await expect(page.getByTestId("whatif-curve")).toBeVisible();
}

for (const lang of ["en", "ja"] as const) {
  test(`a load-plus-storage run shows its tornado, widest swing first: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await run(page, lang, true);

    const tornado = page.getByTestId("whatif-tornado");
    await expect(tornado.getByRole("heading")).toHaveText(rows["What-if, tornado"]!);
    const table = tornado.getByTestId("whatif-tornado-table");
    await expect(table.locator("caption")).toHaveText(rows["What-if, tornado, measure, overload"]!);
    await expect(table.locator("thead th")).toHaveText([
      rows["What-if, assumptions, item"]!,
      rows["What-if, tornado, low"]!,
      rows["What-if, tornado, high"]!,
      rows["What-if, tornado, entered"]!,
    ]);
    const bars = table.getByTestId("whatif-tornado-bar");
    // The size, the stores' efficiency and duration and the load's profile; the load is firm, so no non-firm share.
    await expect(bars).toHaveCount(4);
    const inputs = await bars.evaluateAll((els) => els.map((e) => e.getAttribute("data-input")!));
    expect([...inputs].sort()).toEqual(["duration", "efficiency", "profile", "size"]);
    await expect(bars.locator("th")).toHaveText(inputs.map((i) => rows[`What-if, tornado, input, ${i}`]!));
    const swings = await bars.evaluateAll((els) => els.map((e) => Number(e.getAttribute("data-swing"))));
    expect(swings).toEqual([...swings].sort((a, b) => b - a));
    await expect(tornado.getByTestId("whatif-tornado-chart")).toBeVisible();
    await expect(tornado).not.toContainText(/best|recommended|rank|hosting capacity/i);

    // Under the sensitivity curve.
    const order = await page
      .locator('[data-testid="whatif-curve"], [data-testid="whatif-tornado"]')
      .evaluateAll((els) => els.map((e) => e.getAttribute("data-testid")));
    expect(order).toEqual(["whatif-curve", "whatif-tornado"]);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif-tornado"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });

  test(`a PV run alone shows no tornado: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    await run(page, lang, false);
    await expect(page.getByTestId("whatif-curve-overload-table")).toBeVisible();
    await expect(page.getByTestId("whatif-tornado")).toHaveCount(0);
  });
}
