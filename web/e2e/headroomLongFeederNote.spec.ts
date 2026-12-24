import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { SERVED_COPY } from "../src/data/strings.served";
import { expect, test } from "./base";
import { show } from "./helpers";

// The long-feeder caveat on the headroom card (#2103): the sentence that says what the flag means for the figure is visible text under its chip, read once as the chip's
// description, never a `title` that a phone or a keyboard never shows. The fixture flags S05 (with a record) and S08 (no record); S01 is not flagged.
const arrive = async (page: Page, lang: string, station: string) => {
  await page.goto(`/map?layer=headroom&st=AREA_A%2F${station}&lang=${lang}`);
  await show(page, "display");
};

for (const lang of ["en", "ja"] as const)
  test.describe(`headroom card, long-feeder note: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the card's two layouts");
    });
    const note = SERVED_COPY.headroom![lang]!["Flag, long feeder"]!;

    test("(a) a flagged station's note is visible without hover or focus, and wraps rather than being cut", async ({
      page,
    }) => {
      await arrive(page, lang, "S05");
      const p = page.getByTestId("long-feeder-note");
      await expect(p).toBeVisible();
      await expect(p).toHaveText(note);
      const fits = await p.evaluate((el) => el.scrollWidth <= el.clientWidth);
      expect(fits).toBe(true);
    });

    test("(b) the chip has no title, and its description is the note, read once", async ({ page }) => {
      await arrive(page, lang, "S05");
      const chip = page.getByTestId("long-feeder-chip");
      await expect(chip).not.toHaveAttribute("title");
      const id = await page.getByTestId("long-feeder-note").getAttribute("id");
      expect(id).toBeTruthy();
      await expect(chip).toHaveAttribute("aria-describedby", id!);
      await expect(chip).toHaveAccessibleDescription(note);
      await expect(chip).not.toContainText(note);
    });

    test("(c) a flagged station with no value shows the same note; an unflagged one shows neither chip nor note", async ({
      page,
    }) => {
      await arrive(page, lang, "S08");
      await expect(page.getByTestId("long-feeder-note")).toBeVisible();
      await expect(page.getByTestId("long-feeder-note")).toHaveText(note);
      await arrive(page, lang, "S01");
      await expect(page.getByTestId("median")).toBeVisible();
      await expect(page.getByTestId("long-feeder-chip")).toHaveCount(0);
      await expect(page.getByTestId("long-feeder-note")).toHaveCount(0);
    });

    for (const theme of ["light", "dark"] as const)
      test(`(d) the flagged card has no serious accessibility finding: ${theme}`, async ({ page }) => {
        await page.addInitScript((t) => localStorage.setItem("pgdt.theme", t), theme);
        await arrive(page, lang, "S05");
        await expect(page.getByTestId("long-feeder-chip")).toBeVisible();
        const result = await new AxeBuilder({ page })
          .include('[data-testid="long-feeder"]')
          .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
          .analyze();
        expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
      });
  });
