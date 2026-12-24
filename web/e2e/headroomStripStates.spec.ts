import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { SERVED_COPY } from "../src/data/strings.served";
import { expect, test } from "./base";
import { open, show } from "./helpers";

// The headroom page's states that are not a value (#2024): a headroom map still loading shows each strip figure's shape and a busy strip, one that failed to load says so as an alert, and
// the Headroom tab's national face does the same in place of its line and bars. The failure and the hold are played by ?headroomMap=. headroomStrip.spec.ts keeps the strip with nothing
// selected. A failed or held map draws the map's own skeleton, not its region, so a played page is awaited by its strip; the unplayed page is opened as kpiStripStates.spec.ts opens it.
const STATION = "AREA_A%2FS02";
const kinds = ["reverse", "load"] as const;

const strip = (page: Page) => page.getByTestId("scope-bar");
const url = (lang: string, played = "", st = `&st=${STATION}`) => `/map?layer=headroom&lang=${lang}${st}${played}`;
const arrive = async (page: Page, lang: string, played: string, st?: string) => {
  await page.goto(url(lang, played, st));
  await expect(strip(page)).toHaveCount(1);
};
const release = (page: Page) =>
  page.evaluate(() => (window as unknown as { __releaseHeadroomMap: () => void }).__releaseHeadroomMap());
/** Each figure as the unplayed page shows it, once it has settled. */
const unplayed = async (page: Page, lang: string) => {
  await open(page, url(lang));
  const out: Record<string, string> = {};
  for (const k of kinds) {
    const f = page.getByTestId(`strip-figure-${k}`);
    await expect(f.getByTestId("strip-figure-loading")).toHaveCount(0);
    await expect(f).toHaveText(/\S/);
    out[k] = await f.innerText();
  }
  return out;
};
const figuresEqual = async (page: Page, want: Record<string, string>) => {
  for (const k of kinds) await expect(page.getByTestId(`strip-figure-${k}`)).toHaveText(want[k]!);
};
const national = async (page: Page, lang: string, played: string) => {
  await arrive(page, lang, played, "");
  await show(page, "display");
};
const axe = async (page: Page, within: string) => {
  const result = await new AxeBuilder({ page })
    .include(within)
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
};

for (const lang of ["en", "ja"] as const)
  test.describe(`headroom strip states: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the strip's two layouts");
    });
    const failed = SERVED_COPY.shell![lang]!["Panel, details could not load"]!;

    test("(a) a failed map is an alert in the strip, never a figure or a dash", async ({ page }) => {
      await arrive(page, lang, "&headroomMap=500");
      await expect(strip(page).getByRole("alert")).toHaveText(failed);
      for (const k of kinds) {
        const f = page.getByTestId(`strip-figure-${k}`);
        await expect(f).not.toContainText("—");
        await expect(f).not.toContainText("MW");
      }
    });

    test("(b) a failure the reload clears shows the unplayed figures after the reload", async ({ page }) => {
      const want = await unplayed(page, lang);
      await arrive(page, lang, "&headroomMap=500-once");
      await expect(strip(page).getByRole("alert")).toHaveText(failed);
      await page.reload();
      await figuresEqual(page, want);
      await expect(strip(page).getByRole("alert")).toHaveCount(0);
    });

    test("(c) a map still held shows each figure's shape on a busy strip, then the unplayed figures", async ({
      page,
    }) => {
      const want = await unplayed(page, lang);
      await arrive(page, lang, "&headroomMap=slow");
      await expect(strip(page)).toHaveAttribute("aria-busy", "true");
      for (const k of kinds) {
        const f = page.getByTestId(`strip-figure-${k}`);
        await expect(f.getByTestId("strip-figure-loading")).toHaveCount(1);
        await expect(f).not.toContainText("—");
      }
      await release(page);
      await figuresEqual(page, want);
      await expect(strip(page)).not.toHaveAttribute("aria-busy", "true");
    });

    test("(d) the Headroom tab with nothing selected says a failed map failed, and shows a held one loading", async ({
      page,
    }) => {
      await national(page, lang, "&headroomMap=500");
      const alert = page.getByTestId("headroom-national-could-not-load");
      await expect(alert).toHaveAttribute("role", "alert");
      await expect(alert).toHaveText(failed);
      await national(page, lang, "&headroomMap=slow");
      await expect(page.getByTestId("headroom-national-loading")).toHaveAttribute("aria-busy", "true");
      await release(page);
      await expect(page.getByTestId("headroom-bars")).toBeVisible();
      await expect(page.getByTestId("headroom-national-loading")).toHaveCount(0);
    });

    for (const theme of ["light", "dark"] as const)
      test(`(e) the failed strip and the failed national face have no serious accessibility finding: ${theme}`, async ({
        page,
      }) => {
        await page.addInitScript((t) => localStorage.setItem("pgdt.theme", t), theme);
        await arrive(page, lang, "&headroomMap=500");
        await expect(strip(page).getByRole("alert")).toBeVisible();
        await axe(page, '[data-testid="scope-bar"]');
        await national(page, lang, "&headroomMap=500");
        await expect(page.getByTestId("headroom-national-could-not-load")).toBeVisible();
        await axe(page, '[data-testid="display-region"]');
      });
  });
