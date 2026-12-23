import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { nf } from "../src/lib/time";
import { open, show, signInWithOrganisation } from "./helpers";

// The What-if tab's efficiency sensitivity (#1785) on the fixture's scenario routes: a member runs added storage at the form's default efficiency and, under
// the sensitivity curve, reads one row per round-trip efficiency, the one entered marked; a PV run has no such table. English and Japanese, desktop and phone;
// axe finds nothing serious. The fixture's figures are synthetic: the test reads the page, never a typed figure.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function runPart(page: Page, lang: "en" | "ja", kind: "add_storage" | "add_pv") {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  await page.getByTestId("whatif-kind").selectOption(kind);
  if (kind === "add_storage") {
    await page.getByTestId("whatif-power_kw").fill("2000");
    await page.getByTestId("whatif-duration_h").fill("4");
  } else await page.getByTestId("whatif-size_kw").fill("3000");
  await page.getByTestId("whatif-submit").click();
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
  await expect(page.getByTestId("whatif-curve")).toBeVisible();
}

for (const lang of ["en", "ja"] as const) {
  test(`a storage run shows its efficiency sensitivity under the curve: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await runPart(page, lang, "add_storage");

    const table = page.getByTestId("whatif-curve").getByTestId("whatif-efficiency-table");
    await expect(table.locator("caption")).toHaveText(rows["What-if, efficiency sensitivity"]!);
    await expect(table.locator("thead th")).toHaveText([
      rows["What-if, efficiency"]!,
      ...(
        [
          ["overload_hours", "What-if, unit, hours"],
          ["overload_energy_kwh", "What-if, unit, energy, large"],
          ["reverse_flow_hours", "What-if, unit, hours"],
          ["curtailed_energy_kwh", "What-if, unit, energy, large"],
        ] as const
      ).map(([kpi, unit]) =>
        rows["What-if, efficiency sensitivity, column"]!.replace("{kpi}", rows[`What-if, kpi, ${kpi}`]!).replace(
          "{unit}",
          rows[unit]!,
        ),
      ),
    ]);
    const points = table.getByTestId("whatif-efficiency-point");
    await expect(points).toHaveCount(5);
    await expect(points.locator("th")).toHaveText([
      `${nf(80, lang, 0)}%`,
      `${nf(85, lang, 0)}%`,
      `${nf(90, lang, 0)}%`,
      `${nf(95, lang, 0)}%`,
      // The form's default efficiency is lossless, so the 100 percent row is the run's own.
      rows["What-if, efficiency sensitivity, entered"]!.replace("{efficiency}", `${nf(100, lang, 0)}%`),
    ]);
    // Below the curve's own tables, and figures only.
    const order = await page
      .getByTestId("whatif-curve")
      .locator('[data-testid="whatif-curve-overload-table"], [data-testid="whatif-efficiency-table"]')
      .evaluateAll((els) => els.map((e) => e.getAttribute("data-testid")));
    expect(order).toEqual(["whatif-curve-overload-table", "whatif-efficiency-table"]);
    await expect(table).not.toContainText(/best|fits|recommended/i);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif-curve"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });

  test(`a PV run shows no efficiency sensitivity: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    await runPart(page, lang, "add_pv");
    await expect(page.getByTestId("whatif-curve-overload-table")).toBeVisible();
    await expect(page.getByTestId("whatif-efficiency-table")).toHaveCount(0);
  });
}
