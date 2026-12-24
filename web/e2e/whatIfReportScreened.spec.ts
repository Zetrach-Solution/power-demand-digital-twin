import { readFileSync } from "node:fs";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show, signInWithOrganisation } from "./helpers";

/** The rows the report prints and the screen shows before "Show all": the API's x-screening, as the page reads it. */
const STATIONS_MAX = (
  JSON.parse(readFileSync(new URL("../src/data/scenarioBounds.json", import.meta.url), "utf-8")) as {
    screening: { stations_max: number };
  }
).screening.stations_max;

// The scenario report's "Substations screened" (#2128) on the fixture's scenario routes: a member screens an added load at every counted substation of the
// inspector's area, and the printed page holds the first STATIONS_MAX rows in the order the screen's table opens on, with the area's scope line and the
// caveat. A run at one substation prints no such section. English and Japanese, desktop.

const data = createFixtureData("member");
const SIZE = 2000;

async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units)
    if (u.rankingEligible && (await data.getHeadroom(u.key, "load"))) return u.key;
  throw new Error("the fixture has no counted station with a load headroom value");
}

const keysOf = (page: Page, testid: string) =>
  page.getByTestId(testid).evaluateAll((rows) => rows.map((r) => r.getAttribute("data-key")));

async function openWhatIf(page: Page, lang: "en" | "ja", focus: string) {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(focus)}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
}

async function run(page: Page) {
  await page.getByTestId("whatif-size_kw").fill(String(SIZE));
  await page.getByTestId("whatif-submit").click();
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
  await expect(page.getByTestId("whatif-report-print")).toBeVisible();
}

for (const lang of ["en", "ja"] as const) {
  test(`an area screening prints its first substations screened in the screen's opening order: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "the print is one layout; desktop carries it");
    const rows = SERVED_COPY.headroom![lang]!;
    const focus = await stationWithLoad();
    const bundle = await data.getBundle();
    const name = bundle.areaNames[bundle.units.find((u) => u.key === focus)!.area]![lang]!;
    await openWhatIf(page, lang, focus);
    await page.getByTestId("whatif-where-area").check();
    await run(page);

    await expect(page.getByTestId("whatif-screened-order")).toHaveValue("firm_size_kw");
    await expect(page.getByTestId("whatif-screened-row")).toHaveCount(STATIONS_MAX);
    const shown = await keysOf(page, "whatif-screened-row");

    await page.emulateMedia({ media: "print" });
    const report = page.getByTestId("whatif-report");
    await expect(report).toBeVisible();
    const section = report.getByTestId("whatif-report-screened");
    await expect(section).toBeVisible();
    await expect(section).toContainText(rows["What-if, sites, table"]!);
    await expect(section).toContainText(rows["What-if, sites, order, firm"]!);
    await expect(section.getByTestId("whatif-report-screened-row")).toHaveCount(STATIONS_MAX);
    expect(await keysOf(page, "whatif-report-screened-row")).toEqual(shown);
    await expect(section.getByTestId("whatif-report-screened-scope")).toContainText(
      rows["What-if, sites, scope, area"]!.replace("{area}", name),
    );
    await expect(section.getByTestId("whatif-report-screened-caveat")).toHaveText(rows["What-if, sites, caveat"]!);
    await expect(section).not.toContainText(/\b(fits|suitable|best|recommended|candidate|passes)\b/i);
    const png = info.outputPath(`report-screened-${lang}.png`);
    await page.screenshot({ path: png, fullPage: true });
    await info.attach(`report-screened-${lang}.png`, { path: png, contentType: "image/png" });
  });

  test(`a run at one substation prints no substations screened: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "the print is one layout; desktop carries it");
    await openWhatIf(page, lang, await stationWithLoad());
    await run(page);
    await page.emulateMedia({ media: "print" });
    const report = page.getByTestId("whatif-report");
    await expect(report).toBeVisible();
    await expect(report.getByTestId("whatif-report-kpis")).toBeVisible();
    await expect(report.getByTestId("whatif-report-screened")).toHaveCount(0);
  });
}
