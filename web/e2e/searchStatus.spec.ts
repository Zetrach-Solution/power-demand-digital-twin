import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";

// A search's outcome reaches a screen reader (WCAG 2.2 SC 4.1.3, 1.3.1): the Data page's result line and the map search's no-match line are polite status
// messages, in the DOM before the member types so the change of their text is announced, and the map search's listbox holds options only.

const row = (lang: "en" | "ja", key: string, ns = "workbench") => SERVED_COPY[ns]![lang][key]!;
const fill = (text: string, vars: Record<string, string | number>) =>
  Object.entries(vars).reduce((s, [k, v]) => s.replaceAll(`{${k}}`, String(v)), text);
const NONSENSE = "zzzz-no-such";

/** No serious or critical violation in the state on screen, with the tags a11y.spec.ts audits. */
async function audit(page: Page, label: string) {
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  const bad = result.violations
    .filter((v) => v.impact === "serious" || v.impact === "critical")
    .map((v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`);
  expect(bad, label).toEqual([]);
}

for (const lang of ["en", "ja"] as const) {
  test(`the Data page's result line is a polite status, there before the search: ${lang}`, async ({ page }) => {
    const { datasets } = await createFixtureData("member").getDatasets();
    await page.goto(`/data?lang=${lang}`);
    await expect(page.getByTestId("datasets-page")).toBeVisible();
    const status = page.getByRole("status").and(page.getByTestId("datasets-result"));
    await expect(status).toHaveCount(1);
    await expect(status).toHaveAttribute("aria-live", "polite");
    await expect(status).toHaveText("");
    await page.getByTestId("datasets-search").fill("estimated_pv_mw");
    await expect(status).toHaveText(fill(row(lang, "Datasets, result"), { shown: 1, total: datasets.length }));
    await page.getByTestId("datasets-search").fill(NONSENSE);
    await expect(status).toHaveText(fill(row(lang, "Datasets, no match"), { text: NONSENSE }));
    await expect(page.getByTestId("datasets-clear")).toBeVisible();
    await audit(page, `the Data page with no match: ${lang}`);
  });

  test(`the map search's no-match line is a polite status beside a listbox of options only: ${lang}`, async ({
    page,
  }) => {
    await page.goto(`/map?lang=${lang}`);
    await expect(page.getByTestId("map-region")).toBeVisible();
    const search = page.getByTestId("map-search");
    const status = search.getByRole("status");
    await expect(status).toHaveCount(1);
    await expect(status).toHaveAttribute("aria-live", "polite");
    await expect(status).toHaveText("");
    await page.getByTestId("map-search-input").fill(NONSENSE);
    await expect(status).toHaveText(row(lang, "Search, no result, name, code or municipality", "workbench-controls"));
    await expect(status.getByTestId("map-search-none")).toBeVisible();
    await expect(page.getByTestId("map-search-results").locator(":scope > :not([role=option])")).toHaveCount(0);
    await audit(page, `the map search with no match: ${lang}`);
    // With results, every child of the listbox is an option.
    await page.getByTestId("map-search-input").fill("S1");
    await expect(page.getByTestId("map-search-result").first()).toBeVisible();
    await expect(status).toHaveText("");
    const roles = await page
      .getByTestId("map-search-results")
      .evaluate((ul) => [...ul.children].map((c) => c.getAttribute("role")));
    expect(roles.length).toBeGreaterThan(0);
    expect(roles.every((r) => r === "option")).toBe(true);
    await audit(page, `the map search with results: ${lang}`);
  });
}
