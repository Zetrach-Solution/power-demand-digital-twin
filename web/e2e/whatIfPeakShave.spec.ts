import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// Peak-shaving dispatch for added storage (#1596) on the fixture's scenario routes: a member picks it on a storage part, the spec the tab submits carries
// dispatch "peak_shave", the run succeeds, and the dispatch select and the storage sizing hint's caveat read in the copy's words. English and Japanese; axe
// finds nothing serious. The fixture computes no dispatch: it only keeps the spec it was given.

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

/** The modifications of the member's newest run, as the page's own data source holds the spec it submitted. */
async function newestModifications(page: Page): Promise<Record<string, unknown>[]> {
  return page.evaluate(async () => {
    const path = "/src/data/index.ts";
    const m = await import(/* @vite-ignore */ path);
    const runs = (await m.gridData.listScenarioRuns()).runs;
    return runs[0]?.modifications ?? [];
  });
}

for (const lang of ["en", "ja"] as const)
  test(`a member runs storage in peak-shaving dispatch: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name !== "desktop", "one layout carries the view");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-kind").selectOption("add_storage");
    await page.getByTestId("whatif-power_kw").fill("2000");
    await page.getByTestId("whatif-duration_h").fill("4");

    const select = page.getByTestId("whatif-dispatch");
    await expect(page.locator('label[for$="-dispatch"]')).toHaveText(rows["What-if, dispatch"]!);
    await expect(select.locator("option")).toHaveText([
      rows["What-if, dispatch, reverse flow"]!,
      rows["What-if, dispatch, peak shave"]!,
    ]);
    await expect(select).toHaveValue("reverse_flow");
    await select.selectOption("peak_shave");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const [storage] = await newestModifications(page);
    expect(storage).toMatchObject({ type: "add_storage", power_kw: 2000, duration_h: 4, dispatch: "peak_shave" });
    await expect(page.getByTestId("whatif-storage-hint-caveat")).toHaveText(rows["What-if, storage hint, caveat"]!);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
