import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";

// The top bar's search is a WAI-ARIA 1.2 combobox (the APG's list autocomplete with automatic selection): focus stays in the field, `aria-activedescendant` names the
// option the arrows have reached, that option alone carries `aria-selected="true"`, and Enter activates exactly that option, a municipality or a station (WCAG 2.2 SC 2.1.1, 4.1.2).

const town = async () => {
  const bundle = await createFixtureData("member").getBundle();
  return bundle.units.find((u) => u.municipality && u.area === "AREA_B")!.municipality!;
};

/** The one option with `aria-selected="true"`, after checking the field names it. */
const activeOption = async (page: Page) => {
  const input = page.getByTestId("map-search-input");
  const selected = page.getByTestId("map-search-results").locator('[role="option"][aria-selected="true"]');
  await expect(selected).toHaveCount(1);
  const id = await selected.getAttribute("id");
  expect(id, "the active option has an id").toBeTruthy();
  await expect(input).toHaveAttribute("aria-activedescendant", id!);
  return selected;
};

test.beforeEach(({ page }, info) => {
  void page;
  test.skip(info.project.name !== "desktop", "the keyboard walk is at desktop width");
});

test("a typed municipality is the active option, and Enter opens its list of substations without selecting a station", async ({
  page,
}) => {
  const name = await town();
  await page.goto("/map?layer=headroom&lang=en");
  const region = page.getByTestId("map-region");
  await expect(region).toBeVisible();
  const before = await region.getAttribute("data-selected");
  const input = page.getByTestId("map-search-input");
  await input.fill(name);
  await expect(input).toHaveAttribute("aria-autocomplete", "list");
  const active = await activeOption(page);
  await expect(active).toHaveAttribute("data-testid", "map-search-municipality");
  await expect(active).toHaveAttribute("data-municipality", name);
  await input.press("Enter");
  await expect(page.getByTestId("place-list")).toBeVisible();
  await expect(region).toHaveAttribute("data-selected", before ?? "");
});

test("ArrowDown moves from the municipality to the first station, and Enter selects that station", async ({ page }) => {
  const name = await town();
  await page.goto("/map?layer=headroom&lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible();
  const input = page.getByTestId("map-search-input");
  await input.fill(name);
  const first = page.getByTestId("map-search-result").first();
  await expect(first).toBeVisible();
  const key = await first.getAttribute("data-key");
  await input.press("ArrowDown");
  const active = await activeOption(page);
  await expect(active).toHaveAttribute("data-key", key!);
  await input.press("Enter");
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", key!);
});

test("with no municipality results the first station is active, and Enter selects it", async ({ page }) => {
  await page.goto("/map?lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible();
  const input = page.getByTestId("map-search-input");
  await input.fill("AREA_B/S06");
  await expect(page.getByTestId("map-search-result").first()).toBeVisible();
  await input.press("Enter");
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", "AREA_B/S06");
});
