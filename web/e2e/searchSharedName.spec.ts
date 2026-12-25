import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { mapArrives } from "./helpers";

// A municipality is its code, never its name: ?bundle=shared-names gives three towns the one name Town A1, two in area A and one in area C, each with its own code.
// Each is a search result of its own that names its area, and picking it fits the map to that town's stations alone and lists only them.

const NAME = "Town A1";
const SHARED = new Set(["Town A1", "Town A2", "Town C1"]);

const towns = async () => {
  const bundle = await createFixtureData("member").getBundle();
  const units = bundle.units.filter((u) => u.municipality && SHARED.has(u.municipality));
  const codes = [...new Set(units.map((u) => u.municipalityCode!))];
  return codes.map((code) => {
    const here = units.filter((u) => u.municipalityCode === code);
    return { code, area: here[0]!.area, names: bundle.areaNames[here[0]!.area]!, here };
  });
};

const view = (page: Page) => page.evaluate(() => window.__pgdtMap!.bounds());

const openSearch = async (page: Page, lang: "en" | "ja") => {
  await page.goto(`/map?layer=headroom&lang=${lang}&bundle=shared-names`);
  await mapArrives(page);
  await page.getByTestId("map-search-input").fill(NAME);
};

test("three towns that share a name are three results, each naming its area", async ({ page }) => {
  const all = await towns();
  expect(all).toHaveLength(3);
  await openSearch(page, "en");
  const options = page.getByTestId("map-search-municipality");
  await expect(options).toHaveCount(3);
  for (const t of all) {
    const option = options.and(page.locator(`[data-municipality-code="${t.code}"]`));
    await expect(option).toHaveCount(1);
    await expect(option.getByTestId("map-search-municipality-area")).toHaveText(t.names.en);
  }
});

test("in Japanese, each result's area line is the Japanese area name", async ({ page }) => {
  await openSearch(page, "ja");
  for (const t of await towns()) {
    const option = page.locator(`[data-testid="map-search-municipality"][data-municipality-code="${t.code}"]`);
    await expect(option.getByTestId("map-search-municipality-area")).toHaveText(t.names.ja);
  }
});

for (const k of [0, 1, 2]) {
  test(`picking same-name town ${k + 1} fits the map to its stations only and lists only them`, async ({ page }) => {
    const t = (await towns())[k]!;
    await openSearch(page, "en");
    await page.locator(`[data-testid="map-search-municipality"][data-municipality-code="${t.code}"]`).click();
    const at = t.here.filter((u) => u.centre).map((u) => u.centre!);
    const x = {
      w: Math.min(...at.map((c) => c[0])),
      e: Math.max(...at.map((c) => c[0])),
      s: Math.min(...at.map((c) => c[1])),
      n: Math.max(...at.map((c) => c[1])),
    };
    // The view holds every station of the town, is centred on the town (a fit to two of the towns centres between them, 0.15 degrees or more away), and is closer than the whole country.
    await expect
      .poll(async () => {
        const [w, s, e, n] = await view(page);
        const outside = at.filter((c) => c[0] < w || c[0] > e || c[1] < s || c[1] > n).length;
        const centred = Math.abs((w + e) / 2 - (x.w + x.e) / 2) < 0.1 && Math.abs((s + n) / 2 - (x.s + x.n) / 2) < 0.1;
        return { outside, centred, closer: e - w < 3 };
      })
      .toEqual({ outside: 0, centred: true, closer: true });
    if (await page.getByTestId("peek").isVisible()) await page.getByTestId("peek").click();
    await expect(page.getByTestId("place-station")).toHaveText(t.here.map((u) => u.name));
  });
}
