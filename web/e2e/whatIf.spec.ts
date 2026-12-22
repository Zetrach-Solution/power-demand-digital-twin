import { readFileSync } from "node:fs";
import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The headroom page's What-if tab (#1440) on the fixture's scenario routes: a member whose token names one organisation submits a flat added load at a station, the run
// reaches succeeded, the tab shows base, scenario and change beside the station's load headroom, and the result downloads as CSV and GeoJSON. Desktop and phone, English and
// Japanese; axe finds nothing serious.

const data = createFixtureData("member");
/** A station the fixture gives a load headroom value, so the value is drawn beside the result. */
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

/** Puts a signed-in account with one organisation into the page's session, as a finished login does (header-signin.spec.ts does the same without one). */
async function signInWithOrganisation(page: Page) {
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    m.setSignedIn({ account: "Test User", organisation: "fixture-org", signOut: async () => undefined });
  });
}

for (const lang of ["en", "ja"] as const)
  test(`a member runs a flat added load and reads base, scenario and change beside the load headroom: ${lang}`, async ({
    page,
  }) => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    // No organisation, no tab.
    await expect(page.getByTestId("inspector-tab-whatif")).toHaveCount(0);
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await expect(page.getByTestId("inspector-body")).toHaveAttribute("data-tab", "whatif");
    await expect(page.getByTestId("whatif")).toContainText(rows["What-if, heading"]!);

    // Out of range says the API's range and cannot be submitted.
    await page.getByTestId("whatif-size_kw").fill("-1");
    await expect(page.getByTestId("whatif-range")).toBeVisible();
    await expect(page.getByTestId("whatif-submit")).toBeDisabled();

    await page.getByTestId("whatif-size_kw").fill("5000");
    await expect(page.getByTestId("whatif-profile")).toHaveValue("flat");
    await page.getByTestId("whatif-submit").click();
    await expect(page).toHaveURL(/[?&]run=[0-9a-f-]{36}/);
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    await expect(page.getByTestId("whatif-status")).toHaveText(rows["What-if, status, succeeded"]!);

    const overload = page.locator('[data-testid="whatif-kpi"][data-kpi="overload_hours"]');
    await expect(overload).toContainText(rows["What-if, kpi, overload_hours"]!);
    for (const cell of ["whatif-base", "whatif-scenario", "whatif-change"])
      await expect(overload.getByTestId(cell)).toContainText(rows["What-if, unit, hours"]!);
    // A KPI with no base is the scenario's value alone.
    const added = page.locator('[data-testid="whatif-kpi"][data-kpi="added_energy_kwh"]');
    await expect(added.getByTestId("whatif-scenario")).toContainText(rows["What-if, unit, energy"]!);
    await expect(added.getByTestId("whatif-base")).toHaveText("");

    const side = page.locator('[data-testid="whatif-headroom-side"][data-kind="load"]');
    await expect(side).toContainText(rows["What-if, headroom, added demand"]!);
    await expect(side).toContainText("MW");
    await expect(page.locator('[data-testid="whatif-headroom-side"]')).toHaveCount(1); // added load reads the load side only
    await expect(page.getByTestId("whatif-refused")).toHaveCount(0);

    // The same project again is the same run, said as such and not as an error.
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-already-run")).toHaveText(rows["What-if, already run"]!);
    await expect(page.getByTestId("whatif-refused")).toHaveCount(0);

    // The result is taken away as a file (#1467): the name the data side gives it, and its first header line, the data date from that name.
    const [csv] = await Promise.all([page.waitForEvent("download"), page.getByTestId("whatif-download-csv").click()]);
    const named = /^pddt_whatif_[A-Za-z0-9_-]+_(\d{4}-\d{2}-\d{2})_[0-9a-f]{8}\.csv$/.exec(csv.suggestedFilename());
    expect(named, csv.suggestedFilename()).not.toBeNull();
    const first = readFileSync((await csv.path())!, "utf-8")
      .replace(String.fromCharCode(0xfeff), "")
      .split("\r\n")[0];
    expect(first).toBe(`# ${rows["What-if, file, title"]!.replace("{built}", named![1]!)}`);
    const [geo] = await Promise.all([
      page.waitForEvent("download"),
      page.getByTestId("whatif-download-geojson").click(),
    ]);
    expect(geo.suggestedFilename()).toBe(csv.suggestedFilename().replace(/\.csv$/, ".geojson"));
    expect(JSON.parse(readFileSync((await geo.path())!, "utf-8")).features.length).toBeGreaterThan(0);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });

// A run is found again without its address (#1478): a reload without ?run= lists the member's runs, and a row re-opens the run's compare view.
for (const lang of ["en", "ja"] as const)
  test(`a member's run is listed under my scenarios after a reload and a row re-opens it: ${lang}`, async ({
    page,
  }) => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    const at = `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`;
    await open(page, at);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill("4000");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    const runId = /[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!;

    // The address no longer names the run: the list does.
    await open(page, at);
    expect(page.url()).not.toContain("run=");
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await expect(page.getByTestId("whatif-status")).toHaveCount(0);
    const mine = page.getByTestId("whatif-runs");
    await expect(mine).toContainText(rows["What-if, my scenarios"]!);
    const row = mine.locator(`[data-testid="whatif-run"][data-run="${runId}"]`);
    await expect(row).toHaveAttribute("data-status", "succeeded");
    await expect(row).toContainText(rows["What-if, kind, demand"]!);
    await row.focus();
    await page.keyboard.press("Enter");
    await expect(page).toHaveURL(new RegExp(`[?&]run=${runId}`));
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    await expect(page.locator('[data-testid="whatif-kpi"][data-kpi="overload_hours"]')).toBeVisible();

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });

// A scenario comparison (#1488): two succeeded runs at one station, ticked under my scenarios, side by side with their difference beside the headroom; a reload
// resumes the view through ?compare=, and ending it drops the parameter.
for (const lang of ["en", "ja"] as const)
  test(`a member ticks two of their runs at one station and reads both and the difference: ${lang}`, async ({
    page,
  }) => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    const ids: string[] = [];
    for (const size of ["2000", "4000"]) {
      await page.getByTestId("whatif-size_kw").fill(size);
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
      ids.push(/[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!);
    }
    const mine = page.getByTestId("whatif-runs");
    for (const id of ids) {
      const tick = mine.locator(`[data-testid="whatif-run-select"][data-run="${id}"]`);
      await expect(tick).toHaveAccessibleName(new RegExp(rows["What-if, compare, select"]!));
      await tick.focus();
      await page.keyboard.press("Space");
    }
    await expect(page).toHaveURL(new RegExp(`[?&]compare=${ids[1]}`));
    const view = page.getByTestId("whatif-compare-runs");
    await expect(view).toContainText(rows["What-if, compare"]!);
    await expect(view.getByTestId("whatif-share")).toHaveCount(2);
    await expect(view).toContainText(rows["What-if, compare, difference"]!);
    const overload = view.locator('[data-testid="whatif-runs-kpi"][data-kpi="overload_hours"]');
    for (const cell of ["whatif-base", "whatif-first", "whatif-second", "whatif-difference"])
      await expect(overload.getByTestId(cell)).toContainText(rows["What-if, unit, hours"]!);

    // A reload resumes the view; ending it drops ?compare= and leaves the runs.
    await page.reload();
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await expect(page.getByTestId("whatif-compare-runs")).toBeVisible({ timeout: 30_000 });
    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
    await page.getByTestId("whatif-compare-end").focus();
    await page.keyboard.press("Enter");
    await expect(page.getByTestId("whatif-compare-runs")).toHaveCount(0);
    expect(page.url()).not.toContain("compare=");
  });

// Ending a comparison unmounts the button that had focus: focus returns to the second run's tick, never to the page body (WCAG 2.4.3), as it does when the
// view was resumed by a reload on ?compare= and nothing in this page's life invoked it.
for (const lang of ["en", "ja"] as const)
  test(`ending a comparison returns focus to the second run's tick: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    const ids: string[] = [];
    for (const size of ["2000", "4000"]) {
      await page.getByTestId("whatif-size_kw").fill(size);
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
      ids.push(/[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!);
    }
    const tick = (id: string) =>
      page.getByTestId("whatif-runs").locator(`[data-testid="whatif-run-select"][data-run="${id}"]`);
    const tickBoth = async () => {
      for (const id of ids) {
        await tick(id).focus();
        await page.keyboard.press("Space");
      }
      await expect(page.getByTestId("whatif-compare-runs")).toBeVisible({ timeout: 30_000 });
    };
    const end = async () => {
      await page.getByTestId("whatif-compare-end").focus();
      await page.keyboard.press("Enter");
      await expect(page.getByTestId("whatif-compare-runs")).toHaveCount(0);
      await expect(tick(ids[1]!)).toBeFocused();
    };
    await tickBoth();
    await end();

    // A reload resumes the view on ?compare=: ending it focuses the same tick.
    await tickBoth();
    await page.reload();
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await expect(page.getByTestId("whatif-compare-runs")).toBeVisible({ timeout: 30_000 });
    await end();
  });

// A combined project (#1493): added PV and then storage at one station, run as one scenario in the order entered. The result shows the scenario's KPIs and one block
// per part with that part's own KPIs; each part's share is shown on the headroom sides its kind bears on.
for (const lang of ["en", "ja"] as const)
  test(`a member runs added PV then storage at one station and reads the scenario and each part's own rows: ${lang}`, async ({
    page,
  }) => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await expect(page.getByTestId("whatif-form")).toContainText(rows["What-if, order"]!);

    const part = (i: number) => page.locator(`[data-testid="whatif-part"][data-position="${i}"]`);
    await part(0).getByTestId("whatif-kind").selectOption("add_pv");
    await part(0).getByTestId("whatif-size_kw").fill("3000");
    await page.getByTestId("whatif-add-part").click();
    await part(1).getByTestId("whatif-kind").selectOption("add_storage");
    await part(1).getByTestId("whatif-power_kw").fill("-1");
    await part(1).getByTestId("whatif-duration_h").fill("2");
    // A part out of range blocks the run, as a single project's does.
    await expect(page.getByTestId("whatif-submit")).toBeDisabled();
    await part(1).getByTestId("whatif-power_kw").fill("1000");
    await page.getByTestId("whatif-submit").click();
    await expect(page).toHaveURL(/[?&]run=[0-9a-f-]{36}/);
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    // The scenario's own KPIs, base against scenario.
    const reverse = page.locator('[data-testid="whatif-kpi"][data-kpi="reverse_flow_hours"]');
    await expect(reverse.getByTestId("whatif-base")).toContainText(rows["What-if, unit, hours"]!);
    // One block per part, in the order entered, each with its own KPIs.
    const parts = page.getByTestId("whatif-part-result");
    await expect(parts).toHaveCount(2);
    await expect(parts.nth(0)).toHaveAttribute("data-type", "add_pv");
    await expect(parts.nth(0)).toContainText(rows["What-if, kind, pv"]!);
    const own = (i: number, kpi: string) => parts.nth(i).locator(`[data-testid="whatif-part-kpi"][data-kpi="${kpi}"]`);
    await expect(own(0, "added_energy_kwh")).toContainText(rows["What-if, unit, energy"]!);
    await expect(parts.nth(1)).toHaveAttribute("data-type", "add_storage");
    await expect(own(1, "charged_energy_kwh")).toContainText(rows["What-if, unit, energy"]!);
    // PV bears on the reverse side, storage on both: three shares, each under its part's row.
    await expect(page.getByTestId("whatif-headroom").getByTestId("whatif-share")).toHaveCount(3);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
