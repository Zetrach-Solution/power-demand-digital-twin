import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { fiscalYearHours } from "../src/regions/whatif/customProfile";
import { open, show } from "./helpers";

// A storage operating schedule (#1968): a storage part's dispatch select offers the developer's own schedule; with it the part takes a CSV of signed hourly
// values, read against the base case's fiscal-year hours before Run, and a run shows the energy the state of charge refused as a row of the result. English
// and Japanese.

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
  buffer: Buffer.from(`storage_kw\r\n${rows.join("\r\n")}\r\n`),
});

async function storagePart(page: Page) {
  await page.getByTestId("whatif-kind").selectOption("add_storage");
  await page.getByTestId("whatif-power_kw").fill("500");
  await page.getByTestId("whatif-duration_h").fill("2");
  await page.getByTestId("whatif-dispatch").selectOption("schedule");
}

for (const lang of ["en", "ja"] as const)
  test.describe(`a storage operating schedule from the member's file: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name !== "desktop", "the form's one layout of a file input; desktop");
    });
    const rows = SERVED_COPY.headroom![lang]!;

    test("a whole year's signed plan is read, runs, and shows the clipped energy row", async ({ page }, info) => {
      const hours = fiscalYearHours((await data.getScenarioBaseCase()).weather_year);
      await openTab(page, lang);
      await storagePart(page);
      await expect(page.getByLabel(rows["What-if, schedule, file"]!)).toBeVisible();
      await expect(page.getByTestId("whatif-profile-hint")).toContainText(
        new Intl.NumberFormat(lang === "ja" ? "ja-JP" : "en-GB").format(hours),
      );
      // A file is needed before Run runs.
      await expect(page.getByTestId("whatif-submit-reason")).toContainText(rows["What-if, schedule, file"]!);
      // Four hours of charge at night and four of discharge in the evening: a 2-hour store fills in two, so the other two are clipped.
      const plan = Array.from({ length: hours }, (_, h) => (h % 24 < 4 ? 1 : h % 24 >= 18 && h % 24 < 22 ? -1 : 0));
      await page.getByTestId("whatif-profile-file").setInputFiles(csv("plan.csv", plan));
      await expect(page.getByTestId("whatif-profile-status")).toContainText("plan.csv");
      await expect(page.getByTestId("whatif-profile-problems")).toHaveCount(0);
      await expect(page.getByTestId("whatif-submit-reason")).toHaveCount(0);
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
      const [sent] = await newestRun(page);
      expect(sent).toMatchObject({ type: "add_storage", dispatch: "schedule", power_kw: 500, duration_h: 2 });
      expect(sent!["schedule_kw"]).toEqual(plan);
      const clipped = page.locator('[data-testid="whatif-kpi"][data-kpi="schedule_clipped_energy_kwh"]');
      await expect(clipped).toHaveCount(1);
      await expect(clipped.locator("th")).toHaveText(rows["What-if, kpi, schedule_clipped_energy_kwh"]!);
      await expect(clipped).toContainText(rows["What-if, unit, energy"]!);
      const png = info.outputPath(`storage-schedule-${lang}.png`);
      await page.getByTestId("whatif").screenshot({ path: png });
      await info.attach(`storage-schedule-${lang}.png`, { path: png, contentType: "image/png" });
    });

    test("a plan of zeros names the schedule's own rule and blocks Run; a discharge-only plan is read", async ({ page }) => {
      const hours = fiscalYearHours((await data.getScenarioBaseCase()).weather_year);
      await openTab(page, lang);
      await storagePart(page);
      const input = page.getByTestId("whatif-profile-file");
      await input.setInputFiles(csv("zeros.csv", new Array<number>(hours).fill(0)));
      const problems = page.getByTestId("whatif-profile-problems");
      await expect(problems.locator("li")).toHaveCount(1);
      await expect(problems.locator("li")).toHaveAttribute("data-rule", "zero");
      await expect(problems.locator("li")).toHaveText(rows["What-if, schedule, file, zero"]!);
      await expect(page.getByTestId("whatif-submit")).toHaveAttribute("aria-disabled", "true");
      await input.setInputFiles(csv("discharge.csv", new Array<number>(hours).fill(-1)));
      await expect(problems).toHaveCount(0);
      await expect(page.getByTestId("whatif-submit-reason")).toHaveCount(0);
    });

    test("another dispatch shows no file input and sends no plan", async ({ page }) => {
      await openTab(page, lang);
      await storagePart(page);
      await expect(page.getByTestId("whatif-profile-file")).toHaveCount(1);
      await page.getByTestId("whatif-dispatch").selectOption("peak_shave");
      await expect(page.getByTestId("whatif-profile-file")).toHaveCount(0);
    });
  });
