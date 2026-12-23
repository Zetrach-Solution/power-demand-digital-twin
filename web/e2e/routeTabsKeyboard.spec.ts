// The route tab rows of Documentation, Monitoring and Data, by keyboard (#1735): the WAI-ARIA Tabs pattern with automatic activation, each tab a route. The key rule is the
// inspector's (src/lib/tabKeys.ts), so the inspector's row is driven once too.
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { mapArrives } from "./helpers";

const rows = [
  { name: "Documentation", path: "/docs/about", row: "docs-tabs" },
  { name: "Monitoring", path: "/monitoring", row: "monitoring-tabs" },
  { name: "Data", path: "/data", row: "data-tabs" },
] as const;

const focusedId = (page: Page) => page.evaluate(() => document.activeElement?.id ?? "");

/** The selected tab is the focused one, the only one marked selected, the address keeps the language, and its panel is named by it. */
async function selectedIs(page: Page, rowId: string, index: number) {
  const tabs = page.getByTestId(rowId).getByRole("tab");
  const tab = tabs.nth(index);
  await expect(tab).toHaveAttribute("aria-selected", "true");
  await expect(tab).toBeFocused();
  await expect(tabs.and(page.locator('[aria-selected="true"]'))).toHaveCount(1);
  await expect(page).toHaveURL(/[?&]lang=ja(&|$)/);
  const id = await tab.getAttribute("id");
  const panel = page.locator(`#${await tab.getAttribute("aria-controls")}`);
  await expect(panel).toHaveAttribute("role", "tabpanel");
  await expect(panel).toHaveAttribute("aria-labelledby", id!);
}

for (const r of rows)
  test(`the ${r.name} tab row is one Tab stop and its arrow, Home and End keys select a tab`, async ({ page }) => {
    await page.goto(`${r.path}?lang=ja`);
    const tabs = page.getByTestId(r.row).getByRole("tab");
    await expect(tabs.first()).toBeVisible();
    const n = await tabs.count();
    expect(n).toBeGreaterThanOrEqual(2);

    // From the rail, Tab reaches the selected tab only, and one more Tab leaves the row.
    await page.getByTestId("frame-rail").locator("a:visible, button:visible").last().focus();
    await page.keyboard.press("Tab");
    await expect(tabs.first()).toBeFocused();
    await expect(tabs.first()).toHaveAttribute("aria-selected", "true");
    await page.keyboard.press("Tab");
    expect(await page.evaluate((row) => document.activeElement?.closest(`[data-testid="${row}"]`) == null, r.row)).toBe(
      true,
    );
    await tabs.first().focus();

    // Arrow Right selects the next tab; Arrow Left from the first wraps to the last; Home and End go to either end.
    const url = page.url();
    await page.keyboard.press("ArrowRight");
    await expect(page).not.toHaveURL(url);
    await selectedIs(page, r.row, 1);
    await page.keyboard.press("Home");
    await selectedIs(page, r.row, 0);
    await page.keyboard.press("ArrowLeft");
    await selectedIs(page, r.row, n - 1);
    await page.keyboard.press("Home");
    await selectedIs(page, r.row, 0);
    await page.keyboard.press("End");
    await selectedIs(page, r.row, n - 1);

    // The station grid's phone card list is left out: its `aria-rowcount` and `aria-rowindex` on a list (aria-allowed-attr) predate this row, and stationGrid.spec.ts asserts them.
    const result = await new AxeBuilder({ page })
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .exclude('[data-testid="grid-cards"]')
      .analyze();
    expect(result.violations.map((v) => `${v.id}: ${v.nodes.map((x) => x.target.join(" ")).join(" | ")}`)).toEqual([]);
  });

test("the inspector's tab row keeps its keys: arrows wrap, Home and End jump", async ({ page }) => {
  test.skip(test.info().project.name !== "desktop", "the frame is the same at every width; one project is enough");
  await page.goto("/map?layer=headroom&lang=en");
  await mapArrives(page);
  const tabs = page.getByTestId("inspector-tabs").getByRole("tab");
  const n = await tabs.count();
  await page.getByTestId("inspector-tab-headroom").focus();
  await page.keyboard.press("ArrowRight");
  expect(await focusedId(page)).toBe(await tabs.nth(1).getAttribute("id"));
  await expect(tabs.nth(1)).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Home");
  await page.keyboard.press("ArrowLeft");
  await expect(tabs.nth(n - 1)).toHaveAttribute("aria-selected", "true");
  await expect(tabs.nth(n - 1)).toBeFocused();
  await page.keyboard.press("Home");
  await expect(tabs.first()).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("End");
  await expect(tabs.nth(n - 1)).toBeFocused();
  await expect(page.getByTestId("inspector-body")).toHaveAttribute(
    "aria-labelledby",
    (await tabs.nth(n - 1).getAttribute("id"))!,
  );
});
