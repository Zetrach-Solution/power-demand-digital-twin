import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { open, show, signInWithOrganisation } from "./helpers";

// Adding or removing a part of a combined project from the keyboard keeps the focus in the What-if form (#1698, WCAG 2.4.3): after an add, on the new part's
// kind; after a remove, on the part now in that position, else the one before it. Never on the page body. Desktop and phone, English, keyboard only.

const data = createFixtureData("member");
/** A station the fixture gives a load headroom value, as whatIf.spec.ts picks it. */
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function openTab(page: Page) {
  await open(page, `/map?layer=headroom&lang=en&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  await expect(page.getByTestId("whatif-form")).toBeVisible();
}

const part = (page: Page, i: number) => page.locator(`[data-testid="whatif-part"][data-position="${i}"]`);

/** Presses Enter on a button reached by focus, never by a click. */
async function enterOn(page: Page, testId: string, within?: number) {
  const scope = within === undefined ? page : part(page, within);
  await scope.getByTestId(testId).focus();
  await page.keyboard.press("Enter");
}

async function expectKindFocused(page: Page, i: number) {
  await expect(part(page, i).getByTestId("whatif-kind")).toBeFocused();
  expect(await page.evaluate(() => document.activeElement?.tagName)).not.toBe("BODY");
}

test.describe("the What-if form keeps the focus when a part is added or removed", () => {
  test.beforeEach(() => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
  });

  test("adding up to the third part, then removing the last and the first, leaves the focus on a part's kind", async ({
    page,
  }) => {
    await openTab(page);
    await part(page, 0).getByTestId("whatif-size_kw").fill("5000");
    await enterOn(page, "whatif-add-part");
    await enterOn(page, "whatif-add-part");
    await expect(page.getByTestId("whatif-part")).toHaveCount(3);
    await expectKindFocused(page, 2);

    await enterOn(page, "whatif-remove-part", 2);
    await expect(page.getByTestId("whatif-part")).toHaveCount(2);
    await expectKindFocused(page, 1);

    await enterOn(page, "whatif-remove-part", 0);
    await expect(page.getByTestId("whatif-part")).toHaveCount(1);
    await expectKindFocused(page, 0);
    await page.keyboard.press("Tab");
    await expect(part(page, 0).getByTestId("whatif-size_kw")).toBeFocused();
  });

  test("adding a second part to a single one focuses the new part's kind", async ({ page }) => {
    await openTab(page);
    await enterOn(page, "whatif-add-part");
    await expect(page.getByTestId("whatif-part")).toHaveCount(2);
    await expectKindFocused(page, 1);
  });
});
