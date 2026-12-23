import { readFileSync } from "node:fs";
import { expect, test } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show, signInWithOrganisation } from "./helpers";

// An added PV's curtailment rate (#1840) on the fixture's scenario routes: a PV run's table in the firm-size section gives the firm size, then the hours
// curtailed and the share of the PV's annual energy curtailed, in percent, and the result file carries them as part1.curtailed_hours and
// part1.curtailed_share. English and Japanese, desktop and phone. The fixture's figures are synthetic: the test reads the page, never a typed figure.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

for (const lang of ["en", "ja"] as const) {
  test(`a PV run shows its firm size, hours curtailed and curtailed share, and its file carries them: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-kind").selectOption("add_pv");
    await page.getByTestId("whatif-size_kw").fill("3000");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const table = page.getByTestId("whatif-flexible").getByTestId("whatif-flexible-part");
    await expect(table).toHaveCount(1);
    await expect(table).toHaveAttribute("data-type", "add_pv");
    const kpis = table.getByTestId("whatif-flexible-kpi");
    await expect(kpis.evaluateAll((els) => els.map((e) => e.getAttribute("data-kpi")))).resolves.toEqual([
      "firm_size_kw",
      "curtailed_hours",
      "curtailed_share",
    ]);
    await expect(kpis.nth(0).locator("th")).toHaveText(rows["What-if, pv, firm size"]!);
    await expect(kpis.nth(1).locator("th")).toHaveText(rows["What-if, flexible, hours"]!);
    await expect(kpis.nth(1).locator("td")).toHaveText(new RegExp(`^\\d[\\d,.]* ${rows["What-if, unit, hours"]!}$`));
    await expect(kpis.nth(2).locator("th")).toHaveText(rows["What-if, pv, share"]!);
    await expect(kpis.nth(2).locator("td")).toHaveText(/^\d[\d,.]*%$/);
    // The curtailed energy is the run's own compare row, never a row of the PV's table.
    await expect(table).not.toContainText(rows["What-if, flexible, energy"]!);

    const [csv] = await Promise.all([page.waitForEvent("download"), page.getByTestId("whatif-download-csv").click()]);
    const text = readFileSync((await csv.path())!, "utf-8");
    expect(text).toContain('"part1.curtailed_hours"');
    expect(text).toContain('"part1.curtailed_share"');
    expect(text).toContain(rows["What-if, pv, share"]!);
  });
}
