import { expect, test } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { mapArrives, open, show, signInWithOrganisation } from "./helpers";

// A What-if run's address (`?run=`) survives a switch of inspector tab and of headroom side, so coming back to the tab and reloading the page both show the run
// again (#1719): the router is the address's one writer. Desktop and phone, English and Japanese, on the fixture's scenario routes.

const data = createFixtureData("member");
/** A station the fixture gives a load headroom value, as whatIf.spec.ts picks it. */
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

for (const lang of ["en", "ja"] as const)
  test(`a run's address survives a tab switch, a side switch and a reload: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill("3000");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    await expect(page).toHaveURL(/[?&]run=[0-9a-f-]{36}/);
    const runId = /[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!;
    const named = new RegExp(`[?&]run=${runId}(&|$)`);

    // (a) Away to the Headroom tab and back: the address still names the run, and the tab shows it again.
    await page.getByTestId("inspector-tab-headroom").click();
    await expect(page.getByTestId("inspector-body")).toHaveAttribute("data-tab", "headroom");
    await expect(page).toHaveURL(named);
    await page.getByTestId("inspector-tab-whatif").click();
    await expect(page).toHaveURL(named);
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    // (b) The side not in view: a store write that adds a history entry keeps the run too.
    await page.getByTestId("strip-cell-load").click();
    await expect(page).toHaveURL(/[?&]dir=load/);
    await expect(page).toHaveURL(named);

    // (c) A reload resumes the run from the address.
    await page.reload();
    await mapArrives(page);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await expect(page).toHaveURL(named);
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
  });
