import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { withMW } from "../src/lib/units";

// A keyboard step on the map reaches a screen reader (WCAG 2.2 SC 4.1.3): the map's polite status, in the DOM and empty before the first key, says the
// substation now selected, on the headroom map with its value in MW or the no-value row, and Escape says the selection is cleared.

const row = (lang: "en" | "ja", key: string) => SERVED_COPY["workbench-controls"]![lang][key]!;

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

async function unitName(key: string) {
  const { units } = await createFixtureData("member").getBundle();
  return units.find((u) => u.key === key)!.name;
}

for (const lang of ["en", "ja"] as const) {
  test(`a keyboard step on the headroom map is announced, and so is Escape: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "the keyboard step is at desktop width");
    await page.goto(`/map?layer=headroom&lang=${lang}`);
    const region = page.getByTestId("map-region");
    await expect(region).toHaveAttribute("data-direction", /.+/);
    const status = page.getByRole("status").and(page.getByTestId("map-step-status"));
    await expect(status).toHaveCount(1);
    await expect(status).toHaveAttribute("aria-live", "polite");
    await expect(status).toHaveText("");
    await page.getByRole("application").focus();
    await page.keyboard.press("ArrowRight");
    await expect(region).not.toHaveAttribute("data-selected", "");
    const key = (await region.getAttribute("data-selected"))!;
    const value = (await region.getAttribute("data-focus-value")) ?? "";
    await expect(status).toContainText(await unitName(key));
    await expect(status).toContainText(value === "" ? row(lang, "Legend, no value") : withMW(Number(value), lang));
    await audit(page, `the headroom map after a step: ${lang}`);
    await page.keyboard.press("Escape");
    await expect(region).toHaveAttribute("data-selected", "");
    await expect(status).toHaveText(row(lang, "Map, step, cleared"));
  });

  test(`a keyboard step on the net-flow map says the substation: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "the keyboard step is at desktop width");
    await page.goto(`/map?lang=${lang}`);
    const region = page.getByTestId("map-region");
    await expect(region).toBeVisible();
    await page.getByRole("application").focus();
    await page.keyboard.press("ArrowRight");
    await expect(region).not.toHaveAttribute("data-selected", "");
    const key = (await region.getAttribute("data-selected"))!;
    await expect(page.getByTestId("map-step-status")).toContainText(await unitName(key));
  });
}
