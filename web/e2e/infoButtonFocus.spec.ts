import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { SERVED_COPY } from "../src/data/strings.served";
import { expect, test } from "./base";
import { open } from "./helpers";

// The top bar's info panel is a dialog (the WAI-ARIA APG Dialog pattern, made responsive; WCAG 2.2 SC 2.4.3 and 4.1.2): focus moves into it on open and back to the info button on
// close, and its close control is named as a close. On a phone the sheet is modal (Tab wraps, the page behind is inert). In the desktop (1440 px) and phone (375 px) projects, in en and ja.

const row = (lang: "en" | "ja", key: string) => SERVED_COPY["workbench"]![lang]![key]!;

const openByKeyboard = async (page: Page, lang: "en" | "ja") => {
  await open(page, `/map?lang=${lang}`);
  await page.getByTestId("info-button").focus();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("info-popover")).toBeVisible();
};

const focusInPanel = (page: Page) =>
  page.evaluate(() => !!document.querySelector('[data-testid="info-popover"]')?.contains(document.activeElement));

const focusOnBody = (page: Page) => page.evaluate(() => document.activeElement === document.body);

for (const lang of ["en", "ja"] as const)
  test.describe(`the info panel takes and gives back the focus, ${lang}`, () => {
    // eslint-disable-next-line no-empty-pattern
    test.beforeEach(({}, info) => {
      test.skip(info.project.name === "tablet", "the desktop and phone projects");
    });

    test("opened by keyboard, the focus is inside; Escape closes it and gives the focus back to the info button", async ({
      page,
    }) => {
      await openByKeyboard(page, lang);
      expect(await focusInPanel(page)).toBe(true);
      await page.keyboard.press("Escape");
      await expect(page.getByTestId("info-popover")).toBeHidden();
      await expect(page.getByTestId("info-button")).toBeFocused();
      expect(await focusOnBody(page)).toBe(false);
    });

    test("the close control is named as a close and gives the focus back to the info button", async ({ page }) => {
      await openByKeyboard(page, lang);
      const close = page.getByTestId("info-close");
      await expect(close).toHaveAccessibleName(row(lang, "Top bar, info, close"));
      await expect(close).not.toHaveAccessibleName(row(lang, "Top bar, info, name"));
      await close.click();
      await expect(page.getByTestId("info-popover")).toBeHidden();
      await expect(page.getByTestId("info-button")).toBeFocused();
      expect(await focusOnBody(page)).toBe(false);
    });

    test("on a phone the sheet is modal: Tab stays inside, the page behind is inert, and nothing is once it closes", async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "phone", "the phone band");
      await openByKeyboard(page, lang);
      await expect(page.getByTestId("info-popover")).toHaveAttribute("aria-modal", "true");
      for (let i = 0; i < 20; i++) {
        await page.keyboard.press("Tab");
        expect(await focusInPanel(page), `Tab ${i + 1}`).toBe(true);
      }
      await expect(page.getByTestId("frame-main")).toHaveAttribute("inert", "");
      await page.getByTestId("info-close").click();
      await expect(page.getByTestId("info-popover")).toBeHidden();
      await expect(page.getByTestId("frame-main")).not.toHaveAttribute("inert");
      await expect(page.getByTestId("info-button")).toBeFocused();
    });

    test("axe finds no violation with the panel open", async ({ page }) => {
      await openByKeyboard(page, lang);
      const r = await new AxeBuilder({ page }).include('[data-testid="info-popover"]').analyze();
      expect(r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
    });
  });
