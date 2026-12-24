import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// Three of a member's runs at one station side by side (#2062), on the fixture's scenario routes: each against the first ticked, two difference columns,
// no CSV (the file names one other run) and its note instead, the print with the same columns on one A4 page, and a reload that restores the three in the
// order ticked, though the list's first page holds two of them. English and Japanese, desktop and phone; axe finds nothing serious.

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

/** A4 at the CSS pixel's 96 per inch, as whatIfReport.spec.ts. */
const A4 = { width: 794, height: 1123 };

for (const lang of ["en", "ja"] as const)
  test(`a member compares three runs at one station, each against the first, on screen and printed: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    const station = await stationWithLoad();
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(station)}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    const ids: string[] = [];
    for (const size of ["2000", "4000", "6000"]) {
      await page.getByTestId("whatif-size_kw").fill(size);
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
      ids.push(/[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!);
    }
    // The fixture's list holds two runs a page: the oldest run is on the second.
    await page.getByTestId("whatif-runs-more").click();
    for (const id of ids) {
      await page.locator(`[data-testid="whatif-run-select"][data-run="${id}"]`).focus();
      await page.keyboard.press("Space");
    }
    await expect(page).toHaveURL(new RegExp(`[?&]compare=${ids[1]}&compare=${ids[2]}`));

    const view = page.getByTestId("whatif-compare-runs");
    const check = async () => {
      await expect(view.getByTestId("whatif-runs-kpi").first()).toBeVisible({ timeout: 30_000 });
      await expect(view).toContainText(rows["What-if, compare"]!);
      await expect(view.getByTestId("whatif-share")).toHaveCount(3);
      await expect(view).toContainText(rows["What-if, compare, difference"]!);
      await expect(view).toContainText(rows["What-if, compare, difference, third"]!);
      // The headroom shows once; each run's column and both difference columns carry the KPI's unit.
      const overload = view.locator('[data-testid="whatif-runs-kpi"][data-kpi="overload_hours"]');
      for (const cell of ["whatif-base", "whatif-first", "whatif-second", "whatif-third"])
        await expect(overload.getByTestId(cell)).toContainText(rows["What-if, unit, hours"]!);
      for (const cell of ["whatif-difference", "whatif-difference-third"])
        await expect(overload.getByTestId(cell)).toContainText(rows["What-if, unit, hours"]!);
      // The file names one other run: no CSV, and the note says so.
      await expect(view.getByTestId("whatif-compare-csv")).toHaveCount(0);
      await expect(view.getByTestId("whatif-compare-csv-two")).toHaveText(
        rows["What-if, compare, download, two runs"]!,
      );
      await expect(view.getByTestId("whatif-compare-print")).toHaveText(rows["What-if, compare, print"]!);
    };
    await check();

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif-compare-runs"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);

    // A reload restores the three in the order ticked, the oldest from the list's second page.
    await page.reload();
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await check();
    expect(new URL(page.url()).searchParams.getAll("compare")).toEqual(ids.slice(1));
    expect(new URL(page.url()).searchParams.get("run")).toBe(ids[0]);
    for (const id of ids)
      await expect(page.locator(`[data-testid="whatif-run-select"][data-run="${id}"]`)).toBeChecked();

    // The page: the same columns, the three runs' heads, one A4 page.
    const report = page.getByTestId("whatif-compare-report");
    await expect(report).toBeHidden();
    if (info.project.name !== "desktop") return; // the print is one layout; desktop carries it
    await page.setViewportSize(A4);
    await page.emulateMedia({ media: "print" });
    await expect(report).toBeVisible();
    await expect(report).toContainText(rows["What-if, compare, report"]!);
    const runs = report.getByTestId("whatif-compare-report-runs");
    for (const row of ["What-if, file, first run", "What-if, file, second run", "What-if, file, third run"])
      await expect(runs).toContainText(rows[row]!.split("{hash}")[0]!);
    const table = report.getByTestId("whatif-compare-report-kpis");
    await expect(table.locator("thead th")).toHaveCount(1 + 3 + 2);
    await expect(table).toContainText(rows["What-if, compare, difference, third"]!);
    await expect(report).not.toContainText(/rank|best|recommend|top \d/i);
    const png = info.outputPath(`compare-three-report-${lang}.png`);
    await page.screenshot({ path: png, fullPage: true });
    await info.attach(`compare-three-report-${lang}.png`, { path: png, contentType: "image/png" });
    const pdf = await page.pdf({
      path: info.outputPath(`compare-three-report-${lang}.pdf`),
      format: "A4",
      preferCSSPageSize: true,
    });
    expect(pdf.toString("latin1").match(/\/Type\s*\/Page(?!s)/g) ?? []).toHaveLength(1);
  });
