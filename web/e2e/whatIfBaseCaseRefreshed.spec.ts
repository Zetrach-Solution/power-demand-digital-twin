import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { longDate } from "../src/lib/time";
import { open, show, signInWithOrganisation } from "./helpers";

// A run screened on an earlier build (#1742) on the fixture's scenario routes: a member runs a project, then a newer build is sealed (the development
// switch ?scenarioBase=refreshed marks the runs stored before the page load as screened on an earlier one) and they re-open the run from "My scenarios".
// It says so above its result and in its printed report, its hourly view adds no year, and Run screens the project anew rather than answering the earlier
// run; the new run says nothing of the kind. English and Japanese, desktop and phone; axe finds nothing serious.

const data = createFixtureData("member");
/** A station the fixture gives a load headroom value, as whatIf.spec.ts picks it. */
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}
/** The fixture's dates of the earlier build and of the served one (BUILDS in src/data/fixture.ts, getBuild's builtAt). */
const SCREENED_ON = "2026-09-15";
const BUILT_ON = "2026-10-20";
/** A4 at the CSS pixel's 96 per inch. */
const A4 = { width: 794, height: 1123 };

async function openTab(page: Page) {
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
}

const runOf = (page: Page) => /[?&]run=([0-9a-f-]{36})/.exec(page.url())?.[1];

for (const lang of ["en", "ja"] as const)
  test(`a run on an earlier build says so, adds no year and is screened anew by Run: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    const line = rows["What-if, base case refreshed"]!.replace("{screened}", longDate(SCREENED_ON, lang)).replace(
      "{built}",
      longDate(BUILT_ON, lang),
    );
    const at = `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`;
    await open(page, at);
    await openTab(page);
    await page.getByTestId("whatif-size_kw").fill("1000");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    const first = runOf(page)!;
    await expect(page.getByTestId("whatif-base-refreshed")).toHaveCount(0);

    // A newer build is sealed; the member comes back and re-opens the run.
    await open(page, `${at}&scenarioBase=refreshed`);
    await openTab(page);
    await page.locator(`[data-testid="whatif-run"][data-run="${first}"]`).click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    const refreshed = page.getByTestId("whatif-base-refreshed");
    await expect(refreshed).toHaveText(line);
    await expect(refreshed).toHaveAttribute("role", "status");
    await expect(page.getByTestId("whatif-hourly-different")).toHaveText(rows["What-if, hourly, different base case"]!);
    await expect(page.getByTestId("whatif-hourly-duration-table")).toHaveCount(0); // no year with the project
    const axe = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(axe.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);

    // Run screens the parts in the form on the current build: a new run, not the earlier one, and it says nothing of a refresh.
    await page.getByTestId("whatif-submit").click();
    await expect.poll(() => runOf(page)).not.toBe(first);
    await expect(page.getByTestId("whatif-already-run")).toHaveCount(0);
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    await expect(page.getByTestId("whatif-base-refreshed")).toHaveCount(0);
    await expect(page.getByTestId("whatif-hourly-different")).toHaveCount(0);

    if (info.project.name !== "desktop") return; // the print is one layout; desktop carries it
    // The earlier run, re-opened, prints the same line under its report's header; the new one prints none.
    await expect(page.getByTestId("whatif-report-print")).toBeVisible();
    await expect(page.getByTestId("whatif-report-refreshed")).toHaveCount(0);
    await page.locator(`[data-testid="whatif-run"][data-run="${first}"]`).click();
    await expect(page.getByTestId("whatif-base-refreshed")).toHaveText(line);
    await expect(page.getByTestId("whatif-report-print")).toBeVisible();
    await page.setViewportSize(A4);
    await page.emulateMedia({ media: "print" });
    await expect(page.getByTestId("whatif-report-refreshed")).toHaveText(line);
  });
