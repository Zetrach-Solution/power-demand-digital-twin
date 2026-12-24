import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { SERVED_COPY } from "../src/data/strings.served";
import { expect, test } from "./base";
import { open } from "./helpers";

// The KPI strip's states that are not a value (#1980): a selected station's year still loading shows each figure's shape and a busy strip, one that failed to load says so as an
// alert, and only a settled hour with no finite value reads "—". The failure and the hold are played by ?stationYear=. kpiStrip.spec.ts keeps the strip with nothing selected.
const STATION = "AREA_A%2FS01";
const cells = ["net", "pv", "demand"] as const;

// The phone's KPI row is the compact strip at the head of the sheet, drawn in its peek; elsewhere the strip is the frame's.
const strip = (page: Page) => page.getByTestId("scope-bar");
const arrive = (page: Page, lang: string, played: string) => open(page, `/map?lang=${lang}&st=${STATION}${played}`);

for (const lang of ["en", "ja"] as const)
  test.describe(`KPI strip states: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the strip's two layouts");
    });
    const failed = SERVED_COPY.shell![lang]!["Panel, details could not load"]!;

    test("(a) a failed call is an alert in the strip, never a figure", async ({ page }) => {
      await arrive(page, lang, "&stationYear=500");
      await expect(strip(page).getByRole("alert")).toHaveText(failed);
      for (const c of cells) await expect(page.getByTestId(`scope-figure-${c}`)).not.toContainText("MW");
    });

    test("(b) a failure the reload clears shows the figures after the reload", async ({ page }) => {
      await arrive(page, lang, "&stationYear=500-once");
      await expect(strip(page).getByRole("alert")).toHaveText(failed);
      await page.reload();
      for (const c of cells) await expect(page.getByTestId(`scope-figure-${c}`)).toContainText("MW");
      await expect(strip(page).getByRole("alert")).toHaveCount(0);
    });

    test("(c) a call still held shows each figure's shape on a busy strip, then the figures", async ({ page }) => {
      await arrive(page, lang, "&stationYear=slow");
      await expect(strip(page)).toHaveAttribute("aria-busy", "true");
      for (const c of cells) {
        const f = page.getByTestId(`scope-figure-${c}`);
        await expect(f.getByTestId("scope-figure-loading")).toHaveCount(1);
        await expect(f).not.toContainText("—");
      }
      await page.evaluate(() => (window as unknown as { __releaseStationYear: () => void }).__releaseStationYear());
      for (const c of cells) await expect(page.getByTestId(`scope-figure-${c}`)).toContainText("MW");
      await expect(strip(page)).not.toHaveAttribute("aria-busy", "true");
    });

    for (const theme of ["light", "dark"] as const)
      test(`(d) the failed strip has no serious accessibility finding: ${theme}`, async ({ page }) => {
        await page.addInitScript((t) => localStorage.setItem("pgdt.theme", t), theme);
        await arrive(page, lang, "&stationYear=500");
        await expect(strip(page).getByRole("alert")).toBeVisible();
        const result = await new AxeBuilder({ page })
          .include('[data-testid="scope-bar"]')
          .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
          .analyze();
        expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
      });
  });
