import type { Locator } from "@playwright/test";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { MW } from "../src/lib/units";
import { open, show, signInWithOrganisation } from "./helpers";

// The What-if tab's charts name their axes' units (#2035, IA rule 3): the sensitivity curves, the tornado and both duration curves draw each value axis's
// unit as text inside the chart's SVG, exactly once, from the served copy, and nothing of it is clipped at the phone's width. English and Japanese, desktop
// and phone. The fixture's figures are synthetic: the test reads the page, never a typed figure.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

type Run = { kind: "add_load" | "add_pv"; connection?: "flexible"; storage?: boolean };

async function run(page: Page, lang: "en" | "ja", r: Run) {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  const part = (i: number) => page.locator(`[data-testid="whatif-part"][data-position="${i}"]`);
  await part(0).getByTestId("whatif-kind").selectOption(r.kind);
  await part(0).getByTestId("whatif-size_kw").fill("5000");
  if (r.connection) await part(0).getByTestId("whatif-connection").selectOption(r.connection);
  if (r.storage) {
    await page.getByTestId("whatif-add-part").click();
    await part(1).getByTestId("whatif-kind").selectOption("add_storage");
    await part(1).getByTestId("whatif-power_kw").fill("1000");
    await part(1).getByTestId("whatif-duration_h").fill("2");
  }
  await page.getByTestId("whatif-submit").click();
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
  await expect(page.getByTestId("whatif-curve")).toBeVisible();
}

/** Inside the chart's SVG, exactly one `text` element reads each name, and its box lies inside the chart's box. */
async function expectNames(chart: Locator, names: string[]) {
  await expect(chart).toHaveAttribute("data-drawn", "true");
  await chart.scrollIntoViewIfNeeded();
  const box = (await chart.boundingBox())!;
  for (const name of names) {
    const texts = chart.locator("svg text").filter({ hasText: name });
    const exact = await texts.evaluateAll(
      (els: Element[], n: string) => els.filter((e) => e.textContent === n).length,
      name,
    );
    expect(exact, `${await chart.getAttribute("data-testid")}: "${name}"`).toBe(1);
    const at = await texts.evaluateAll((els: Element[], n: string) => {
      const r = els.find((e) => e.textContent === n)!.getBoundingClientRect();
      return { x: r.x, y: r.y, width: r.width, height: r.height };
    }, name);
    expect(at.x).toBeGreaterThanOrEqual(box.x - 0.5);
    expect(at.y).toBeGreaterThanOrEqual(box.y - 0.5);
    expect(at.x + at.width).toBeLessThanOrEqual(box.x + box.width + 0.5);
    expect(at.y + at.height).toBeLessThanOrEqual(box.y + box.height + 0.5);
  }
}

for (const lang of ["en", "ja"] as const) {
  test.describe(lang, () => {
    test.beforeEach(() =>
      test.skip(test.info().project.name === "tablet", "the desktop and the phone carry the tab's two layouts"),
    );
    const rows = SERVED_COPY.headroom![lang]!;
    const hoursOfYear = SERVED_COPY["workbench-controls"]![lang]!["Chart axis, hours of the year"]!;
    const hours = rows["What-if, unit, hours"]!;
    const energy = rows["What-if, unit, energy, large"]!;

    test(`the overload curve, the tornado and the hourly duration curve name their axes: ${lang}`, async ({ page }) => {
      await run(page, lang, { kind: "add_load", storage: true });
      await expectNames(page.getByTestId("whatif-curve-overload-chart"), [MW, hours]);
      const caption = await page.getByTestId("whatif-tornado-table").locator("caption").textContent();
      const measure = caption === rows["What-if, tornado, measure, overload"] ? hours : energy;
      await expectNames(page.getByTestId("whatif-tornado-chart"), [measure]);
      await expectNames(page.getByTestId("whatif-hourly-duration-chart"), [hoursOfYear]);
    });

    test(`a flexible load's curve and its curtailment duration curve name their axes: ${lang}`, async ({ page }) => {
      await run(page, lang, { kind: "add_load", connection: "flexible" });
      await expectNames(page.getByTestId("whatif-curve-flexible-chart"), [MW, energy]);
      await expectNames(page.getByTestId("whatif-duration-chart"), [hoursOfYear]);
    });

    test(`an added PV's curtailed curve names its axes where it is drawn: ${lang}`, async ({ page }) => {
      await run(page, lang, { kind: "add_pv" });
      const chart = page.getByTestId("whatif-curve-curtailed-chart");
      test.skip((await chart.count()) === 0, "the fixture's PV run curtails nothing at this station");
      await expectNames(chart, [MW, energy]);
    });
  });
}
