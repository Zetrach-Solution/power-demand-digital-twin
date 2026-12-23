import { readFileSync } from "node:fs";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The scenario comparison as a file and a page (#1767), on the fixture's scenario routes: a member ticks two runs at one station, downloads the comparison
// as one CSV under the name the route gives it, whose KPI rows at the station are the table on screen, and prints it as one A4 page. English and Japanese,
// desktop and phone; axe finds nothing serious.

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

/** One CSV line's cells (RFC 4180: a quoted cell may hold a comma, and a doubled quote is one). */
const cells = (line: string): string[] =>
  [...line.matchAll(/(?:^|,)("(?:[^"]|"")*"|[^,]*)/g)].map(([, c]) =>
    c!.startsWith('"') ? c!.slice(1, -1).replace(/""/g, '"') : c!,
  );

/** A4 at the CSS pixel's 96 per inch, as whatIfReport.spec.ts. */
const A4 = { width: 794, height: 1123 };

for (const lang of ["en", "ja"] as const)
  test(`a member downloads and prints the comparison of two runs at one station: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    const station = await stationWithLoad();
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(station)}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    const ids: string[] = [];
    for (const size of ["2000", "4000"]) {
      await page.getByTestId("whatif-size_kw").fill(size);
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
      ids.push(/[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!);
    }
    for (const id of ids) {
      await page.locator(`[data-testid="whatif-run-select"][data-run="${id}"]`).focus();
      await page.keyboard.press("Space");
    }
    const view = page.getByTestId("whatif-compare-runs");
    await expect(view.getByTestId("whatif-runs-kpi").first()).toBeVisible({ timeout: 30_000 });

    // The file: the route's name, and at the station the table's KPIs in its order with its labels.
    const csvButton = view.getByTestId("whatif-compare-csv");
    await expect(csvButton).toHaveText(rows["What-if, compare, download"]!);
    const [download] = await Promise.all([page.waitForEvent("download"), csvButton.click()]);
    expect(download.suggestedFilename()).toMatch(
      /^pddt_whatif_compare_[A-Za-z0-9_-]+_\d{4}-\d{2}-\d{2}_[0-9a-f]{8}_[0-9a-f]{8}\.csv$/,
    );
    const lines = readFileSync((await download.path())!, "utf-8")
      .replace(String.fromCharCode(0xfeff), "")
      .split("\r\n")
      .filter((l) => l && !l.startsWith("# "));
    expect(lines[0]).toBe(
      "station_key,station_name,area,kpi,kpi_label,without_project,first_run,second_run,difference",
    );
    const filed = lines
      .slice(1)
      .map(cells)
      .filter((c) => c[0] === station && !c[3]!.startsWith("part"));
    const shown = view.getByTestId("whatif-runs-kpi");
    expect(filed.map((c) => c[3])).toEqual(
      await shown.evaluateAll((trs) => trs.map((tr) => tr.getAttribute("data-kpi"))),
    );
    expect(filed.map((c) => c[4])).toEqual(await shown.locator("th").allTextContents());

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif-compare-runs"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);

    // The page: hidden on screen, alone in print, and one A4 page; no mark picks a value.
    const print = view.getByTestId("whatif-compare-print");
    await expect(print).toHaveText(rows["What-if, compare, print"]!);
    const report = page.getByTestId("whatif-compare-report");
    await expect(report).toBeHidden();
    if (info.project.name !== "desktop") return; // the print is one layout; desktop carries it
    await page.setViewportSize(A4);
    await page.emulateMedia({ media: "print" });
    await expect(report).toBeVisible();
    await expect(page.getByTestId("whatif")).toBeHidden();
    await expect(report).toContainText(rows["What-if, compare, report"]!);
    for (const id of ["header", "runs", "kpis", "headroom", "caveat"])
      await expect(report.getByTestId(`whatif-compare-report-${id}`).first()).toBeVisible();
    await expect(report.getByTestId("whatif-compare-report-headroom")).toHaveCount(1); // added load reads the load side only, once
    await expect(report).not.toContainText(/rank|best|recommend|top \d/i);
    const png = info.outputPath(`compare-report-${lang}.png`);
    await page.screenshot({ path: png, fullPage: true });
    await info.attach(`compare-report-${lang}.png`, { path: png, contentType: "image/png" });
    const pdf = await page.pdf({
      path: info.outputPath(`compare-report-${lang}.pdf`),
      format: "A4",
      preferCSSPageSize: true,
    });
    expect(pdf.toString("latin1").match(/\/Type\s*\/Page(?!s)/g) ?? []).toHaveLength(1);
  });
