import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { nf } from "../src/lib/time";
import { open, openKey, show, signInWithOrganisation } from "./helpers";

// Battery siting (#2073, #2139): an arbitrage store screened at every counted substation of an area opens "Substations screened" on the first store's trading
// revenue, as the route orders it: the scope line and the two revenue columns of that order, its file, and "Colour the map by trading revenue", which draws
// the run's revenues on the headroom map with their own key. The fixture serves the order with no revenue, so every row's cells are empty and every
// substation of the run is hatched. No row names a pick or a ranking. English and Japanese, desktop.

const data = createFixtureData("member");

/** A counted station with a load headroom value, the inspector's. */
async function focusStation(): Promise<string> {
  for (const u of (await data.getBundle()).units)
    if (u.rankingEligible && (await data.getHeadroom(u.key, "load"))) return u.key;
  throw new Error("the fixture has no counted station with a load headroom value");
}

const rowKeys = (page: Page) =>
  page.getByTestId("whatif-screened-row").evaluateAll((rows) => rows.map((r) => r.getAttribute("data-key")));

for (const lang of ["en", "ja"] as const) {
  test(`an arbitrage area screening opens on the trading revenue, its file and its map layer follow: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "one layout carries the table and the key; desktop");
    const rows = SERVED_COPY.headroom![lang]!;
    const controls = SERVED_COPY["workbench-controls"]![lang]!;
    const focus = await focusStation();
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(focus)}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-kind").selectOption("add_storage");
    await page.getByTestId("whatif-power_kw").fill("500");
    await page.getByTestId("whatif-duration_h").fill("2");
    await page.getByTestId("whatif-dispatch").selectOption("arbitrage");
    await page.getByTestId("whatif-where-area").check();
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    // The revenue order is offered first and is the default; the rows are the route's, in its order.
    const select = page.getByTestId("whatif-screened-order");
    await expect(select).toHaveValue("arbitrage_revenue_yen");
    await expect(select.locator("option").first()).toHaveText(rows["What-if, sites, order, revenue"]!);
    await expect(page.getByTestId("whatif-screened-row").first()).toBeVisible();
    const table = page.getByTestId("whatif-screened-table");
    const shown = await rowKeys(page);
    expect(shown.length).toBeGreaterThan(1);
    const scope = page.getByTestId("whatif-screened-scope");
    await expect(scope).toContainText(rows["What-if, sites, scope, revenue"]!.split("{counted}")[0]!.split("{n}")[0]!);
    for (const kpi of ["arbitrage_revenue_yen", "arbitrage_revenue_lost_to_margin_yen"])
      await expect(table.locator("thead")).toContainText(rows[`What-if, kpi, ${kpi}`]!);
    // A null revenue is an empty cell, never 0.
    await expect(page.getByTestId("whatif-screened-revenue").first()).toHaveText("");
    await expect(page.getByTestId("whatif-screened-revenue-lost").first()).toHaveText("");

    // The file follows the order: the route's name for it.
    const [download] = await Promise.all([
      page.waitForEvent("download"),
      page.getByTestId("whatif-screened-download").click(),
    ]);
    expect(download.suggestedFilename()).toMatch(/^pddt_whatif_screening_revenue_yen_/);

    // The layer: every row of the run on the headroom map, with its own key; hatched where there is no revenue.
    const region = page.getByTestId("map-region");
    await expect(region).toHaveAttribute("data-fill", "headroom");
    const toggle = page.getByTestId("whatif-screened-revenue-layer");
    await expect(toggle).toHaveText(rows["What-if, sites, colour by revenue"]!);
    await expect(toggle).toHaveAttribute("aria-pressed", "false");
    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-pressed", "true");
    await expect(region).toHaveAttribute("data-fill", "revenue");
    await expect(region).toHaveAttribute("data-fill-cap", "0");
    await openKey(page);
    await expect(page.getByTestId("legend-body")).toContainText(controls["Legend, revenue"]!);
    await expect(page.getByTestId("legend-ends")).toHaveText(`0${nf(0, lang, 0)} ${rows["What-if, unit, yen"]!}`);
    await expect(page.getByTestId("legend-no-value-short")).toHaveText(controls["Legend mark, revenue, no value"]!);
    const png = info.outputPath(`revenue-layer-${lang}.png`);
    await page.screenshot({ path: png });
    await info.attach(`revenue-layer-${lang}.png`, { path: png, contentType: "image/png" });

    // No row names a pick or a ranking.
    await expect(page.getByTestId("whatif-screened")).not.toContainText(/\b(best|top|recommended|candidate|rank)/i);
    await expect(page.getByTestId("legend-body")).not.toContainText(/\b(best|top|recommended|candidate|rank)/i);

    // A new order clears the layer, and a constraint KPI offers none.
    await select.selectOption("overload_hours");
    await expect(region).toHaveAttribute("data-fill", "headroom");
    await expect(toggle).toHaveCount(0);
  });
}
