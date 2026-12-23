import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// A flexible connection for added load (#1681) on the fixture's scenario routes: a member picks it on a load part, the spec the tab submits carries
// connection "flexible", the run succeeds, and the part's firm size and curtailment, the curtailment curve and the assumptions read in the copy's words.
// English and Japanese; axe finds nothing serious. The fixture's figures are synthetic: the test reads the rows, never a typed figure.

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
  test(`a member runs an added load on a flexible connection: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name !== "desktop", "one layout carries the view");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill("5000");

    const select = page.getByTestId("whatif-connection");
    await expect(page.locator('label[for$="-connection"]')).toHaveText(rows["What-if, connection"]!);
    await expect(select.locator("option")).toHaveText([
      rows["What-if, connection, firm"]!,
      rows["What-if, connection, flexible"]!,
    ]);
    await expect(select).toHaveValue("firm");
    await select.selectOption("flexible");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const [load] = await newestModifications(page);
    expect(load).toMatchObject({ type: "add_load", size_kw: 5000, profile: "flat", connection: "flexible" });

    const flexible = page.getByTestId("whatif-flexible");
    await expect(flexible.getByRole("heading")).toHaveText(rows["What-if, flexible"]!);
    const part = flexible.getByTestId("whatif-flexible-part");
    await expect(part).toHaveAttribute("data-connection", "flexible");
    await expect(part.locator("th")).toHaveText([
      rows["What-if, flexible, firm size"]!,
      rows["What-if, flexible, hours"]!,
      rows["What-if, flexible, energy"]!,
      rows["What-if, flexible, share"]!,
      rows["What-if, flexible, share needed"]!,
    ]);
    await expect(flexible).toContainText(rows["What-if, flexible, caveat"]!);
    await expect(page.getByTestId("whatif-curve-flexible-table").locator("caption")).toHaveText(
      rows["What-if, curve, flexible"]!,
    );
    await expect(page.getByTestId("whatif-assumptions")).toContainText(rows["What-if, connection, flexible"]!);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
