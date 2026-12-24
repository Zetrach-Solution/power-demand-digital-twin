import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The What-if result's headroom side (#2006): a substation's headroom that failed to load is an alert, never "no value", on screen and in the comparison that the
// printed page reads; a failure the reload clears shows the value; only a settled 404 reads as no value. The failure is played by ?stationHeadroom=.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}
// headroom.spec's z1s unit: no load value, a settled 404.
const NO_LOAD = "AREA_B/S01";

async function signInWithOrganisation(page: Page) {
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    m.setSignedIn({ account: "Test User", organisation: "fixture-org", signOut: async () => undefined });
  });
}

/** Opens the What-if tab at a station and runs an added load, to succeeded. */
async function run(page: Page, lang: string, key: string, played = "", size = "1000") {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(key)}${played}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  await page.getByTestId("whatif-size_kw").fill(size);
  await page.getByTestId("whatif-submit").click();
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
}

const loadSide = (page: Page) => page.locator('[data-testid="whatif-headroom-side"][data-kind="load"]');

for (const lang of ["en", "ja"] as const)
  test.describe(`What-if headroom states: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    });
    const failed = SERVED_COPY.shell![lang]!["Panel, details could not load"]!;
    const none = SERVED_COPY.headroom![lang]!["What-if, headroom, none"]!;

    test("(a) a failed headroom call is an alert, never no value", async ({ page }, info) => {
      await run(page, lang, await stationWithLoad(), "&stationHeadroom=500");
      const side = loadSide(page);
      await expect(side.getByRole("alert")).toHaveText(failed);
      await expect(side).not.toContainText(none);
      await expect(side).not.toContainText("MW");
      await expect(side.getByTestId("whatif-share")).toHaveCount(0);
      const png = info.outputPath(`headroom-error-${lang}.png`);
      await page.getByTestId("whatif-headroom").screenshot({ path: png });
      await info.attach(`headroom-error-${lang}.png`, { path: png, contentType: "image/png" });
    });

    test("(b) a failure the reload clears shows the value after the reload", async ({ page }) => {
      await run(page, lang, await stationWithLoad(), "&stationHeadroom=500-once");
      await expect(loadSide(page).getByRole("alert")).toHaveText(failed);
      await page.reload();
      await expect(loadSide(page)).toContainText("MW", { timeout: 30_000 });
      await expect(loadSide(page).getByRole("alert")).toHaveCount(0);
    });

    test("(c) a settled no-value still reads as none, with no alert", async ({ page }) => {
      await run(page, lang, NO_LOAD);
      await expect(loadSide(page)).toContainText(none);
      await expect(loadSide(page).getByRole("alert")).toHaveCount(0);
    });

    test("(d) the comparison of two runs shows the same alert", async ({ page }) => {
      await open(
        page,
        `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}&stationHeadroom=500`,
      );
      await show(page, "display");
      await signInWithOrganisation(page);
      await page.getByTestId("inspector-tab-whatif").click();
      const ids: string[] = [];
      for (const size of ["2000", "4000"]) {
        await page.getByTestId("whatif-size_kw").fill(size);
        await page.getByTestId("whatif-submit").click();
        await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", {
          timeout: 30_000,
        });
        ids.push(/[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!);
      }
      for (const id of ids) {
        await page.locator(`[data-testid="whatif-run-select"][data-run="${id}"]`).focus();
        await page.keyboard.press("Space");
      }
      const view = page.getByTestId("whatif-compare-runs");
      await expect(view.getByTestId("whatif-runs-kpi").first()).toBeVisible({ timeout: 30_000 });
      const side = view.locator('[data-testid="whatif-headroom-side"][data-kind="load"]');
      await expect(side.getByRole("alert")).toHaveText(failed);
      await expect(side).not.toContainText(none);
      // The printed page says the same, never "no value".
      const report = page.getByTestId("whatif-compare-report-headroom");
      await expect(report).toContainText(failed);
      await expect(report).not.toContainText(none);
    });

    for (const theme of ["light", "dark"] as const)
      test(`(e) axe finds nothing serious in the failed state: ${theme}`, async ({ page }) => {
        await page.emulateMedia({ colorScheme: theme });
        await run(page, lang, await stationWithLoad(), "&stationHeadroom=500");
        await expect(loadSide(page).getByRole("alert")).toBeVisible();
        const result = await new AxeBuilder({ page })
          .include('[data-testid="whatif-headroom"]')
          .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
          .analyze();
        expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
      });
  });
