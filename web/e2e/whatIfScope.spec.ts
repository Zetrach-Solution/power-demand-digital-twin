import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { nf } from "../src/lib/time";
import { open, show, signInWithOrganisation } from "./helpers";

/** The parts the form takes at most (PARTS_MAX in whatIf.ts), as whatIfReport.spec.ts sets it. */
const PARTS_MAX = 3;
/** A4 at the CSS pixel's 96 per inch, as whatIfReport.spec.ts. */
const A4 = { width: 794, height: 1123 };

// The result's scope (#1875) on the fixture's scenario routes: a line directly above a succeeded run's result table and above a comparison's names the
// substation, its area, the weather year and the data date, then what the hour counts are out of, the length of the fixture's own year series at the
// station, never typed here. The printed header carries the same basis and the page stays one A4 page. A run on an earlier build (?scenarioBase=refreshed,
// as whatIfBaseCaseRefreshed.spec.ts) shows no basis. English and Japanese, desktop.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}
/** The sentence of the hour basis: the fixture's year series at the station, counted. */
async function outOf(station: string, lang: "en" | "ja"): Promise<{ sentence: string; value: string }> {
  const hours = nf((await data.getYear(station)).net.length, lang, 0);
  const rows = SERVED_COPY.headroom![lang]!;
  return {
    sentence: rows["What-if, scope, out of"]!.replace("{hours}", hours),
    value: rows["What-if, scope, hours, value"]!.replace("{hours}", hours),
  };
}

async function openTab(page: Page, at: string) {
  await open(page, at);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
}

async function run(page: Page, size: string): Promise<string> {
  await page.getByTestId("whatif-size_kw").fill(size);
  await page.getByTestId("whatif-submit").click();
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
  return /[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!;
}

async function compare(page: Page, ids: string[]) {
  for (const id of ids) {
    await page.locator(`[data-testid="whatif-run-select"][data-run="${id}"]`).focus();
    await page.keyboard.press("Space");
  }
  await expect(page.getByTestId("whatif-runs-kpi").first()).toBeVisible({ timeout: 30_000 });
}

/** The test id of the element directly after the scope line, or of the one it holds: what the line sits above. */
const below = (page: Page) =>
  page.getByTestId("whatif-scope").evaluate((p) => {
    const next = p.nextElementSibling;
    return next?.getAttribute("data-testid") ?? next?.querySelector("[data-testid]")?.getAttribute("data-testid");
  });

for (const lang of ["en", "ja"] as const) {
  test(`the scope and the hour basis sit above a result and a comparison: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "one layout carries the line; desktop");
    const rows = SERVED_COPY.headroom![lang]!;
    const station = await stationWithLoad();
    const unit = (await data.getBundle()).units.find((u) => u.key === station)!;
    const { sentence } = await outOf(station, lang);
    await openTab(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(station)}`);
    const first = await run(page, "2000");
    const scope = page.getByTestId("whatif-scope");
    await expect(scope).toBeVisible();
    expect(await below(page)).toBe("whatif-compare");
    for (const text of [
      rows["What-if, report, substation"]!,
      unit.name,
      station,
      rows["What-if, assumptions, weather year"]!,
    ])
      await expect(scope).toContainText(text);
    await expect(scope).toContainText(sentence);
    await expect(scope).not.toContainText(/rank|best|top \d/i);
    const png = info.outputPath(`scope-${lang}.png`);
    await page.getByTestId("whatif").screenshot({ path: png });
    await info.attach(`scope-${lang}.png`, { path: png, contentType: "image/png" });

    const second = await run(page, "4000");
    await compare(page, [first, second]);
    await expect(page.getByTestId("whatif-scope")).toHaveCount(1);
    expect(await below(page)).toBe("whatif-compare-runs-table");
    await expect(page.getByTestId("whatif-compare-runs").getByTestId("whatif-scope")).toContainText(sentence);
  });

  test(`the printed report of three parts carries the hour basis and fits one A4 page: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "the print is one layout; desktop carries it");
    const rows = SERVED_COPY.headroom![lang]!;
    const station = await stationWithLoad();
    const { value } = await outOf(station, lang);
    await openTab(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(station)}`);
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
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    await expect(page.getByTestId("whatif-report-print")).toBeVisible();

    await page.setViewportSize(A4);
    await page.emulateMedia({ media: "print" });
    const header = page.getByTestId("whatif-report").getByTestId("whatif-report-header");
    await expect(header).toContainText(rows["What-if, scope, hours"]!);
    await expect(header).toContainText(value);
    const pdf = await page.pdf({ format: "A4", preferCSSPageSize: true });
    expect(pdf.toString("latin1").match(/\/Type\s*\/Page(?!s)/g) ?? []).toHaveLength(1);
  });

  test(`a run on an earlier build shows its scope with no hour basis: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "one layout carries the line; desktop");
    const rows = SERVED_COPY.headroom![lang]!;
    const station = await stationWithLoad();
    const { sentence, value } = await outOf(station, lang);
    const at = `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(station)}`;
    await openTab(page, at);
    const first = await run(page, "1000");

    await openTab(page, `${at}&scenarioBase=refreshed`);
    await page.locator(`[data-testid="whatif-run"][data-run="${first}"]`).click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    await expect(page.getByTestId("whatif-base-refreshed")).toBeVisible();
    const scope = page.getByTestId("whatif-scope");
    await expect(scope).toContainText(rows["What-if, report, substation"]!);
    await expect(scope).not.toContainText(sentence);
    await page.emulateMedia({ media: "print" });
    const header = page.getByTestId("whatif-report").getByTestId("whatif-report-header");
    await expect(header).toBeVisible();
    await expect(header).not.toContainText(value);
    await page.emulateMedia({ media: "screen" });

    // Compared with a run on the current build, the pair has no basis either.
    const second = await run(page, "3000");
    await compare(page, [first, second]);
    await expect(page.getByTestId("whatif-scope")).toContainText(rows["What-if, report, substation"]!);
    await expect(page.getByTestId("whatif-scope")).not.toContainText(sentence);
  });
}
