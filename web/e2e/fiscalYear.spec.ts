import { expect, test, type Page } from "./base";
import { mapArrives, show } from "./helpers";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { trustFigures } from "../src/lib/trustFigures";

// The fiscal-year selector (#1946): the shell lists the published years, opens on the latest, keeps the choice in the address as `fy`, and every row that states the
// served year names the selected one. The default fixture serves one year; `?fiscalYears=two` (src/data/index.ts) also serves an FY2022 build.

const LANGS = [
  { lang: "en", named: (fy: number) => `FY${fy}` },
  { lang: "ja", named: (fy: number) => `${fy}\u{5e74}\u{5ea6}` }, // "{fy} nendo"
] as const;

const fyOf = (page: Page) => new URL(page.url()).searchParams.get("fy");
// The time the map shows: the time bar's label, or on a phone the sheet's time row.
const timeText = async (page: Page) => {
  await show(page, "time");
  return page.getByTestId("cursor-text").or(page.getByTestId("phone-hour")).first();
};
// The Method page's line on the values' year and build, a row that states the served year. The Japanese is written as escapes (the language rule).
const methodYear = (page: Page) =>
  page.getByText(/The values are for FY\d{4}|\u{5024}\u{306f}\d{4}\u{5e74}\u{5ea6}\u{306e}\u{3082}\u{306e}/u);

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

    test("on FY2022 the key numbers stay on the published year: the headline figure and its FY2024 label are unchanged", async ({
      page,
    }) => {
      // GET /v1/key-numbers is sent no `fy` (CLAUDE.md discipline 2: published figures come only from docs/key_numbers.json).
      const f = trustFigures(await createFixtureData("member").getKeyNumbers(), lang);
      // The row up to its first slot after the headline figure: "Of the {headline} substations in the register, ".
      const copy = SERVED_COPY.workbench![lang]!;
      const headline = copy["Method, trust, tiers"]!.split("{compared}")[0]!.replace("{headline}", f.headline!);
      await page.goto(`/docs/method?lang=${lang}&fiscalYears=two&fy=2022`);
      await expect(methodYear(page)).toContainText(named(2022));
      await expect(page.getByTestId("method-trust")).toContainText(headline);
      await page.goto(`/monitoring/validation?lang=${lang}&fiscalYears=two&fy=2022`);
      await expect(page.getByTestId("accuracy-header")).toContainText(copy["Accuracy, scope"]!);
      await expect(page.getByTestId("accuracy-header")).toContainText(named(2024));
      expect(fyOf(page)).toBe("2022");
    });

    test("on FY2022 the readers of routes without fy are off: no year statistic to choose, no export, and they are back on the default year", async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "desktop", "one width for the controls");
      // GET /v1/station-statistics and the export routes take no `fy` and answer the default year only.
      const yearStatistics = (p: Page) =>
        p
          .getByTestId("screen-statistic-0")
          .locator("option")
          .evaluateAll((os) => os.map((o) => (o as HTMLOptionElement).disabled));
      await page.goto(`/map?lang=${lang}&fiscalYears=two&fy=2022`);
      await mapArrives(page);
      await page.getByTestId("screen-button").click();
      expect(await yearStatistics(page)).toEqual([false, true, true, true, true]);
      await page.goto(`/data/stations?lang=${lang}&fiscalYears=two&fy=2022`);
      await expect(page.getByTestId("station-grid")).toBeVisible();
      await expect(page.getByTestId("station-export-button")).toHaveCount(0);
      await page.goto(`/data/stations?lang=${lang}&fiscalYears=two&fy=2024`);
      await expect(page.getByTestId("station-export-button")).toBeVisible();
      await page.goto(`/map?lang=${lang}&fiscalYears=two`);
      await mapArrives(page);
      await page.getByTestId("screen-button").click();
      expect(await yearStatistics(page)).toEqual([false, false, false, false, false]);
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
