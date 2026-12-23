import { expect, test, type Page } from "./base";
import { createFixtureData, LONG_NAMES } from "../src/data/fixture";
import { clipped, mapArrives, openNational, projectStable, show } from "./helpers";

// A station's full name is the one thing that tells a member they have the right station: wherever the workbench shows it (the inspector's title, the search results and the nearby
// list) a long name wraps, and none is cut by an ellipsis (WCAG 2.2 SC 1.4.10). The fixture's two long names share all but their last word, so a cut name reads the same for both.
const [KEY, OTHER] = Object.keys(LONG_NAMES) as [string, string];
const NAME = LONG_NAMES[KEY]!;
const OTHER_NAME = LONG_NAMES[OTHER]!;
const PREFIX = NAME.slice(0, NAME.lastIndexOf(" "));

test.beforeEach(({ page }, info) => {
  void page;
  test.skip(info.project.name === "tablet", "the phone (375) and the desktop (1440)");
});

/** The selection head (the scope label and the name) is drawn whole and, on a phone, inside the sheet's lower edge, as phoneBand.spec.ts test 4 asks of a short name. */
const headIsWhole = async (page: Page) => {
  const title = page.getByTestId("inspector-name");
  await expect(title).toContainText(NAME);
  expect(await clipped(page, '[data-testid="inspector-header"]'), "the inspector's head").toEqual([]);
  if (page.viewportSize()!.width >= 640) return;
  const name = (await title.boundingBox())!;
  const sheet = (await page.getByTestId("dock-inspector").boundingBox())!;
  expect(name.y + name.height, "the name ends inside the peek").toBeLessThanOrEqual(sheet.y + sheet.height + 1);
};

for (const lang of ["en", "ja"] as const) {
  test(`${lang}: the search shows both long names whole and different, and the picked one heads the inspector`, async ({
    page,
  }) => {
    await page.goto(`/map?lang=${lang}`);
    await mapArrives(page);
    await page.getByTestId("map-search-input").fill(PREFIX);
    const rows = page.getByTestId("map-search-result");
    const mine = rows.and(page.locator(`[data-key="${KEY}"]`));
    const other = rows.and(page.locator(`[data-key="${OTHER}"]`));
    await expect(mine).toContainText(NAME);
    await expect(other).toContainText(OTHER_NAME);
    expect(await clipped(page, '[data-testid="map-search-results"]'), "the search results").not.toContainEqual(
      expect.stringContaining(PREFIX),
    );
    // What the member sees of the two rows' first lines differs.
    const seen = async (row: typeof mine) =>
      row
        .locator("span")
        .first()
        .evaluate((e) => {
          const r = e.getBoundingClientRect();
          return { text: e.textContent, wide: e.scrollWidth <= e.clientWidth + 1, height: r.height };
        });
    const [a, b] = [await seen(mine), await seen(other)];
    expect(a.wide && b.wide, "both names fit their row").toBe(true);
    expect(a.text).not.toBe(b.text);
    for (const row of [mine, other]) expect((await row.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await mine.click();
    await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", KEY);
    await headIsWhole(page);
  });

  test(`${lang}: a long name picked on the map heads the inspector whole, and its neighbour's long name is whole in the nearby list`, async ({
    page,
  }) => {
    await page.goto(`/map?layer=headroom&lang=${lang}`);
    await mapArrives(page);
    const unit = (await createFixtureData("member").getBundle()).units.find((u) => u.key === KEY)!;
    const [x, y] = await projectStable(page, unit.centre!);
    await page.mouse.click(x, y);
    const map = page.getByTestId("map-region");
    // On a phone the legend's pill can lie over a dot at the map's foot: a tap that selected nothing is followed by the address that names the station, its other route.
    if ((await map.getAttribute("data-selected")) !== KEY) {
      await page.goto(`/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(KEY)}`);
      await mapArrives(page);
    }
    await expect(map).toHaveAttribute("data-selected", KEY);
    await headIsWhole(page);
    await show(page, "display");
    const row = page.getByTestId("nearby-row").filter({ hasText: OTHER_NAME });
    await expect(row).toBeVisible();
    expect(await clipped(page, '[data-testid="nearby"]'), "the nearby list").toEqual([]);
    expect((await row.boundingBox())!.height).toBeGreaterThanOrEqual(44);
  });

  test(`${lang}: the net-flow inspector's same-municipality list and selection list show both long names whole and different`, async ({
    page,
  }) => {
    await openNational(page, `/map?lang=${lang}&st=${KEY}`);
    await show(page, "display");
    const add = page.getByTestId("same-municipality-add").and(page.locator(`[data-key="${OTHER}"]`));
    await expect(add).toContainText(OTHER_NAME);
    expect(await clipped(page, '[data-testid="same-municipality"]'), "the same-municipality list").toEqual([]);
    await add.click();
    const rows = page.getByTestId("selected-row");
    const mine = rows.and(page.locator(`[data-key="${KEY}"]`));
    const other = rows.and(page.locator(`[data-key="${OTHER}"]`));
    await expect(mine).toContainText(NAME);
    await expect(other).toContainText(OTHER_NAME);
    expect(await clipped(page, '[data-testid="compared"]'), "the selection list").toEqual([]);
    // What the member sees of the two names' first lines differs, the measure of the search test above.
    const seen = async (row: typeof mine) =>
      row
        .getByTestId("station-name")
        .locator("span:not([aria-hidden])")
        .first()
        .evaluate((e) => ({ text: e.textContent, wide: e.scrollWidth <= e.clientWidth + 1 }));
    const [a, b] = [await seen(mine), await seen(other)];
    expect(a.wide && b.wide, "both names fit their row").toBe(true);
    expect(a.text).not.toBe(b.text);
    const least = page.viewportSize()!.width < 640 ? 44 : 32;
    for (const row of [mine, other])
      expect((await row.getByTestId("station-name").boundingBox())!.height).toBeGreaterThanOrEqual(least);
  });
}
