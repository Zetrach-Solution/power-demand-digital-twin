import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show, signInWithOrganisation } from "./helpers";

// The What-if form marks text the browser cannot read as a number as typed (#1710, under #1398): such text in a number field stays on screen while the
// value reads empty, with validity.badInput set. The field is marked in error before any Run, and its message is shown. Desktop and phone, English and Japanese.

/** Text Chromium keeps as badInput: it drops the second point of "2.5.1" (leaving "2.51", a number), but keeps "1e" and "--5". */
const TEXT = "1e";

const data = createFixtureData("member");
/** A station the fixture gives a load headroom value, as whatIf.spec.ts picks it. */
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function openTab(page: Page, lang: "en" | "ja") {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  await expect(page.getByTestId("whatif-form")).toBeVisible();
}

for (const lang of ["en", "ja"] as const)
  test.describe(`the What-if form marks text that is not a number as typed: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    });

    test(`${TEXT} in the size is marked in error before any Run, and blocks Run`, async ({ page }) => {
      await openTab(page, lang);
      const size = page.getByTestId("whatif-size_kw");
      await size.pressSequentially(TEXT);
      expect(await size.evaluate((el: HTMLInputElement) => el.validity.badInput)).toBe(true);
      await expect(size).toHaveAttribute("aria-invalid", "true");
      await expect(page.getByTestId("whatif-range")).toBeVisible();
      await expect(page.getByTestId("whatif-submit")).toBeDisabled();
      await expect(page.getByTestId("whatif-submit-reason")).toBeVisible();
      await expect(page.getByTestId("whatif-range")).toHaveText(SERVED_COPY.headroom![lang]!["What-if, not a number"]!);
      // A second unreadable keystroke keeps the mark; a number clears it.
      await size.press("-");
      await expect(size).toHaveAttribute("aria-invalid", "true");
      await size.press("Backspace");
      await size.press("Backspace");
      await expect(size).toHaveAttribute("aria-invalid", "false");
      await expect(page.getByTestId("whatif-range")).toHaveCount(0);
    });

    test("axe finds nothing serious with the message shown", async ({ page }) => {
      await openTab(page, lang);
      await page.getByTestId("whatif-size_kw").pressSequentially(TEXT);
      await expect(page.getByTestId("whatif-range")).toBeVisible();
      const result = await new AxeBuilder({ page })
        .include('[data-testid="whatif-form"]')
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
    });
  });
