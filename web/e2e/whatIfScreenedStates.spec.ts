import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import type { ScenarioScreenOrder } from "../src/data/types";
import { open, show, signInWithOrganisation } from "./helpers";

// "Substations screened" while the stations route is read (#2053): a first load is a busy region with the loading words for a screen reader, never an empty
// section; a new order keeps the rows served, the scope line, the downloads, "Show on map" and the firm-size layer's toggle on screen, the table busy and
// drawn in the order served, until the new order arrives; a failure is the alert and no loading block. The wait is played by ?scenarioStations=slow, the
// failure by ?scenarioStations=500. The project is whatIfSites.spec's: one 2,000 kW flat firm load at three substations, and at every counted one of an area.

const data = createFixtureData("member");
const SIZE = 2000;

/** The inspector's station (one with a load headroom value), a second counted one, and one not counted (whatIfSites.spec). */
async function stations(): Promise<[string, string, string]> {
  const units = (await data.getBundle()).units;
  let first: string | undefined;
  for (const u of units) if (u.rankingEligible && (await data.getHeadroom(u.key, "load"))) first ??= u.key;
  const second = units.find((u) => u.rankingEligible && u.key !== first)!.key;
  const third = units.find((u) => !u.rankingEligible)!.key;
  return [first!, second, third];
}

/** The stations of the same project's run, in the fixture route's order by `order` (whatIfSites.spec). */
async function served(keys: string[], order: ScenarioScreenOrder): Promise<string[]> {
  const base_case = await data.getScenarioBaseCase();
  const modifications = keys.map((station_id) => ({
    type: "add_load" as const,
    station_id,
    size_kw: SIZE,
    profile: "flat" as const,
    connection: "firm" as const,
  }));
  const { run_id } = await data.submitScenario({ base_case, modifications });
  for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
  return (await data.getScenarioStations(run_id, order)).stations.map((s) => s.station_id);
}

const rowKeys = (page: Page) =>
  page.getByTestId("whatif-screened-row").evaluateAll((rows) => rows.map((r) => r.getAttribute("data-key")));

/** Releases the stations calls held at this moment, once at least one is. */
const release = (page: Page) =>
  expect
    .poll(() =>
      page.evaluate(() =>
        (window as unknown as { __releaseScenarioStations: () => number }).__releaseScenarioStations(),
      ),
    )
    .toBeGreaterThan(0);

/** Opens the What-if tab at the first station, adds the other two under "Also screen at" and runs the project, to succeeded. */
async function runThree(page: Page, lang: string, played: string): Promise<string[]> {
  const keys = await stations();
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(keys[0])}&scenarioStations=${played}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  for (const key of keys.slice(1)) {
    await page.getByTestId("whatif-sites-search").fill(key);
    await page.locator(`[data-testid="whatif-sites-hit"][data-key="${key}"]`).click();
  }
  await expect(page.getByTestId("whatif-site")).toHaveCount(2);
  await page.getByTestId("whatif-size_kw").fill(String(SIZE));
  await page.getByTestId("whatif-submit").click();
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
  return keys;
}

const shot = async (page: Page, info: ReturnType<typeof test.info>, name: string) => {
  await page.getByTestId("whatif-screened").scrollIntoViewIfNeeded();
  const png = info.outputPath(`${name}.png`);
  await page.getByTestId("whatif-screened").screenshot({ path: png });
  await info.attach(`${name}.png`, { path: png, contentType: "image/png" });
};

for (const lang of ["en", "ja"] as const)
  test.describe(`What-if screened states: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    });
    const loading = SERVED_COPY.shell![lang]!["Shell, loading"]!;
    const kept = [
      "whatif-screened-scope",
      "whatif-screened-download",
      "whatif-screened-geojson",
      "whatif-screened-show",
    ] as const;

    /** State (a): the first load held, the section busy. */
    async function firstLoad(page: Page) {
      const keys = await runThree(page, lang, "slow");
      const block = page.getByTestId("whatif-screened").getByTestId("whatif-screened-loading");
      await expect(block).toBeVisible();
      await expect(block).toHaveAttribute("role", "status");
      await expect(block).toHaveAttribute("aria-busy", "true");
      await expect(block).toHaveText(loading);
      return keys;
    }

    /** State (b): the first load released, then a new order held; the rows served stay, in the order served. */
    async function reordered(page: Page, atFirst?: () => Promise<void>) {
      const keys = await firstLoad(page);
      await atFirst?.();
      await release(page);
      const firm = await served(keys, "firm_size_kw");
      await expect.poll(() => rowKeys(page)).toEqual(firm);
      await expect(page.getByTestId("whatif-screened-loading")).toHaveCount(0);
      await page.getByTestId("whatif-screened-order").selectOption("reverse_flow_hours");
      const table = page.getByTestId("whatif-screened-table");
      await expect(table).toHaveAttribute("aria-busy", "true");
      expect(await rowKeys(page)).toEqual(firm);
      for (const id of kept) await expect(page.getByTestId(id)).toBeVisible();
      // the header and the cells of the order served, firm size, not the control's
      await expect(table.locator("thead th")).toHaveCount(2);
      await expect(page.getByTestId("whatif-screened-firm")).toHaveCount(firm.length);
      await expect(page.getByTestId("whatif-screened-loading")).toHaveCount(0);
      return keys;
    }

    test("(a) a first load is a busy region, then the rows served", async ({ page }, info) => {
      const keys = await firstLoad(page);
      await shot(page, info, `screened-loading-${lang}-${info.project.name}`);
      await release(page);
      await expect.poll(() => rowKeys(page)).toEqual(await served(keys, "firm_size_kw"));
      await expect(page.getByTestId("whatif-screened-loading")).toHaveCount(0);
    });

    test("(b) a new order keeps the rows served on screen, busy, until it arrives", async ({ page }, info) => {
      const keys = await reordered(page);
      await shot(page, info, `screened-reordering-${lang}-${info.project.name}`);
      await release(page);
      await expect.poll(() => rowKeys(page)).toEqual(await served(keys, "reverse_flow_hours"));
      const table = page.getByTestId("whatif-screened-table");
      await expect(table.locator("thead th")).toHaveCount(4);
      await expect(table).not.toHaveAttribute("aria-busy", "true");
      await expect(page.getByTestId("whatif-screened-firm")).toHaveCount(0);
    });

    test("(c) a new order keeps the firm-size layer's toggle, pressed", async ({ page }) => {
      const [focus] = await stations();
      await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(focus)}&scenarioStations=slow`);
      await show(page, "display");
      await signInWithOrganisation(page);
      await page.getByTestId("inspector-tab-whatif").click();
      await page.getByTestId("whatif-where-area").check();
      await page.getByTestId("whatif-size_kw").fill(String(SIZE));
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", {
        timeout: 30_000,
      });
      await release(page);
      const toggle = page.getByTestId("whatif-screened-firm-layer");
      await toggle.click();
      await expect(toggle).toHaveAttribute("aria-pressed", "true");
      await page.getByTestId("whatif-screened-order").selectOption("reverse_flow_hours");
      await expect(page.getByTestId("whatif-screened-table")).toHaveAttribute("aria-busy", "true");
      await expect(toggle).toBeVisible();
      await expect(toggle).toHaveAttribute("aria-pressed", "true");
      await release(page);
      await expect(page.getByTestId("whatif-screened-table")).not.toHaveAttribute("aria-busy", "true");
      await expect(toggle).toHaveAttribute("aria-pressed", "true");
    });

    test("(d) a failed call is the alert, with no loading block", async ({ page }) => {
      await runThree(page, lang, "500");
      const section = page.getByTestId("whatif-screened");
      await expect(section.getByRole("alert")).toBeVisible({ timeout: 30_000 });
      await expect(page.getByTestId("whatif-screened-loading")).toHaveCount(0);
      await expect(page.getByTestId("whatif-screened-row")).toHaveCount(0);
    });

    for (const theme of ["light", "dark"] as const)
      test(`(e) axe finds nothing serious in the first load or a new order: ${theme}`, async ({ page }) => {
        await page.emulateMedia({ colorScheme: theme });
        const scan = async () =>
          (
            await new AxeBuilder({ page })
              .include('[data-testid="whatif-screened"]')
              .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
              .analyze()
          ).violations.filter((v) => v.impact === "serious" || v.impact === "critical");
        await reordered(page, async () => expect(await scan()).toEqual([]));
        expect(await scan()).toEqual([]);
      });
  });
