import type { Locator } from "@playwright/test";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { openNational, show } from "./helpers";

// A station picked from one of the inspector's own lists replaces the button that picked it, so the focus moves to the inspector's station name, never to the page body
// (WCAG 2.2 SC 2.4.3, epic #1398). The next Tab goes on inside the inspector, not back to the top bar.

const press = async (page: Page, button: Locator) => {
  await button.focus();
  await expect(button).toBeFocused();
  await page.keyboard.press("Enter");
};

const keepsFocus = async (page: Page) => {
  await expect(page.getByTestId("inspector-name")).toBeFocused();
  expect(await page.evaluate(() => document.activeElement !== document.body)).toBe(true);
  await page.keyboard.press("Tab");
  expect(
    await page.evaluate(() => !!document.activeElement?.closest('[data-testid="inspector-frame"]')),
    "the next Tab stays inside the inspector",
  ).toBe(true);
};

for (const lang of ["en", "ja"] as const) {
  test(`a station picked from the headroom card's nearby list keeps the focus in the inspector: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "the desktop's size");
    // From the second substation of Town A1 the other three show a value on the load side, so they are listed.
    await openNational(page, `/map?layer=headroom&lang=${lang}&st=AREA_A%2FS02`);
    await show(page, "display");
    const row = page.getByTestId("nearby-row").first().getByRole("button");
    await press(page, row);
    await expect(page.getByTestId("map-region")).not.toHaveAttribute("data-selected", "AREA_A/S02");
    await keepsFocus(page);
  });

  test(`a station picked from the headroom municipality list keeps the focus in the inspector: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "the desktop's size");
    await openNational(page, `/map?layer=headroom&lang=${lang}`);
    const bundle = await createFixtureData("member").getBundle();
    const town = bundle.units.find((u) => u.municipality && u.area === "AREA_B")!.municipality!;
    await page.getByTestId("map-search-input").fill(town);
    await page.getByTestId("map-search-municipality").filter({ hasText: town }).click();
    await press(page, page.getByTestId("place-station").first());
    await expect(page.getByTestId("place-list")).toHaveCount(0);
    await keepsFocus(page);
  });

  test(`a station added from the net-flow "In the same municipality" list keeps the focus in the inspector: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "the desktop's size");
    await openNational(page, `/map?lang=${lang}&st=AREA_A/S01`);
    await show(page, "display");
    await press(page, page.getByTestId("same-municipality-add").first());
    await expect(page.getByTestId("map-region")).toHaveAttribute("data-stations", "AREA_A/S01,AREA_A/S02");
    await keepsFocus(page);
  });
}
