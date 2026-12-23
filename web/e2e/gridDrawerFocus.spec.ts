import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { createFixtureData } from "../src/data/fixture";
import { expect, test } from "./base";

// The Data page's station drawer is a dialog named by its heading (the WAI-ARIA APG Dialog pattern, made responsive; WCAG 2.2 SC 2.4.3, 2.4.11 and 4.1.2): focus moves into it
// on open and back to the opener on close. On a phone it is modal (Tab wraps, the list behind is inert); at desktop it is not (nothing is inert, another row switches it).
// In the desktop (1440 px) and phone (375 px) projects, in en and ja.

const KEY = "AREA_A/S05";
const OTHER = "AREA_A/S06";

const nameOf = async (key: string) =>
  (await createFixtureData("member").getBundle()).units.find((u) => u.key === key)!.name;

/** The opener: the phone's card, or the desktop row's name button. */
const opener = async (page: Page, key: string) =>
  page.viewportSize()!.width < 640
    ? page.getByTestId(`grid-card-${key}`)
    : page.getByTestId(`grid-row-${key}`).getByRole("button", { name: await nameOf(key), exact: true });

const openByKeyboard = async (page: Page, lang: "en" | "ja") => {
  await page.goto(`/data/stations?lang=${lang}&g.area=AREA_A`);
  await expect(page.getByTestId("station-grid")).toBeVisible();
  const o = await opener(page, KEY);
  await o.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("grid-drawer")).toBeVisible();
  return o;
};

const focusInDrawer = (page: Page) =>
  page.evaluate(() => !!document.querySelector('[data-testid="grid-drawer"]')?.contains(document.activeElement));

const inertCount = (page: Page) => page.evaluate(() => document.querySelectorAll("[inert]").length);

for (const lang of ["en", "ja"] as const)
  test.describe(`the station drawer takes and gives back the focus, ${lang}`, () => {
    // eslint-disable-next-line no-empty-pattern
    test.beforeEach(({}, info) => {
      test.skip(info.project.name === "tablet", "the desktop and phone projects");
    });

    test("opened by keyboard, the focus is in a dialog named by the station", async ({ page }) => {
      await openByKeyboard(page, lang);
      expect(await focusInDrawer(page)).toBe(true);
      await expect(page.getByTestId("grid-drawer-close")).toBeFocused();
      await expect(page.getByTestId("grid-drawer")).toHaveAttribute("role", "dialog");
      await expect(page.getByTestId("grid-drawer")).toHaveAccessibleName(await nameOf(KEY));
    });

    test("Escape, and Close, close it and give the focus back to the opener", async ({ page }) => {
      const o = await openByKeyboard(page, lang);
      await page.keyboard.press("Escape");
      await expect(page.getByTestId("grid-drawer")).toHaveCount(0);
      await expect(o).toBeFocused();
      await page.keyboard.press("Enter");
      await expect(page.getByTestId("grid-drawer")).toBeVisible();
      await page.getByTestId("grid-drawer-close").click();
      await expect(page.getByTestId("grid-drawer")).toHaveCount(0);
      await expect(o).toBeFocused();
      expect(await inertCount(page)).toBe(0);
    });

    test("on a phone it is modal: Tab stays inside, the cards are inert, and nothing is once it closes", async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "phone", "the phone band");
      await openByKeyboard(page, lang);
      await expect(page.getByTestId("grid-drawer")).toHaveAttribute("aria-modal", "true");
      for (const key of ["Tab", "Tab", "Tab", "Shift+Tab", "Shift+Tab", "Shift+Tab"]) {
        await page.keyboard.press(key);
        expect(await focusInDrawer(page), key).toBe(true);
      }
      expect(await page.getByTestId("grid-cards").evaluate((e) => e.closest("[inert]") !== null)).toBe(true);
      expect(await page.getByTestId("grid-drawer").evaluate((e) => e.closest("[inert]") !== null)).toBe(false);
      await page.keyboard.press("Escape");
      await expect(page.getByTestId("grid-drawer")).toHaveCount(0);
      expect(await inertCount(page)).toBe(0);
    });

    test("at desktop it is not modal: nothing is inert, and a click on another row switches it", async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "desktop", "the desktop band");
      await openByKeyboard(page, lang);
      await expect(page.getByTestId("grid-drawer")).not.toHaveAttribute("aria-modal", "true");
      expect(await inertCount(page)).toBe(0);
      await page.getByTestId(`grid-row-${OTHER}`).click();
      await expect(page.getByTestId("grid-drawer-name")).toHaveText(await nameOf(OTHER));
      expect(await focusInDrawer(page)).toBe(true);
    });

    test("with the export panel open, the first Escape closes only the panel, and the second the drawer", async ({
      page,
    }) => {
      const o = await openByKeyboard(page, lang);
      await page.getByTestId("station-export-card-button").click();
      await expect(page.getByTestId("station-export-card-panel")).toBeVisible();
      await page.keyboard.press("Escape");
      await expect(page.getByTestId("station-export-card-panel")).toHaveCount(0);
      await expect(page.getByTestId("grid-drawer")).toBeVisible();
      await expect(page.getByTestId("station-export-card-button")).toBeFocused();
      await page.keyboard.press("Escape");
      await expect(page.getByTestId("grid-drawer")).toHaveCount(0);
      await expect(o).toBeFocused();
    });

    test("axe finds no serious or critical violation with the drawer open", async ({ page }) => {
      await openByKeyboard(page, lang);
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
