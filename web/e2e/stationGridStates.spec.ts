import AxeBuilder from "@axe-core/playwright";
import type { Locator, Page } from "@playwright/test";
import { expect, test } from "./base";
import { SERVED_COPY } from "../src/data/strings.served";

// The station grid's states that are not a value (#2157): a bundle still loading keeps the Data tabs and shows the panel's shape on a busy view, one that failed says so as an alert;
// a headroom map still loading draws each headroom cell as loading, one that failed is one alert line, and neither is drawn as "no value". The hold and the failure are played by
// ?bundle= and ?headroomMap=. main.tsx retries a failed query once, so an alert is awaited past that retry. stationGrid.spec.ts keeps the loaded grid.

const failed = (lang: "en" | "ja") => SERVED_COPY["shell"]![lang]!["Shell, load failed"]!;
const AFTER_RETRY = { timeout: 15_000 };
const module_ = (page: Page) => page.getByTestId("data-module");
/** The list the project shows: the table at desktop, the cards on a phone. */
const list = (page: Page, phone: boolean): Locator => page.getByTestId(phone ? "grid-cards" : "grid-table");
const drawnRows = (page: Page, phone: boolean) =>
  list(page, phone).locator(
    phone ? '[data-testid^="grid-card-"]:not([data-testid="grid-card-screening"])' : '[data-testid^="grid-row-"]',
  );

for (const lang of ["en", "ja"] as const)
  test.describe(`Station grid load states: ${lang}`, () => {
    // eslint-disable-next-line no-empty-pattern
    test.beforeEach(({}, info) => {
      test.skip(info.project.name === "tablet", "the desktop and phone projects");
    });
    const at = (query: string) => `/data/stations?lang=${lang}${query}`;

    test("(a) a failed bundle is an alert under the Data tabs, never a blank page", async ({ page }) => {
      await page.goto(at("&bundle=500"));
      await expect(module_(page).getByRole("alert")).toHaveText(failed(lang), AFTER_RETRY);
      await expect(page.getByTestId("data-tabs")).toBeVisible();
      await expect(page.getByTestId("station-grid")).toHaveCount(0);
    });

    test("(b) a held bundle is a busy panel under the Data tabs, and no alert", async ({ page }) => {
      await page.goto(at("&bundle=stall"));
      const panel = module_(page).getByRole("tabpanel");
      await expect(panel).toHaveAttribute("aria-busy", "true");
      await expect(panel.getByTestId("panel-loading")).toBeVisible();
      await expect(page.getByTestId("data-tabs")).toBeVisible();
      await expect(page.getByRole("alert")).toHaveCount(0);
    });

    test("(c) a held headroom map draws its cells as loading, then the values", async ({ page }, info) => {
      const phone = info.project.name === "phone";
      await page.goto(at(""));
      await expect(drawnRows(page, phone).first()).toBeVisible();
      await expect(list(page, phone).getByTestId("grid-value-loading")).toHaveCount(0);
      const loaded = await drawnRows(page, phone).allInnerTexts();
      const count = await page.getByTestId("grid-count").innerText();

      await page.goto(at("&headroomMap=slow"));
      await expect(drawnRows(page, phone).first()).toBeVisible();
      await expect(page.getByTestId("grid-count")).toHaveText(count);
      await expect(page.getByTestId("grid-no-value")).toHaveCount(0);
      const drawn = await drawnRows(page, phone).count();
      await expect(list(page, phone).getByTestId("grid-value-loading")).toHaveCount(2 * drawn);
      await page.evaluate(() => (window as unknown as { __releaseHeadroomMap: () => void }).__releaseHeadroomMap());
      await expect(list(page, phone).getByTestId("grid-value-loading")).toHaveCount(0);
      await expect(drawnRows(page, phone)).toHaveText(loaded);
    });

    test("(d) a failed headroom map is one alert line, never rows of no value", async ({ page }, info) => {
      const phone = info.project.name === "phone";
      await page.goto(at("&headroomMap=500"));
      const alert = page.getByTestId("grid-headroom-could-not-load");
      await expect(alert).toHaveText(failed(lang), AFTER_RETRY);
      await expect(alert).toHaveAttribute("role", "alert");
      await expect(module_(page).getByRole("alert")).toHaveCount(1);
      await expect(drawnRows(page, phone).first()).toBeVisible();
      await expect(page.getByTestId("grid-no-value")).toHaveCount(0);

      await page.goto(at("&headroomMap=500&g.status=none"));
      await expect(alert).toHaveText(failed(lang), AFTER_RETRY);
      await expect(page.getByTestId("grid-no-value")).toHaveCount(0);
      await expect(page.getByTestId("grid-empty")).toHaveCount(0);
      await expect(drawnRows(page, phone)).toHaveCount(0);
    });

    for (const theme of ["light", "dark"] as const)
      for (const played of ["bundle=500", "headroomMap=500"] as const)
        test(`(e) axe finds nothing serious with ${played}: ${theme}`, async ({ page }) => {
          await page.addInitScript((t) => localStorage.setItem("pgdt.theme", t), theme);
          await page.goto(at(`&${played}`));
          await expect(module_(page).getByRole("alert")).toBeVisible(AFTER_RETRY);
          const r = await new AxeBuilder({ page })
            .include('[data-testid="data-module"]')
            .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
            .analyze();
          const serious = r.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
          expect(serious.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
        });
  });
