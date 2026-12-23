import { expect, test, type Page } from "./base";
import { mapArrives, show } from "./helpers";

// The fiscal-year selector (#1946): the shell lists the published years, opens on the latest, keeps the choice in the address as `fy`, and every row that states the
// served year names the selected one. The default fixture serves one year; `?fiscalYears=two` (src/data/index.ts) also serves an FY2022 build.

const LANGS = [
  { lang: "en", named: (fy: number) => `FY${fy}` },
  { lang: "ja", named: (fy: number) => `${fy}年度` }, // cjk-ok: ja-ui
] as const;

const fyOf = (page: Page) => new URL(page.url()).searchParams.get("fy");
// The time the map shows: the time bar's label, or on a phone the sheet's time row.
const timeText = async (page: Page) => {
  await show(page, "time");
  return page.getByTestId("cursor-text").or(page.getByTestId("phone-hour")).first();
};
// The Method page's line on the values' year and build, a row that states the served year.
const methodYear = (page: Page) => page.getByText(/The values are for FY\d{4}|値は\d{4}年度のもの/); // cjk-ok: ja-ui

for (const { lang, named } of LANGS) {
  test.describe(`the fiscal-year selector, ${lang}`, () => {
    test("one published year is text, with no control and no fy in the address", async ({ page }) => {
      await page.goto(`/map?lang=${lang}`);
      await mapArrives(page);
      const year = page.getByTestId("fiscal-year");
      await expect(year).toHaveText(named(2024));
      await expect(page.locator('select[data-testid="fiscal-year"]')).toHaveCount(0);
      expect(fyOf(page)).toBeNull();
    });

    test("two published years: the latest is selected, and the time bar is in it", async ({ page }) => {
      await page.goto(`/map?lang=${lang}&fiscalYears=two&t=0`);
      await mapArrives(page);
      const select = page.locator('select[data-testid="fiscal-year"]');
      await expect(select).toHaveValue("2024");
      await expect(select.locator("option")).toHaveText([named(2024), named(2022)]);
      expect(fyOf(page)).toBeNull();
      await expect(await timeText(page)).toContainText("2024");
    });

    test("choosing FY2022 writes fy=2022, and the copy and the time bar follow it", async ({ page }) => {
      await page.goto(`/map?lang=${lang}&fiscalYears=two&t=0`);
      await mapArrives(page);
      await page.locator('select[data-testid="fiscal-year"]').selectOption("2022");
      await expect.poll(() => fyOf(page)).toBe("2022");
      // Every other key is kept.
      expect(new URL(page.url()).searchParams.get("lang")).toBe(lang);
      await expect(await timeText(page)).toContainText("2022");
      // Another page on that year names it in its rows.
      await page.goto(`/docs/method?lang=${lang}&fiscalYears=two&fy=2022`);
      await expect(methodYear(page)).toContainText(named(2022));
    });

    test("the address restores FY2022 in a new page, and a year with no build falls back to the latest and is dropped", async ({
      page,
      context,
    }) => {
      const shared = await context.newPage();
      await shared.goto(`/map?lang=${lang}&fiscalYears=two&fy=2022&t=0`);
      await mapArrives(shared);
      await expect(shared.locator('select[data-testid="fiscal-year"]')).toHaveValue("2022");
      await expect(await timeText(shared)).toContainText("2022");
      await page.goto(`/docs/method?lang=${lang}&fiscalYears=two&fy=2031`);
      await expect(methodYear(page)).toContainText(named(2024));
      await expect.poll(() => fyOf(page)).toBeNull();
      await expect(page.locator('select[data-testid="fiscal-year"]')).toHaveValue("2024");
    });
  });
}
