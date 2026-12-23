import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { open } from "./helpers";

// The map's Screen conditions are a dialog (the WAI-ARIA APG Dialog pattern, made responsive; docs/design/spec-screening.md): opened from the keyboard the focus moves in (WCAG 2.2 SC 2.4.3),
// Escape closes it (SC 2.1.1), Close and Escape give the focus back to the control that opened it, never to <body> (SC 2.4.3), and the opener says what it opens (SC 4.1.2). On a phone the
// sheet is modal: Tab stays inside and the page it covers is inert (SC 2.4.11). In the desktop (1440 px) and phone (375 px) projects, in en and ja, on the fixture data.

const SCREEN_SET = "screen=all!net~gt~0~";

const panel = (page: Page) => page.getByTestId("screen-panel");
const focusInPanel = (page: Page) =>
  page.evaluate(() => !!document.querySelector('[data-testid="screen-panel"]')?.contains(document.activeElement));
const focusOnBody = (page: Page) => page.evaluate(() => document.activeElement === document.body);
const inertCount = (page: Page) => page.evaluate(() => document.querySelectorAll("[inert]").length);

const openByKeyboard = async (page: Page, opener: string) => {
  await page.getByTestId(opener).focus();
  await page.keyboard.press("Enter");
  await expect(panel(page)).toBeVisible();
};

for (const lang of ["en", "ja"] as const)
  test.describe(`the screen's conditions take and give back the focus, ${lang}`, () => {
    // eslint-disable-next-line no-empty-pattern
    test.beforeEach(({}, info) => {
      test.skip(info.project.name === "tablet", "the desktop and phone projects");
    });

    test("opened by keyboard, the focus is inside; Escape closes it and gives the focus back to the Screen button", async ({
      page,
    }) => {
      await open(page, `/map?lang=${lang}`);
      await openByKeyboard(page, "screen-button");
      expect(await focusInPanel(page)).toBe(true);
      await page.keyboard.press("Escape");
      await expect(panel(page)).toHaveCount(0);
      await expect(page.getByTestId("screen-button")).toBeFocused();
    });

    test("Close, activated from the keyboard, gives the focus back to the Screen button, never to the body", async ({
      page,
    }) => {
      await open(page, `/map?lang=${lang}`);
      await openByKeyboard(page, "screen-button");
      await page.keyboard.press("Escape");
      await openByKeyboard(page, "screen-button");
      await page.getByTestId("screen-panel-close").focus();
      await page.keyboard.press("Enter");
      await expect(panel(page)).toHaveCount(0);
      await expect(page.getByTestId("screen-button")).toBeFocused();
      expect(await focusOnBody(page)).toBe(false);
    });

    test("with a screen set, Escape gives the focus back to the control that opened the conditions", async ({
      page,
    }, info) => {
      await open(page, `/map?lang=${lang}&${SCREEN_SET}`);
      await expect(page.getByTestId("screen-tag").first()).toBeVisible();
      // On a phone the tag's row opens the conditions; on a wide screen the tag in the strip opens nothing and the Screen button does.
      const opener = info.project.name === "phone" ? "screen-tag-open" : "screen-button";
      await openByKeyboard(page, opener);
      expect(await focusInPanel(page)).toBe(true);
      await page.keyboard.press("Escape");
      await expect(panel(page)).toHaveCount(0);
      await expect(page.getByTestId(opener)).toBeFocused();
    });

    test("typing into a condition keeps the focus in that field: the focus moves in once, on open, and never again", async ({
      page,
    }) => {
      await open(page, `/map?lang=${lang}`);
      await openByKeyboard(page, "screen-button");
      const field = page.getByTestId("screen-value-0");
      await field.focus();
      // One key at a time, so every keystroke re-renders the panel before the next one.
      await field.pressSequentially("123", { delay: 50 });
      await expect(field).toBeFocused();
      await expect(field).toHaveValue("123");
      await expect(page.getByTestId("screen-panel-close")).not.toBeFocused();
    });

    test("the Screen button says it opens a dialog and, while it is open, which one", async ({ page }) => {
      await open(page, `/map?lang=${lang}`);
      const button = page.getByTestId("screen-button");
      await expect(button).toHaveAttribute("aria-haspopup", "dialog");
      await expect(button).not.toHaveAttribute("aria-controls", /.*/);
      await openByKeyboard(page, "screen-button");
      const id = await panel(page).getAttribute("id");
      expect(id).toBeTruthy();
      await expect(button).toHaveAttribute("aria-controls", id!);
      await expect(button).toHaveAttribute("aria-expanded", "true");
    });

    test("on a phone the sheet is modal: Tab and Shift+Tab stay inside, the page behind is inert, and no inert is left once it closes", async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "phone", "the phone band");
      await open(page, `/map?lang=${lang}`);
      expect(await inertCount(page)).toBe(0);
      await openByKeyboard(page, "screen-button");
      await expect(panel(page)).toHaveAttribute("aria-modal", "true");
      for (const key of ["Tab", "Shift+Tab"])
        for (let i = 0; i < 10; i++) {
          await page.keyboard.press(key);
          expect(await focusInPanel(page), `${key} ${i + 1}`).toBe(true);
        }
      // What the sheet covers: the map, and the sheet's own time row beside the panel.
      for (const id of ["map-region", "phone-time-row"])
        expect(
          await page
            .getByTestId(id)
            .first()
            .evaluate((el) => el.closest("[inert]") !== null),
          id,
        ).toBe(true);
      // The sheet open with the focus inside, for the report.
      await info.attach(`screen-sheet-${lang}.png`, { body: await page.screenshot(), contentType: "image/png" });
      await page.keyboard.press("Escape");
      await expect(panel(page)).toHaveCount(0);
      expect(await inertCount(page)).toBe(0);
      await expect(page.getByTestId("screen-button")).toBeFocused();
    });

    test("axe finds no WCAG 2.2 AA violation with the panel open", async ({ page }) => {
      await open(page, `/map?lang=${lang}`);
      await openByKeyboard(page, "screen-button");
      const r = await new AxeBuilder({ page })
        .include('[data-testid="screen-panel"]')
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
    });
  });
