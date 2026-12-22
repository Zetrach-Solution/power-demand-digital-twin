import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The What-if tab's hourly result (#1564) on the fixture's scenario routes: a member runs a flat added load and, under the result, reads which hours it
// falls in: a table of the months, then the duration curve without and with the project against the operating margin, then a table of the months with the
// project and its day by hour heat map. English and Japanese; axe finds nothing serious.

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
  test(`a member runs a flat added load and reads which hours it falls in: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name !== "desktop", "one layout carries the views; the tables are the phone's view");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill("5000");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const hourly = page.getByTestId("whatif-hourly");
    await expect(hourly.locator("h4")).toHaveText(rows["What-if, hourly"]!);
    await expect(page.getByTestId("whatif-hourly-different")).toHaveCount(0);
    await expect(page.getByTestId("whatif-hourly-no-margin")).toHaveCount(0);

    const duration = page.getByTestId("whatif-hourly-duration-table");
    await expect(duration.locator("caption")).toHaveText(rows["What-if, hourly, months"]!);
    await expect(duration.getByTestId("whatif-hourly-month")).toHaveCount(12);
    await expect(page.getByTestId("whatif-hourly-duration-chart")).toHaveAttribute("data-drawn", "true");
    await expect(page.getByTestId("whatif-hourly-duration-chart")).toHaveAttribute(
      "aria-label",
      rows["What-if, hourly, duration"]!,
    );

    const heat = page.getByTestId("whatif-hourly-heat-table");
    await expect(heat.locator("caption")).toHaveText(rows["What-if, hourly, months, with"]!);
    await expect(heat.getByTestId("whatif-hourly-month")).toHaveCount(12);
    const map = hourly.getByTestId("heatmap");
    await expect(map).toHaveAttribute("aria-label", rows["What-if, hourly, heat map"]!);
    await expect(map.getByTestId("heatmap-canvas")).toHaveAttribute("data-drawn", "true");

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
