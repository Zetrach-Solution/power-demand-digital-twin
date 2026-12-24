import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";

// On a phone the coverage grid is one button per area, with no header row and no tooltip (docs/design/spec-monitoring.md, "Phone"): the row names its one figure with the grid's
// own column row, "Monitoring, grid, whole-station", drawn above the value, so the figure is never bare (spec-monitoring.md §3; WCAG 2.2 SC 1.3.1 and 2.4.6; #2129).

const row = (lang: "en" | "ja", key: string) => SERVED_COPY["workbench"]![lang]![key]!;
const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

const openStatus = async (page: Page, lang: "en" | "ja") => {
  await page.goto(`/monitoring?lang=${lang}`);
  await expect(page.getByTestId("monitoring-status")).toBeVisible();
  await expect(page.getByTestId("monitoring-grid")).toBeVisible();
};

for (const theme of ["light", "dark"] as const)
  for (const lang of ["en", "ja"] as const)
    test(`at 375 px in ${lang}, ${theme}, Status passes axe with the labelled rows`, async ({ page }, info) => {
      test.skip(info.project.name !== "desktop", "the width is set by the test; one project runs it");
      await page.addInitScript((t) => localStorage.setItem("pgdt.theme", t), theme);
      await page.setViewportSize({ width: 375, height: 812 });
      await openStatus(page, lang);
      await page.screenshot({ path: info.outputPath(`status-375-${lang}-${theme}.png`), fullPage: true });
      const r = await new AxeBuilder({ page })
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(r.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
    });

for (const lang of ["en", "ja"] as const)
  test(`at 375 px in ${lang} each phone row names its figure as whole-station comparisons`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "the width is set by the test; one project runs it");
    await page.setViewportSize({ width: 375, height: 812 });
    await openStatus(page, lang);
    const label = row(lang, "Monitoring, grid, whole-station");
    const areas = (await createFixtureData("member").getBundle()).areas;
    expect(areas.length).toBeGreaterThan(0);
    for (const area of areas) {
      const item = page.getByTestId(`monitoring-row-${area}`);
      const value = page.getByTestId(`monitoring-whole-${area}`);
      await expect(item).toContainText(label);
      const named = item.getByTestId(`monitoring-whole-label-${area}`);
      await expect(named).toBeVisible();
      await expect(named).toHaveText(label);
      // The label sits above the value, in the same right-hand column.
      const l = (await named.boundingBox())!;
      const v = (await value.boundingBox())!;
      expect(l.y + l.height).toBeLessThanOrEqual(v.y + 1);
      // Whole, not clipped: the label wraps within its box.
      expect(await named.evaluate((e) => e.scrollWidth <= e.clientWidth + 1)).toBe(true);
      const open = page.getByTestId(`monitoring-open-${area}`);
      await expect(open).toHaveAccessibleName(
        new RegExp(`${escape(label)}\\s*${escape((await value.innerText()).trim())}`),
      );
      await expect(open).toHaveAttribute("aria-haspopup", "dialog");
      expect((await open.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    }
    await expect(page.getByTestId("monitoring-whole-AREA_C")).toHaveText(
      row(lang, "Monitoring, grid, no station truth"),
    );
    await expect(page.getByTestId("monitoring-whole-AREA_B")).toHaveAttribute("data-kind", "small");
    // The phone row still gives one n only: the partial count and the months stay in the sheet.
    await expect(page.locator('[data-testid^="monitoring-partial-"], [data-testid^="monitoring-months-"]')).toHaveCount(
      0,
    );
  });
