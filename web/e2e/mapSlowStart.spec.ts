import AxeBuilder from "@axe-core/playwright";
// Playwright's own test, not ./base: base's goto waits 10 s for the map region, which a held bundle never draws, while the page's clock runs on.
import { expect, test, type Page } from "@playwright/test";
import { SERVED_COPY } from "../src/data/strings.served";

// A map's first load still unfinished at 20 s shows one line in its place with a Retry that retries that load only (docs/design/spec-shell-control.md section 11.4). The bundle is held or
// failed by the development build's ?bundle= switch, and the page's clock (Playwright's page.clock) is moved past the budget. In the desktop and phone projects, in en and ja.

const row = (lang: "en" | "ja", key: string) => SERVED_COPY["workbench"]![lang]![key]!;
const T0 = new Date("2026-12-01T09:00:00+09:00");

/** Opens a map whose first load does not finish, and pauses the page's clock once its skeleton is drawn: the 20 s budget starts there. */
async function openHeld(page: Page, url: string) {
  await page.clock.install({ time: T0 });
  await page.goto(url);
  await expect(page.getByTestId("map-loading")).toBeVisible({ timeout: 30_000 });
  await page.clock.pauseAt((await page.evaluate(() => Date.now())) + 50);
}

/** Moves the paused clock to just short of the budget (the skeleton was drawn a moment before the pause), then past it. */
async function crossBudget(page: Page) {
  await page.clock.runFor(18_500);
  await expect(page.getByTestId("slow-start")).toHaveCount(0);
  await page.clock.runFor(1_500);
}

const bundleCalls = (page: Page) =>
  page.evaluate(() => (window as unknown as { __bundleCalls?: number }).__bundleCalls ?? 0);

for (const lang of ["en", "ja"] as const)
  test.describe(`a map's first load past its budget offers one line and Retry, ${lang}`, () => {
    // eslint-disable-next-line no-empty-pattern
    test.beforeEach(({}, info) => {
      test.skip(info.project.name === "tablet", "the desktop and phone projects");
    });

    const shows = async (page: Page) => {
      const slow = page.getByTestId("map-loading").getByTestId("slow-start");
      await expect(slow).toBeVisible();
      await expect(slow).toContainText(row(lang, "Slow start, line"));
      await expect(page.getByTestId("slow-start-retry")).toHaveText(row(lang, "Slow start, retry"));
    };

    test("the net-flow map, its bundle held: no line before 20 s, the line and Retry at 20 s, and Retry asks again", async ({
      page,
    }) => {
      await openHeld(page, `/map?lang=${lang}&bundle=stall`);
      await crossBudget(page);
      await shows(page);
      const before = await bundleCalls(page);
      await page.clock.resume();
      await page.getByTestId("slow-start-retry").click();
      await expect.poll(() => bundleCalls(page)).toBeGreaterThan(before);
    });

    test("the net-flow map, its first bundle call held: Retry brings the map up", async ({ page }) => {
      await openHeld(page, `/map?lang=${lang}&bundle=stall-once`);
      await crossBudget(page);
      await shows(page);
      await page.clock.resume();
      await page.getByTestId("slow-start-retry").click();
      await expect(page.getByTestId("map-region")).toBeVisible({ timeout: 30_000 });
      await expect(page.getByTestId("map-loading")).toHaveCount(0);
    });

    test("the net-flow map, its bundle failing: the line shows at 20 s", async ({ page }) => {
      await openHeld(page, `/map?lang=${lang}&bundle=500`);
      await crossBudget(page);
      await shows(page);
    });

    test("the headroom map, its bundle held: the same line, unchanged", async ({ page }) => {
      await openHeld(page, `/map?lang=${lang}&layer=headroom&bundle=stall`);
      await crossBudget(page);
      await shows(page);
    });

    test("axe finds nothing serious with the line shown", async ({ page }) => {
      await openHeld(page, `/map?lang=${lang}&bundle=stall`);
      await crossBudget(page);
      await shows(page);
      const r = await new AxeBuilder({ page }).include('[data-testid="map-loading"]').analyze();
      const serious = r.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
      expect(serious.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
    });
  });
