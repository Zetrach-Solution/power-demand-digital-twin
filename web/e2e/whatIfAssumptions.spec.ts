import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { nf } from "../src/lib/time";
import { open, show } from "./helpers";

// The What-if tab's scenario assumptions (#1643) on the fixture's scenario routes: a member runs a storage project, opens the panel under the hourly
// result, and reads the power, the duration, the dispatch and the weather year as the spec it submitted names them; "Copy as text" puts the same lines on
// the clipboard and says so. English and Japanese; axe finds nothing serious.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function signInWithOrganisation(page: Page) {
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    m.setSignedIn({ account: "Test User", organisation: "fixture-org", signOut: async () => undefined });
  });
}

/** The modifications and the base case of the member's newest run, as the page's own data source holds the spec it submitted. */
async function newestRun(page: Page): Promise<{ modifications: Record<string, unknown>[]; weatherYear: number }> {
  return page.evaluate(async () => {
    const path = "/src/data/index.ts";
    const m = await import(/* @vite-ignore */ path);
    const run = (await m.gridData.listScenarioRuns()).runs[0];
    return { modifications: run?.modifications ?? [], weatherYear: run?.base_case?.weather_year };
  });
}

for (const lang of ["en", "ja"] as const)
  test(`a member reads and copies a storage run's assumptions: ${lang}`, async ({ page, context }) => {
    test.skip(test.info().project.name !== "desktop", "one layout carries the view");
    await context.grantPermissions(["clipboard-read", "clipboard-write"]);
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-kind").selectOption("add_storage");
    await page.getByTestId("whatif-power_kw").fill("2000");
    await page.getByTestId("whatif-duration_h").fill("4");
    await page.getByTestId("whatif-dispatch").selectOption("peak_shave");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const { modifications, weatherYear } = await newestRun(page);
    const spec = modifications[0] as { power_kw: number; duration_h: number; dispatch: string };
    expect(spec).toMatchObject({ type: "add_storage", dispatch: "peak_shave" });

    // The panel opens once the sections around it have drawn, so a click is not lost to their layout shift; each step checks it is still open.
    await expect(page.getByTestId("whatif-hourly")).toBeVisible();
    await expect(page.getByTestId("whatif-download")).toBeVisible();
    const panel = page.getByTestId("whatif-assumptions");
    const openPanel = () =>
      expect(async () => {
        if ((await panel.getAttribute("open")) === null) await panel.locator("summary").click();
        await expect(panel).toHaveAttribute("open", "", { timeout: 1_000 });
      }).toPass();
    await openPanel();
    const value = (label: string) =>
      panel
        .getByTestId("whatif-assumption")
        .filter({ has: page.locator("th", { hasText: label }) })
        .first()
        .locator("td span")
        .first();
    const want: [string, string][] = [
      [rows["What-if, assumptions, power"]!, `${nf(spec.power_kw, lang, 0)} ${rows["What-if, unit, power"]}`],
      [rows["What-if, assumptions, duration"]!, `${nf(spec.duration_h, lang, 2)} ${rows["What-if, unit, hours"]}`],
      [rows["What-if, dispatch"]!, rows["What-if, dispatch, peak shave"]!],
      [rows["What-if, assumptions, weather year"]!, String(weatherYear)],
    ];
    for (const [label, text] of want) await expect(value(label)).toHaveText(text);
    await expect(panel).not.toContainText(/available|fits|recommended|hosting capacity/i);

    await openPanel();
    await page.getByTestId("whatif-assumptions-copy").click();
    await expect(page.getByTestId("whatif-assumptions-copied")).toHaveText(rows["What-if, assumptions, copied"]!);
    const copied = await page.evaluate(() => navigator.clipboard.readText());
    const lines = copied.split("\n");
    await expect(panel.getByTestId("whatif-assumption")).toHaveCount(lines.length);
    for (const [label, text] of want)
      expect(
        lines.some((l) => l.startsWith(`${label}: ${text}`)),
        label,
      ).toBe(true);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
