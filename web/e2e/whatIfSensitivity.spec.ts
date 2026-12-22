import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The What-if tab's sensitivity curve (#1544) on the fixture's scenario routes: a member runs a flat added load, and under the result reads the same project at the
// sweep's sizes, as a table and then a chart of overload hours against project size, with no second run. A flat load curtails nothing, so the curtailed curve is not
// drawn. English and Japanese; axe finds nothing serious.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function signInWithOrganisation(page: Page) {
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    m.setSignedIn({ account: "Test User", organisation: "fixture-org", signOut: async () => undefined });
  });
}

for (const lang of ["en", "ja"] as const)
  test(`a member runs a flat added load and reads its curve over the project's size: ${lang}`, async ({ page }) => {
    test.skip(
      test.info().project.name !== "desktop",
      "one layout carries the curve; the tables are the phone's view of it",
    );
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill("5000");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    await expect(page.getByTestId("whatif-compare")).toBeVisible();
    const curve = page.getByTestId("whatif-curve");
    await expect(curve).toContainText(rows["What-if, curve"]!);
    await expect(page.getByTestId("whatif-curve-none")).toHaveCount(0);
    const table = page.getByTestId("whatif-curve-overload-table");
    await expect(table.locator("caption")).toHaveText(rows["What-if, curve, overload"]!);
    // 0, the seven sweep sizes and the size entered: 5 MW, marked as entered.
    await expect(table.getByTestId("whatif-curve-point")).toHaveCount(9);
    await expect(table.locator('[data-percent="100"] th')).toHaveText(
      rows["What-if, curve, entered"]!.replace("{size}", "5"),
    );
    await expect(table.locator('[data-percent="400"] th')).toHaveText("20");
    await expect(page.getByTestId("whatif-curve-overload-chart")).toHaveAttribute("data-drawn", "true");
    await expect(page.getByTestId("whatif-curve-overload-chart")).toHaveAttribute(
      "aria-label",
      rows["What-if, curve, overload"]!,
    );
    await expect(page.getByTestId("whatif-curve-curtailed-table")).toHaveCount(0);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
