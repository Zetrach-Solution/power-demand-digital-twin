import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "./base";
import { SERVED_COPY } from "../src/data/strings.served";

// Monitoring's states that are not a value (#2080): a bundle still loading shows the grid's shape on a busy view, one that failed says so as an alert, and neither is drawn as
// "nothing to show"; a link to Validation keeps its view while the bundle is unsettled. The hold and the failure are played by ?bundle=. main.tsx retries a failed query once,
// so the alert is awaited past that retry. monitoring.spec.ts and accuracyPanel.spec.ts keep the loaded pages.

const row = (lang: "en" | "ja", key: string) => SERVED_COPY["workbench"]![lang]![key]!;
const AFTER_RETRY = { timeout: 15_000 };
const status = (page: Page) => page.getByTestId("monitoring-status");

for (const lang of ["en", "ja"] as const)
  test.describe(`Monitoring load states: ${lang}`, () => {
    // eslint-disable-next-line no-empty-pattern
    test.beforeEach(({}, info) => {
      test.skip(info.project.name === "tablet", "the desktop and phone projects");
    });

    test("(a) a failed bundle is an alert in Status, never an empty grid", async ({ page }) => {
      await page.goto(`/monitoring?lang=${lang}&bundle=500`);
      const alert = status(page).getByRole("alert");
      await expect(alert).toHaveText(row(lang, "Monitoring, could not read"), AFTER_RETRY);
      await expect(alert).toHaveAttribute("data-testid", "monitoring-could-not-load");
      await expect(page.getByTestId("monitoring-grid")).toHaveCount(0);
      await expect(status(page)).not.toContainText("—");
      await expect(status(page)).not.toHaveText(/(^|\s)0(\s|$)/);
      await expect(page.getByTestId("monitoring-tab-status")).toHaveAttribute("aria-selected", "true");
    });

    test("(b) a held bundle is a busy Status with the grid's shape, and no alert", async ({ page }) => {
      await page.goto(`/monitoring?lang=${lang}&bundle=stall`);
      await expect(status(page)).toHaveAttribute("aria-busy", "true");
      await expect(status(page).getByTestId("monitoring-loading")).toBeVisible();
      await expect(page.getByTestId("monitoring-grid")).toHaveCount(0);
      await expect(page.getByRole("alert")).toHaveCount(0);
    });

    test("(c) a link to Validation keeps its view while the bundle fails or is held", async ({ page }) => {
      await page.goto(`/monitoring/validation?lang=${lang}&bundle=500`);
      const panel = page.getByTestId("monitoring-panel");
      await expect(panel.getByRole("alert")).toHaveText(row(lang, "Monitoring, could not read"), AFTER_RETRY);
      await expect(page).toHaveURL(/\/monitoring\/validation\?/);
      await expect(page.getByTestId("monitoring-tab-validation")).toHaveAttribute("aria-selected", "true");

      await page.goto(`/monitoring/validation?lang=${lang}&bundle=stall`);
      await expect(page.getByTestId("validation-page")).toHaveAttribute("aria-busy", "true");
      await expect(panel.getByTestId("monitoring-loading")).toBeVisible();
      await expect(page).toHaveURL(/\/monitoring\/validation\?/);
      await expect(page.getByTestId("monitoring-tab-validation")).toHaveAttribute("aria-selected", "true");
      await expect(page.getByRole("alert")).toHaveCount(0);
    });

    test("(d) the unplayed Status and Validation are unchanged", async ({ page }) => {
      await page.goto(`/monitoring?lang=${lang}`);
      await expect(page.getByTestId("monitoring-grid")).toBeVisible();
      await expect(status(page)).not.toHaveAttribute("aria-busy", "true");
      await expect(page.getByTestId("monitoring-loading")).toHaveCount(0);
      await expect(page.getByTestId("monitoring-tabs").getByRole("tab")).toHaveText([
        row(lang, "Monitoring, tab, status"),
        row(lang, "Monitoring, tab, validation"),
        row(lang, "Monitoring, tab, how to read"),
      ]);
      await page.goto(`/monitoring/validation?lang=${lang}`);
      await expect(page.getByTestId("accuracy-areas")).toBeVisible();
      await expect(page.getByTestId("validation-page")).not.toHaveAttribute("aria-busy", "true");
      await expect(page.getByRole("alert")).toHaveCount(0);
    });

    for (const theme of ["light", "dark"] as const)
      for (const played of ["500", "stall"] as const)
        test(`(e) axe finds nothing serious with the bundle ${played}: ${theme}`, async ({ page }) => {
          await page.addInitScript((t) => localStorage.setItem("pgdt.theme", t), theme);
          await page.goto(`/monitoring?lang=${lang}&bundle=${played}`);
          if (played === "500") await expect(status(page).getByRole("alert")).toBeVisible(AFTER_RETRY);
          else await expect(status(page).getByTestId("monitoring-loading")).toBeVisible();
          const r = await new AxeBuilder({ page })
            .include('[data-testid="monitoring"]')
            .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
            .analyze();
          const serious = r.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
          expect(serious.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
        });
  });
