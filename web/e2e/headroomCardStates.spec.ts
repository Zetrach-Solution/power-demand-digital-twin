import { expect, test } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The headroom card's three states that are not a value (#1626): a station's headroom still loading shows the panel's shape, one that failed to load says so as an alert,
// and only a settled "no value" (the API's 404) shows the no-value layout with the jump to the other side. The failure and the wait are played by ?stationHeadroom=.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}
// headroom.spec's z1s unit: no load value, a settled 404.
const NO_LOAD = "AREA_B/S01";

const card = async (page: Parameters<typeof open>[0], lang: string, key: string, played = "") => {
  await open(page, `/map?layer=headroom&dir=load&lang=${lang}&st=${encodeURIComponent(key)}${played}`);
  await show(page, "display");
  return page.getByTestId("display-region");
};

for (const lang of ["en", "ja"] as const)
  test.describe(`headroom card states: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the card's two layouts");
    });
    const failed = SERVED_COPY.shell![lang]!["Panel, details could not load"]!;

    test("(a) a failed call is an alert, never the no-value layout", async ({ page }) => {
      const region = await card(page, lang, await stationWithLoad(), "&stationHeadroom=500");
      await expect(region.getByRole("alert")).toHaveText(failed);
      await expect(page.getByTestId("no-value-jump")).toHaveCount(0);
      await expect(page.getByTestId("headroom-figures")).toHaveCount(0);
    });

    test("(b) a failure the reload clears shows the value after the reload", async ({ page }) => {
      const region = await card(page, lang, await stationWithLoad(), "&stationHeadroom=500-once");
      await expect(region.getByRole("alert")).toHaveText(failed);
      await page.reload();
      await show(page, "display");
      await expect(page.getByTestId("median")).toBeVisible();
      await expect(page.getByTestId("display-region").getByRole("alert")).toHaveCount(0);
    });

    test("(c) a call still held shows the panel's shape, then the value", async ({ page }) => {
      // The page arrives on the other side, so the load side's call is held from the click on, not while the map arrives.
      await open(
        page,
        `/map?layer=headroom&dir=reverse&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}&stationHeadroom=slow`,
      );
      await show(page, "display");
      await page.getByTestId("strip-cell-load").click();
      const region = page.getByTestId("display-region");
      await expect(region.getByTestId("panel-loading")).toBeVisible();
      await expect(page.getByTestId("no-value-jump")).toHaveCount(0);
      await expect(page.getByTestId("median")).toBeVisible();
    });

    test("(d) a settled no-value still offers the jump and no alert", async ({ page }) => {
      const region = await card(page, lang, NO_LOAD);
      await expect(page.getByTestId("no-value-jump")).toBeVisible();
      await expect(region.getByRole("alert")).toHaveCount(0);
    });
  });
