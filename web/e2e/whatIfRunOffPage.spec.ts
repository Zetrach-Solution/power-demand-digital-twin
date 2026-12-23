import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { mapArrives, open, show, signInWithOrganisation } from "./helpers";

// A What-if run opened from its address shows its report, its assumptions and its hourly year even when "My scenarios" has not loaded it (#1726): the
// tab reads the run from the run's own status route, never from the list's loaded pages. The fixture's list holds two runs a page, so the first of three
// runs is on the second page, and after a reload the list loads only the first. English and Japanese, at desktop width and at 360 px.

const data = createFixtureData("member");
/** A station the fixture gives a load headroom value, as whatIf.spec.ts picks it. */
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

/** The run's report, assumptions and hourly year are all on the page. */
async function runShown(page: Page) {
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
  for (const id of ["whatif-report-print", "whatif-assumptions", "whatif-hourly"])
    await expect(page.getByTestId(id)).toBeVisible();
}

const WIDTHS = [
  { name: "desktop", project: "desktop", viewport: null },
  { name: "360 px", project: "phone", viewport: { width: 360, height: 800 } },
] as const;

for (const lang of ["en", "ja"] as const)
  for (const width of WIDTHS)
    test(`a run past the list's first page shows its report, assumptions and hourly year after a reload: ${lang}, ${width.name}`, async ({
      page,
    }) => {
      test.skip(
        test.info().project.name !== width.project,
        `the ${width.name} layout runs in the ${width.project} project`,
      );
      if (width.viewport) await page.setViewportSize(width.viewport);
      await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
      await show(page, "display");
      await signInWithOrganisation(page);
      await page.getByTestId("inspector-tab-whatif").click();

      // Three projects of different sizes at one station: the first is the oldest run, on the list's second page.
      const ids: string[] = [];
      for (const size of ["1000", "2000", "3000"]) {
        await page.getByTestId("whatif-size_kw").fill(size);
        await page.getByTestId("whatif-submit").click();
        await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", {
          timeout: 30_000,
        });
        ids.push(/[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!);
      }
      const first = ids[0]!;
      const named = new RegExp(`[?&]run=${first}(&|$)`);

      await page.getByTestId("whatif-runs-more").click();
      await page.locator(`[data-testid="whatif-run"][data-run="${first}"]`).click();
      await expect(page).toHaveURL(named);
      await runShown(page);

      // A reload resumes the run from the address; the list loads its first page alone, which does not hold the run.
      await page.reload();
      await mapArrives(page);
      await show(page, "display");
      await signInWithOrganisation(page);
      await page.getByTestId("inspector-tab-whatif").click();
      await expect(page).toHaveURL(named);
      await runShown(page);
    });
