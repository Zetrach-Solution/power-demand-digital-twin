import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show, signInWithOrganisation } from "./helpers";

// The storage-backed firm size (#1809) on the fixture's scenario routes: a PV run and a load run, each with a store, show the row after the firm size, under
// the part type's own row, in kW; a PV run alone does not. English and Japanese, desktop and phone; axe finds nothing serious. The fixture's figures are a
// synthetic stand-in: the test reads the page, never a typed figure.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function run(page: Page, lang: "en" | "ja", kind: "add_load" | "add_pv", withStore: boolean) {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  const part = (i: number) => page.locator(`[data-testid="whatif-part"][data-position="${i}"]`);
  await part(0).getByTestId("whatif-kind").selectOption(kind);
  await part(0).getByTestId("whatif-size_kw").fill("3000");
  if (withStore) {
    await page.getByTestId("whatif-add-part").click();
    await part(1).getByTestId("whatif-kind").selectOption("add_storage");
    await part(1).getByTestId("whatif-power_kw").fill("1000");
    await part(1).getByTestId("whatif-duration_h").fill("2");
  }
  await page.getByTestId("whatif-submit").click();
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
}

for (const lang of ["en", "ja"] as const) {
  for (const [kind, row] of [
    ["add_pv", "What-if, pv, storage-backed firm size"],
    ["add_load", "What-if, flexible, storage-backed firm size"],
  ] as const) {
    test(`a ${kind} run with storage shows its storage-backed firm size in kW: ${lang}`, async ({ page }, info) => {
      test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
      const rows = SERVED_COPY.headroom![lang]!;
      await run(page, lang, kind, true);

      const table = page.getByTestId("whatif-flexible-part");
      await expect(table).toHaveCount(1);
      await expect(table).toHaveAttribute("data-type", kind);
      const kpis = table.getByTestId("whatif-flexible-kpi");
      await expect(kpis.nth(0)).toHaveAttribute("data-kpi", "firm_size_kw");
      const backed = kpis.nth(1);
      await expect(backed).toHaveAttribute("data-kpi", "storage_backed_firm_size_kw");
      await expect(backed.locator("th")).toHaveText(rows[row]!);
      await expect(backed.locator("td")).toHaveText(new RegExp(`^\\d[\\d,.]* ${rows["What-if, unit, power"]!}$`));
      await expect(page.getByTestId("whatif-flexible")).not.toContainText(/best|fits|recommended|hosting capacity/i);

      const result = await new AxeBuilder({ page })
        .include('[data-testid="whatif"]')
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
    });
  }

  test(`a PV run alone shows no storage-backed firm size: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    await run(page, lang, "add_pv", false);
    const kpis = page.getByTestId("whatif-flexible-part").getByTestId("whatif-flexible-kpi");
    // Its firm size and its curtailment rows (#1840), and no storage-backed firm size.
    await expect(kpis.evaluateAll((els) => els.map((e) => e.getAttribute("data-kpi")))).resolves.toEqual([
      "firm_size_kw",
      "curtailed_hours",
      "curtailed_share",
    ]);
  });
}
