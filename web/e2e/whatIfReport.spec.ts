import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

/** The parts the form takes at most (PARTS_MAX in whatIf.ts, which Node cannot import for its JSON): the form drops its add button there. */
const PARTS_MAX = 3;

// The What-if tab's scenario report (#1667) on the fixture's scenario routes: a member runs a project of PARTS_MAX parts, added PV, storage and added load,
// and prints it. Printing shows the report alone, names the document for the page and the run's date and puts the title back, and Chromium renders it as one
// A4 page. English and Japanese; axe finds nothing serious about the button.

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

/** A4 at the CSS pixel's 96 per inch: the page's own width and height. */
const A4 = { width: 794, height: 1123 };

for (const lang of ["en", "ja"] as const)
  test(`a member prints a project of three parts as one A4 scenario report: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "the print is one layout; desktop carries it");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();

    const part = (i: number) => page.locator(`[data-testid="whatif-part"][data-position="${i}"]`);
    await part(0).getByTestId("whatif-kind").selectOption("add_pv");
    await part(0).getByTestId("whatif-size_kw").fill("3000");
    await page.getByTestId("whatif-add-part").click();
    await part(1).getByTestId("whatif-kind").selectOption("add_storage");
    await part(1).getByTestId("whatif-power_kw").fill("1000");
    await part(1).getByTestId("whatif-duration_h").fill("2");
    await page.getByTestId("whatif-add-part").click();
    await part(2).getByTestId("whatif-size_kw").fill("2000");
    await expect(page.getByTestId("whatif-part")).toHaveCount(PARTS_MAX);
    await expect(page.getByTestId("whatif-add-part")).toHaveCount(0);
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const button = page.getByTestId("whatif-report-print");
    await expect(button).toHaveText(rows["What-if, report, print"]!);
    const report = page.getByTestId("whatif-report");
    await expect(report).toBeHidden();
    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif-download"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);

    // Printing names the document for the page and the run's date, never a run id, then puts the title back.
    const title = await page.title();
    await page.evaluate(() => window.dispatchEvent(new Event("beforeprint")));
    expect(await page.title()).toMatch(/^scenario_\d{4}-\d{2}-\d{2}$/);
    await page.evaluate(() => window.dispatchEvent(new Event("afterprint")));
    expect(await page.title()).toBe(title);

    // In print the report stands alone: the app is hidden.
    await page.setViewportSize(A4);
    await page.emulateMedia({ media: "print" });
    await expect(report).toBeVisible();
    for (const id of ["frame-rail", "map-region", "whatif"]) await expect(page.getByTestId(id)).toBeHidden();
    await expect(report).toContainText(rows["What-if, report"]!);
    for (const id of ["parts", "kpis", "limiting", "monthhour", "sources", "caveat"])
      await expect(report.getByTestId(`whatif-report-${id}`)).toBeVisible();
    await expect(report.getByTestId("whatif-report-kpis").locator("th[scope=rowgroup]")).toHaveCount(PARTS_MAX);
    await expect(report).not.toContainText(/rank|best|top \d/i);
    // The printed page as a picture and as the file, kept with the run for review.
    const png = info.outputPath(`scenario-report-${lang}.png`);
    await page.screenshot({ path: png, fullPage: true });
    await info.attach(`scenario-report-${lang}.png`, { path: png, contentType: "image/png" });

    // Chromium renders it as a PDF of exactly one A4 page.
    const pdf = await page.pdf({
      path: info.outputPath(`scenario-report-${lang}.pdf`),
      format: "A4",
      preferCSSPageSize: true,
    });
    expect(pdf.subarray(0, 5).toString()).toBe("%PDF-");
    expect(pdf.toString("latin1").match(/\/Type\s*\/Page(?!s)/g) ?? []).toHaveLength(1);
  });
