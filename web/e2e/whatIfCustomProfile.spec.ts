import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { fiscalYearHours } from "../src/regions/whatif/customProfile";
import { open, show } from "./helpers";

// A member's own hourly load profile (#1930): a fresh What-if form takes a CSV for an added load's custom profile, reads it against the base case's
// fiscal-year hours before Run, names a file's problems under the input and blocks Run, and runs a file read whole. English and Japanese.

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

const csv = (name: string, rows: number[], header = "load_kw") => ({
  name,
  mimeType: "text/csv",
  buffer: Buffer.from(`${header}\r\n${rows.join("\r\n")}\r\n`),
});

for (const lang of ["en", "ja"] as const)
  test.describe(`a custom load profile from the member's file: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name !== "desktop", "the form's one layout of a file input; desktop");
    });
    const rows = SERVED_COPY.headroom![lang]!;

    test("a whole year's file is read, named with its peak hour, and runs with its hours", async ({ page }, info) => {
      const hours = fiscalYearHours((await data.getScenarioBaseCase()).weather_year);
      await openTab(page, lang);
      await page.getByTestId("whatif-size_kw").fill("5000");
      await page.getByTestId("whatif-profile").selectOption("custom");
      await expect(page.getByLabel(rows["What-if, profile, file"]!)).toBeVisible();
      await expect(page.getByTestId("whatif-profile-hint")).toContainText(
        new Intl.NumberFormat(lang === "ja" ? "ja-JP" : "en-GB").format(hours),
      );
      // A file is needed before Run runs.
      await expect(page.getByTestId("whatif-submit-reason")).toContainText(rows["What-if, profile, file"]!);
      const shape: number[] = Array.from({ length: hours }, (_, h) => (h % 24 >= 9 && h % 24 < 18 ? 2 : 1));
      shape[1000] = 3;
      await page.getByTestId("whatif-profile-file").setInputFiles(csv("site.csv", shape));
      const status = page.getByTestId("whatif-profile-status");
      await expect(status).toContainText("site.csv");
      await expect(page.getByTestId("whatif-profile-problems")).toHaveCount(0);
      await expect(page.getByTestId("whatif-submit-reason")).toHaveCount(0);
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
      const [sent] = await newestRun(page);
      expect(sent).toMatchObject({ type: "add_load", profile: "custom", size_kw: 5000 });
      expect(sent!["shape_kw"]).toEqual(shape);
      const png = info.outputPath(`custom-profile-${lang}.png`);
      await page.getByTestId("whatif-form").screenshot({ path: png });
      await info.attach(`custom-profile-${lang}.png`, { path: png, contentType: "image/png" });
    });

    test("a short file lists the count rule under the input, blocks Run, and a try moves the focus to the input", async ({
      page,
    }, info) => {
      const hours = fiscalYearHours((await data.getScenarioBaseCase()).weather_year);
      await openTab(page, lang);
      await page.getByTestId("whatif-size_kw").fill("5000");
      await page.getByTestId("whatif-profile").selectOption("custom");
      const input = page.getByTestId("whatif-profile-file");
      await input.setInputFiles(csv("short.csv", new Array<number>(hours - 24).fill(1)));
      const problems = page.getByTestId("whatif-profile-problems");
      await expect(problems).toHaveAttribute("role", "alert");
      await expect(problems.locator("li")).toHaveCount(1);
      await expect(problems.locator("li")).toHaveAttribute("data-rule", "count");
      const id = await problems.getAttribute("id");
      await expect(input).toHaveAttribute("aria-describedby", new RegExp(`(^| )${id}( |$)`));
      await expect(page.getByTestId("whatif-submit")).toHaveAttribute("aria-disabled", "true");
      await page.getByTestId("whatif-submit").focus();
      await page.keyboard.press("Enter");
      await expect(input).toBeFocused();
      await expect(input).toHaveAttribute("aria-invalid", "true");
      expect(page.url()).not.toContain("run=");
      const png = info.outputPath(`custom-profile-short-${lang}.png`);
      await page.getByTestId("whatif-form").screenshot({ path: png });
      await info.attach(`custom-profile-short-${lang}.png`, { path: png, contentType: "image/png" });
    });
  });
