import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { fiscalYearHours } from "../src/regions/whatif/customProfile";
import { open, show } from "./helpers";

// Arbitrage dispatch (#2048): a storage part's dispatch select offers trading on the member's own price curve; with it the part takes a CSV of hourly prices
// in yen per kWh, a price below zero allowed, read against the base case's fiscal-year hours before Run, and a run shows the revenue, the revenue with no
// margin, the revenue the margin takes away and the hours it cut the plan as rows of the result. English and Japanese.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function openTab(page: Page, lang: "en" | "ja") {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    m.setSignedIn({ account: "Test User", organisation: "fixture-org", signOut: async () => undefined });
  });
  await page.getByTestId("inspector-tab-whatif").click();
  await expect(page.getByTestId("whatif-form")).toBeVisible();
}

/** The modifications of the member's newest run, as the page's own data source holds the spec it submitted. */
async function newestRun(page: Page): Promise<Record<string, unknown>[]> {
  return page.evaluate(async () => {
    const path = "/src/data/index.ts";
    const m = await import(/* @vite-ignore */ path);
    return (await m.gridData.listScenarioRuns()).runs[0]?.modifications ?? [];
  });
}

const csv = (name: string, rows: number[]) => ({
  name,
  mimeType: "text/csv",
  buffer: Buffer.from(`yen_per_kwh\r\n${rows.join("\r\n")}\r\n`),
});

const REVENUE = [
  ["arbitrage_revenue_yen", "What-if, unit, yen"],
  ["arbitrage_revenue_unconstrained_yen", "What-if, unit, yen"],
  ["arbitrage_revenue_lost_to_margin_yen", "What-if, unit, yen"],
  ["arbitrage_hours_limited", "What-if, unit, hours"],
] as const;

for (const lang of ["en", "ja"] as const)
  test.describe(`arbitrage on the member's own price curve: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name !== "desktop", "the form's one layout of a file input; desktop");
    });
    const rows = SERVED_COPY.headroom![lang]!;

    test("a whole year's curve is read, runs, and shows the four revenue rows", async ({ page }, info) => {
      const hours = fiscalYearHours((await data.getScenarioBaseCase()).weather_year);
      await openTab(page, lang);
      await page.getByTestId("whatif-kind").selectOption("add_storage");
      await page.getByTestId("whatif-power_kw").fill("500");
      await page.getByTestId("whatif-duration_h").fill("2");
      await page.getByTestId("whatif-dispatch").selectOption("arbitrage");
      await expect(page.getByLabel(rows["What-if, price, file"]!)).toBeVisible();
      // No file is needed (#2102): with none chosen the control says the store trades its area's JEPX price, and nothing blocks Run.
      await expect(page.getByTestId("whatif-price-default")).toHaveText(rows["What-if, price, default"]!);
      await expect(page.getByTestId("whatif-submit-reason")).toHaveCount(0);
      // Cheap, below zero, in the small hours and dear in the evening, every day.
      const curve = Array.from({ length: hours }, (_, h) =>
        h % 24 < 2 ? -1.5 : h % 24 === 18 || h % 24 === 19 ? 32 : 12,
      );
      await page.getByTestId("whatif-profile-file").setInputFiles(csv("prices.csv", curve));
      await expect(page.getByTestId("whatif-profile-status")).toContainText("prices.csv");
      await expect(page.getByTestId("whatif-profile-problems")).toHaveCount(0);
      await expect(page.getByTestId("whatif-price-default")).toHaveCount(0);
      await expect(page.getByTestId("whatif-submit-reason")).toHaveCount(0);
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
      const [sent] = await newestRun(page);
      expect(sent).toMatchObject({ type: "add_storage", dispatch: "arbitrage", power_kw: 500, duration_h: 2 });
      expect(sent!["price_yen_per_kwh"]).toEqual(curve);
      for (const [kpi, unit] of REVENUE) {
        const row = page.locator(`[data-testid="whatif-kpi"][data-kpi="${kpi}"]`);
        await expect(row).toHaveCount(1);
        await expect(row.locator("th")).toHaveText(rows[`What-if, kpi, ${kpi}`]!);
        await expect(row).toContainText(rows[unit]!);
      }
      await expect(page.getByTestId("whatif-assumptions")).toContainText(rows["What-if, price, own"]!);
      const png = info.outputPath(`arbitrage-${lang}.png`);
      await page.getByTestId("whatif").screenshot({ path: png });
      await info.attach(`arbitrage-${lang}.png`, { path: png, contentType: "image/png" });
    });

    test("another dispatch shows no price file input", async ({ page }) => {
      await openTab(page, lang);
      await page.getByTestId("whatif-kind").selectOption("add_storage");
      await page.getByTestId("whatif-dispatch").selectOption("arbitrage");
      await expect(page.getByTestId("whatif-profile-file")).toHaveCount(1);
      await page.getByTestId("whatif-dispatch").selectOption("peak_shave");
      await expect(page.getByTestId("whatif-profile-file")).toHaveCount(0);
    });
  });
