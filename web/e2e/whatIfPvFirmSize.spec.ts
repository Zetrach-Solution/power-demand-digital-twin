import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show, signInWithOrganisation } from "./helpers";

// An added PV's firm size (#1801) on the fixture's scenario routes: a PV run shows one table in the firm-size section, headed by its project row, with the
// PV's own firm-size row in kW first and no connection; a load run's table keeps the load's rows. English and Japanese, desktop and phone; axe
// finds nothing serious. The fixture's figures are synthetic: the test reads the page, never a typed figure.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function runPart(page: Page, lang: "en" | "ja", kind: "add_load" | "add_pv") {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  await page.getByTestId("whatif-kind").selectOption(kind);
  await page.getByTestId("whatif-size_kw").fill("3000");
  await page.getByTestId("whatif-submit").click();
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
}

for (const lang of ["en", "ja"] as const) {
  test(`a PV run shows its firm size in kW under the PV's own row: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await runPart(page, lang, "add_pv");

    const section = page.getByTestId("whatif-flexible");
    await expect(section.locator("h4")).toHaveText(rows["What-if, flexible"]!);
    const table = section.getByTestId("whatif-flexible-part");
    await expect(table).toHaveCount(1);
    await expect(table).toHaveAttribute("data-type", "add_pv");
    await expect(table).not.toHaveAttribute("data-connection");
    await expect(table.locator("caption")).toContainText(rows["What-if, kind, pv"]!);
    // The firm size comes first; the PV's curtailment rows after it are whatIfPvCurtailment.spec.ts's (#1840).
    const kpis = table.getByTestId("whatif-flexible-kpi").first();
    await expect(kpis).toHaveAttribute("data-kpi", "firm_size_kw");
    await expect(kpis.locator("th")).toHaveText(rows["What-if, pv, firm size"]!);
    await expect(kpis.locator("td")).toHaveText(new RegExp(`^\\d[\\d,.]* ${rows["What-if, unit, power"]!}$`));
    await expect(section).not.toContainText(/best|fits|recommended|hosting capacity/i);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });

  test(`a load run's firm-size table keeps the load's rows: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await runPart(page, lang, "add_load");

    const table = page.getByTestId("whatif-flexible-part");
    await expect(table).toHaveCount(1);
    await expect(table).toHaveAttribute("data-type", "add_load");
    await expect(table).toHaveAttribute("data-connection", "firm");
    const kpis = table.getByTestId("whatif-flexible-kpi");
    await expect(kpis.evaluateAll((els) => els.map((e) => e.getAttribute("data-kpi")))).resolves.toEqual([
      "firm_size_kw",
      "non_firm_share_needed",
    ]);
    await expect(kpis.first().locator("th")).toHaveText(rows["What-if, flexible, firm size"]!);
    await expect(kpis.first().locator("td")).toContainText(rows["What-if, unit, power"]!);
  });
}
