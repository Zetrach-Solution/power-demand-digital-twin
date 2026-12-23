import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { nf } from "../src/lib/time";
import { open, show, signInWithOrganisation } from "./helpers";

// The What-if form's units (#1868): before anything is typed, every number field shows its accepted range under it, and the store's round-trip efficiency is
// typed in percent, as every result reports it. A store at 90 runs, its assumptions read 90%, and re-opened from "My scenarios" its field reads 90 again.
// Desktop and phone, English and Japanese; axe finds no violation on the form.

const data = createFixtureData("member");
/** A station the fixture gives a load headroom value, as whatIfSubmitReason.spec.ts picks it. */
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function openTab(page: Page, at: string) {
  await open(page, at);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  await expect(page.getByTestId("whatif-form")).toBeVisible();
}

for (const lang of ["en", "ja"] as const)
  test.describe(`the What-if form states each field's unit and range: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    });
    const rows = SERVED_COPY.headroom![lang]!;
    const accepts = (min: number, max: number, above = false) =>
      rows[above ? "What-if, accepts, above" : "What-if, accepts"]!.replace("{min}", nf(min, lang, 3)).replace(
        "{max}",
        nf(max, lang, 3),
      );
    const at = async () => `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`;

    test("every field shows its range before anything is typed, and the store's efficiency is 100 in percent", async ({
      page,
    }) => {
      await openTab(page, await at());
      const field = (f: string) => page.locator(`[data-testid="whatif-${f}"]`);
      const hintOf = async (f: string) =>
        page.locator(`#${(await field(f).getAttribute("aria-describedby"))!.split(" ")[0]!}`);
      // Added load: its size, and under a flexible connection its non-firm share.
      await expect(await hintOf("size_kw")).toHaveText(accepts(0, 300000));
      await page.getByTestId("whatif-connection").selectOption("flexible");
      await expect(page.getByTestId("whatif-range")).toHaveCount(0);
      await expect(page.getByTestId("whatif-accepts")).toHaveText([accepts(0, 300000), accepts(0, 100, true)]);
      // Added PV.
      await page.getByTestId("whatif-kind").selectOption("add_pv");
      await expect(page.getByTestId("whatif-accepts")).toHaveText([accepts(0, 300000)]);
      // Added storage: the efficiency in percent, under its (%) label.
      await page.getByTestId("whatif-kind").selectOption("add_storage");
      await expect(page.getByTestId("whatif-accepts")).toHaveText([
        accepts(0, 300000),
        accepts(0, 24, true),
        accepts(0, 100, true),
      ]);
      await expect(page.locator('label[for$="-round_trip_efficiency"]')).toHaveText(
        rows["What-if, efficiency, field"]!,
      );
      await expect(field("round_trip_efficiency")).toHaveValue("100");
      await expect(field("round_trip_efficiency")).toHaveAttribute("max", "100");
      await expect(page.getByTestId("whatif-range")).toHaveCount(0);

      const result = await new AxeBuilder({ page })
        .include('[data-testid="whatif-form"]')
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(result.violations).toEqual([]);
    });

    test("a store typed at 90 percent runs, reads 90% in its assumptions, and re-opens at 90", async ({ page }) => {
      const where = await at();
      await openTab(page, where);
      await page.getByTestId("whatif-kind").selectOption("add_storage");
      await page.getByTestId("whatif-power_kw").fill("2000");
      await page.getByTestId("whatif-duration_h").fill("4");
      await page.getByTestId("whatif-round_trip_efficiency").fill("90");
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
      const runId = /[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!;

      const panel = page.getByTestId("whatif-assumptions");
      await expect(page.getByTestId("whatif-hourly")).toBeVisible();
      await expect(async () => {
        if ((await panel.getAttribute("open")) === null) await panel.locator("summary").click();
        await expect(panel).toHaveAttribute("open", "", { timeout: 1_000 });
      }).toPass();
      const efficiency = panel
        .getByTestId("whatif-assumption")
        .filter({ has: page.locator("th", { hasText: rows["What-if, efficiency"]! }) })
        .first();
      await expect(efficiency.locator("td").first()).toContainText(`${nf(90, lang, 0)}%`);

      await openTab(page, where);
      const row = page.getByTestId("whatif-runs").locator(`[data-testid="whatif-run"][data-run="${runId}"]`);
      await row.focus();
      await page.keyboard.press("Enter");
      await expect(page).toHaveURL(new RegExp(`[?&]run=${runId}`));
      await expect(page.getByTestId("whatif-round_trip_efficiency")).toHaveValue("90");
    });
  });
