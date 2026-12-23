import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "./base";

// The area sheet is modal (the WAI-ARIA APG Modal Dialog pattern; WCAG 2.2 SC 2.4.3 and 2.4.11): Tab and Shift+Tab wrap inside it, the page behind it is inert while it is open,
// and nothing is left inert once it closes, by Escape or by the scrim. In the desktop (1440 px) and phone (375 px) projects, in en and ja.

const openSheet = async (page: Page, lang: "en" | "ja") => {
  await page.goto(`/monitoring?lang=${lang}`);
  await expect(page.getByTestId("monitoring-grid")).toBeVisible();
  await page.getByTestId("monitoring-open-AREA_C").click();
  await expect(page.getByTestId("monitoring-sheet")).toBeVisible();
};

const focusInSheet = (page: Page) =>
  page.evaluate(() => !!document.querySelector('[data-testid="monitoring-sheet"]')?.contains(document.activeElement));

const inertAncestor = (page: Page, id: string) => page.getByTestId(id).evaluate((e) => e.closest("[inert]") !== null);

const noInertLeft = async (page: Page) => {
  expect(await page.evaluate(() => document.querySelectorAll("[inert]").length)).toBe(0);
  await expect(page.getByTestId("monitoring-open-AREA_C")).toBeFocused();
};

for (const lang of ["en", "ja"] as const)
  test.describe(`the area sheet is modal, ${lang}`, () => {
    // eslint-disable-next-line no-empty-pattern
    test.beforeEach(({}, info) => {
      test.skip(info.project.name === "tablet", "the desktop and phone projects");
    });

    test("Tab and Shift+Tab never leave the sheet", async ({ page }) => {
      await openSheet(page, lang);
      expect(await focusInSheet(page)).toBe(true);
      for (const key of ["Tab", "Tab", "Tab", "Shift+Tab", "Shift+Tab", "Shift+Tab"]) {
        await page.keyboard.press(key);
        expect(await focusInSheet(page), key).toBe(true);
      }
    });

    test("the page behind is inert while the sheet is open; the scrim and the sheet are not", async ({ page }) => {
      await openSheet(page, lang);
      expect(await inertAncestor(page, "monitoring-open-AREA_A")).toBe(true);
      expect(await inertAncestor(page, "monitoring-read-more")).toBe(true);
      expect(await inertAncestor(page, "monitoring-sheet-backdrop")).toBe(false);
      expect(await inertAncestor(page, "monitoring-sheet")).toBe(false);
    });

    test("Escape, and a click on the scrim, leave nothing inert and give the focus back to the opener", async ({
      page,
    }) => {
      await openSheet(page, lang);
      await page.keyboard.press("Escape");
      await expect(page.getByTestId("monitoring-sheet")).toHaveCount(0);
      await noInertLeft(page);
      await page.getByTestId("monitoring-open-AREA_C").click();
      await expect(page.getByTestId("monitoring-sheet")).toBeVisible();
      await page.getByTestId("monitoring-sheet-backdrop").click({ position: { x: 5, y: 5 } });
      await expect(page.getByTestId("monitoring-sheet")).toHaveCount(0);
      await noInertLeft(page);
    });

    test("axe finds no serious or critical violation with the sheet open", async ({ page }) => {
      await openSheet(page, lang);
      const r = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(
        r.violations
          .filter((v) => v.impact === "serious" || v.impact === "critical")
          .map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`),
      ).toEqual([]);
    });
  });
