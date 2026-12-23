import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { nf } from "../src/lib/time";
import { open, show, signInWithOrganisation } from "./helpers";

// A flexible load's non-firm share (#1793) on the fixture's scenario routes: the share field shows only under a flexible connection, a run at 50 percent
// sends the share as a fraction, and its load's table gains the needed share while the scenario keeps overload hours; the assumptions and the printed
// report's parts name the share. A firm load shows no field. English and Japanese, desktop and phone; axe finds nothing serious. The fixture's
// figures are synthetic: the test reads the page, never a typed figure.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

/** A4 at the CSS pixel's 96 per inch, as whatIfReport.spec.ts. */
const A4 = { width: 794, height: 1123 };

async function openTab(page: Page, lang: "en" | "ja") {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  await page.getByTestId("whatif-size_kw").fill("5000");
}

/** The modifications of the member's newest run, as the page's own data source holds the spec it submitted. */
async function newestModifications(page: Page): Promise<Record<string, unknown>[]> {
  return page.evaluate(async () => {
    const path = "/src/data/index.ts";
    const m = await import(/* @vite-ignore */ path);
    const runs = (await m.gridData.listScenarioRuns()).runs;
    return runs[0]?.modifications ?? [];
  });
}

for (const lang of ["en", "ja"] as const) {
  test(`a flexible load run at a 50 percent non-firm share shows the share it needs and its residual overload: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await openTab(page, lang);

    const share = page.getByTestId("whatif-non_firm_share");
    await expect(share).toHaveCount(0);
    await page.getByTestId("whatif-connection").selectOption("flexible");
    await expect(share).toHaveValue("100");
    await expect(page.locator('label[for$="-non_firm_share"]')).toHaveText(rows["What-if, connection, share"]!);
    await expect(page.getByTestId("whatif-part")).toContainText(rows["What-if, connection, share, hint"]!);
    // Out of its bound, the field says so and blocks the run.
    await share.fill("0");
    await expect(page.getByTestId("whatif-range")).toBeVisible();
    await share.fill("50");
    await expect(page.getByTestId("whatif-range")).toHaveCount(0);
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const [load] = await newestModifications(page);
    expect(load).toMatchObject({ type: "add_load", size_kw: 5000, connection: "flexible", non_firm_share: 0.5 });

    const table = page.getByTestId("whatif-flexible-part");
    await expect(table.locator("th").last()).toHaveText(rows["What-if, flexible, share needed"]!);
    const needed = table.locator('[data-kpi="non_firm_share_needed"] td');
    await expect(needed).toHaveText(/^\d/);
    // The fixture's stand-in margin is the year's own peak, so the load needs all of it non-firm, and at half of it overload hours remain.
    await expect(needed).toHaveText(nf(100, lang, 1));
    const zero = `${nf(0, lang, 0)} ${rows["What-if, unit, hours"]!}`;
    const overload = page.locator(
      '[data-testid="whatif-kpi"][data-kpi="overload_hours"] [data-testid="whatif-scenario"]',
    );
    await expect(overload).toContainText(rows["What-if, unit, hours"]!);
    await expect(overload).not.toHaveText(zero);
    await expect(page.getByTestId("whatif-assumptions")).toContainText(rows["What-if, connection, share"]!);
    await expect(page.getByTestId("whatif-flexible")).not.toContainText(/best|fits|recommended/i);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);

    if (info.project.name !== "desktop") return;
    // The share is one more row of the report's parts. No page count is asserted: a flexible load's report, with its curtailment duration (#1757), is
    // two A4 pages at the default share already, before this row.
    await page.setViewportSize(A4);
    await page.emulateMedia({ media: "print" });
    const report = page.getByTestId("whatif-report");
    await expect(report.getByTestId("whatif-report-parts")).toContainText(rows["What-if, connection, share"]!);
  });

  test(`a firm load shows no non-firm share field: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    await openTab(page, lang);
    await expect(page.getByTestId("whatif-connection")).toHaveValue("firm");
    await expect(page.getByTestId("whatif-non_firm_share")).toHaveCount(0);
    await page.getByTestId("whatif-connection").selectOption("flexible");
    await expect(page.getByTestId("whatif-non_firm_share")).toBeVisible();
    await page.getByTestId("whatif-connection").selectOption("firm");
    await expect(page.getByTestId("whatif-non_firm_share")).toHaveCount(0);
  });
}
