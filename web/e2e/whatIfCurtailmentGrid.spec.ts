import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { nf } from "../src/lib/time";
import { open, show, signInWithOrganisation } from "./helpers";

// The What-if tab's month-by-hour curtailment (#1713) on the fixture's scenario routes: a member runs an added load on a flexible connection and, under
// the month-by-hour headroom, reads a 12 × 24 table of the energy curtailed, whose cells sum to the flexible table's "Energy curtailed"; a firm load's run
// has no such section. English and Japanese; axe finds nothing serious. The fixture's figures are synthetic: the test reads the page, never a typed figure.

const SIZE_KW = 5000;
const JAPANESE = /[\p{sc=Hiragana}\p{sc=Katakana}\p{sc=Han}]/u;
const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function runLoad(page: Page, lang: "en" | "ja", connection: "firm" | "flexible") {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  await page.getByTestId("whatif-size_kw").fill(String(SIZE_KW));
  await page.getByTestId("whatif-connection").selectOption(connection);
  await page.getByTestId("whatif-submit").click();
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
  await expect(page.getByTestId("whatif-hourly")).toBeVisible();
}

for (const lang of ["en", "ja"] as const)
  test(`a flexible load's run shows when its curtailment falls, summing to its curtailed energy: ${lang}`, async ({
    page,
  }) => {
    test.skip(test.info().project.name !== "desktop", "one layout carries the view; the table scrolls in its own box");
    const rows = SERVED_COPY.headroom![lang]!;
    await runLoad(page, lang, "flexible");

    const view = page.getByTestId("whatif-curtail");
    await expect(view).toHaveAttribute("data-side", "load");
    await expect(view.getByRole("heading")).toHaveText(rows["What-if, curtailment grid"]!);
    if (lang === "ja") await expect(view.getByRole("heading")).toHaveText(JAPANESE);
    const table = view.locator("table");
    await expect(table.locator("caption")).toHaveText(
      rows["What-if, curtailment grid, caption"]!.replace(
        "{side}",
        rows["What-if, curtailment grid, flexible"]!,
      ).replace("{unit}", rows["What-if, unit, energy"]!),
    );
    await expect(table.locator("tbody tr")).toHaveCount(12);
    await expect(table.getByTestId("whatif-curtail-cell")).toHaveCount(12 * 24);
    await expect(view).toContainText(rows["What-if, flexible, caveat"]!);

    // The cells' energy, summed, is the flexible table's "Energy curtailed" as the page prints it.
    const cells = await table
      .getByTestId("whatif-curtail-cell")
      .evaluateAll((tds) => tds.map((td) => Number(td.getAttribute("data-kwh"))));
    const sum = cells.reduce((s, v) => s + v, 0);
    expect(sum).toBeGreaterThan(0);
    const energy = page
      .getByTestId("whatif-flexible-kpi")
      .filter({ has: page.getByRole("rowheader", { name: rows["What-if, flexible, energy"]!, exact: true }) })
      .locator("td");
    await expect(energy).toHaveText(`${nf(sum, lang, 0)} ${rows["What-if, unit, energy"]!}`);
    await expect(view).not.toContainText(/best|fits|available|hosting capacity/i);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });

test("a firm load's run shows no curtailment grid", async ({ page }) => {
  test.skip(test.info().project.name !== "desktop", "one layout carries the view");
  await runLoad(page, "en", "firm");
  await expect(page.getByTestId("whatif-monthhour")).toBeVisible();
  await expect(page.getByTestId("whatif-curtail")).toHaveCount(0);
});
