import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { mapArrives, open, show, signInWithOrganisation } from "./helpers";

// A member cancels a queued or running run of their own (#2189) on the fixture's scenario routes, as whatIfRename.spec.ts drives them: the run is
// submitted and cancelled while the fixture still holds it in flight; its row reads Cancelled, Cancel is gone, polling has stopped and the run is not
// ticked for comparison; after a reload the row still reads Cancelled. English and Japanese, desktop and phone; axe finds nothing serious in the list.

const data = createFixtureData("member");
/** A station the fixture gives a load headroom value, as whatIf.spec.ts picks it. */
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function openTab(page: Page) {
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
}

for (const lang of ["en", "ja"] as const)
  test(`a member cancels a run in flight and finds it cancelled after a reload: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await openTab(page);

    // The fixture holds a run queued, then running, for its first polls: Cancel is pressed while it is in flight.
    await page.getByTestId("whatif-size_kw").fill("1000");
    await page.getByTestId("whatif-submit").click();
    await expect(page).toHaveURL(/[?&]run=[0-9a-f-]{36}/);
    const id = /[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!;
    const runs = page.getByTestId("whatif-runs");
    const row = runs.locator(`[data-testid="whatif-run"][data-run="${id}"]`);
    const cancel = runs.locator(`[data-testid="whatif-run-cancel"][data-run="${id}"]`);
    await expect(cancel).toHaveText(rows["What-if, cancel run"]!);
    await cancel.click();

    // Cancelled: the status and the row say so, Cancel is gone, nothing is refused and the run is not offered for comparison.
    const status = page.getByTestId("whatif-status");
    await expect(status).toHaveAttribute("data-status", "cancelled");
    await expect(status).toHaveText(rows["What-if, status, cancelled"]!);
    await expect(row).toHaveAttribute("data-status", "cancelled");
    await expect(cancel).toHaveCount(0);
    await expect(runs.getByTestId("whatif-run-cancel-refused")).toHaveCount(0);
    await expect(runs.locator("li", { has: row }).getByTestId("whatif-run-select")).toHaveCount(0);
    const axe = await new AxeBuilder({ page })
      .include('[data-testid="whatif-runs"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(axe.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);

    // Polling has stopped: past the fixture's polls that would have finished it, it is still cancelled.
    await page.waitForTimeout(7_000);
    await expect(status).toHaveAttribute("data-status", "cancelled");

    // After a reload the list still reads it as cancelled.
    await page.reload();
    await mapArrives(page);
    await openTab(page);
    await expect(row).toHaveAttribute("data-status", "cancelled", { timeout: 30_000 });
    await expect(cancel).toHaveCount(0);
  });
