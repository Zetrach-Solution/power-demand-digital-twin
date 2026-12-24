import { readFileSync } from "node:fs";
import type { Locator } from "@playwright/test";
import { expect, test, type Page } from "./base";
import { JAPANESE_NAME, createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import type { ScenarioScreenKpi } from "../src/data/types";
import { open, openKey, show, signInWithOrganisation } from "./helpers";

// Multi-site screening (#1940) on the fixture's scenario routes: a member adds two substations to the inspector's under "Also screen at", runs one project at
// the three, and reads "Substations screened" in the order the route serves, counted substations first and the one not counted last with its reason. A new
// order reads the route again; a row opens its substation's What-if tab on the same ?run=, its hourly view there, and keeps focus. The expected order is
// the fixture's own route's, never computed here. English and Japanese, desktop.

const data = createFixtureData("member");
const SIZE = 2000;

/** The inspector's station (one with a load headroom value), a second counted one, and one not counted. */
async function stations(): Promise<[string, string, string]> {
  const units = (await data.getBundle()).units;
  let first: string | undefined;
  for (const u of units) if (u.rankingEligible && (await data.getHeadroom(u.key, "load"))) first ??= u.key;
  const second = units.find((u) => u.rankingEligible && u.key !== first)!.key;
  const third = units.find((u) => !u.rankingEligible)!.key;
  return [first!, second, third];
}

/** The stations of the same project's run, in the fixture route's order by `order`. */
async function served(keys: string[], order: ScenarioScreenKpi): Promise<string[]> {
  const base_case = await data.getScenarioBaseCase();
  const modifications = keys.map((station_id) => ({
    type: "add_load" as const,
    station_id,
    size_kw: SIZE,
    profile: "flat" as const,
    connection: "firm" as const,
  }));
  const { run_id } = await data.submitScenario({ base_case, modifications });
  for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
  return (await data.getScenarioStations(run_id, order)).stations.map((s) => s.station_id);
}

const rowKeys = (page: Page) =>
  page.getByTestId("whatif-screened-row").evaluateAll((rows) => rows.map((r) => r.getAttribute("data-key")));

for (const lang of ["en", "ja"] as const) {
  test(`one project screened at three substations, served counted first, reordered and opened by row: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "one layout carries the table; desktop");
    const rows = SERVED_COPY.headroom![lang]!;
    const [first, second, third] = await stations();
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(first)}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();

    for (const key of [second, third]) {
      await page.getByTestId("whatif-sites-search").fill(key);
      await page.locator(`[data-testid="whatif-sites-hit"][data-key="${key}"]`).click();
      await expect(page.getByTestId("whatif-sites-search")).toBeFocused();
    }
    await expect(page.getByTestId("whatif-site")).toHaveCount(2);
    await page.getByTestId("whatif-size_kw").fill(String(SIZE));
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    const run = /[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!;

    const table = page.getByTestId("whatif-screened");
    await expect(table.getByRole("heading")).toHaveText(rows["What-if, sites, table"]!);
    await expect(page.getByTestId("whatif-screened-row")).toHaveCount(3);
    expect(await rowKeys(page)).toEqual(await served([first, second, third], "overload_hours"));
    const last = page.getByTestId("whatif-screened-row").last();
    await expect(last).toHaveAttribute("data-key", third);
    await expect(last).toHaveAttribute("data-counted", "false");
    await expect(page.getByTestId("whatif-screened-scope")).toBeVisible();
    await expect(page.getByTestId("whatif-screened-caveat")).toHaveText(rows["What-if, sites, caveat"]!);
    await expect(table).not.toContainText(/\b(fits|suitable|best|recommended|candidate|passes)\b/i);
    // The table sits above the result at the station shown.
    const above = await page
      .getByTestId("whatif")
      .evaluate((tab) =>
        Boolean(
          tab
            .querySelector('[data-testid="whatif-screened"]')!
            .compareDocumentPosition(tab.querySelector('[data-testid="whatif-compare"]')!) & 4,
        ),
      );
    expect(above).toBe(true);

    // On the map (#1989): the three are ringed alike, counted or not, with the key's own row while the table is open.
    const region = page.getByTestId("map-region");
    const marks = SERVED_COPY["workbench-controls"]![lang]!;
    await expect(region).toHaveAttribute("data-screened", "3");
    await openKey(page);
    await expect(page.getByTestId("legend-screened-short")).toHaveText(marks["Legend mark, screened, short"]!);
    await page.getByTestId("legend-all-symbols").click();
    await expect(page.getByTestId("legend-screened")).toHaveText(marks["Legend mark, screened"]!);
    // Show on map fits the view to them, and keeps focus.
    const showOnMap = page.getByTestId("whatif-screened-show");
    await expect(showOnMap).toHaveText(rows["What-if, sites, show on map"]!);
    await expect(showOnMap).toHaveAccessibleName(rows["What-if, sites, show on map, name"]!.replace("{n}", "3"));
    const zoom = () => page.getByTestId("map").evaluate((e) => (e as HTMLElement).dataset.zoom ?? "");
    const before = await zoom();
    await showOnMap.focus();
    await page.keyboard.press("Enter");
    await expect.poll(zoom, { timeout: 15_000 }).not.toBe(before);
    await expect(showOnMap).toBeFocused();
    const png0 = info.outputPath(`sites-map-${lang}.png`);
    await region.screenshot({ path: png0 });
    await info.attach(`sites-map-${lang}.png`, { path: png0, contentType: "image/png" });

    await page.getByTestId("whatif-screened-order").selectOption("reverse_flow_hours");
    await expect.poll(() => rowKeys(page)).toEqual(await served([first, second, third], "reverse_flow_hours"));

    // The file (#1957): the table's rows in the table's order for the order chosen, its header naming that order; the button keeps focus.
    const save = page.getByTestId("whatif-screened-download");
    await expect(save).toHaveText(rows["What-if, sites, download"]!);
    const [download] = await Promise.all([page.waitForEvent("download"), save.click()]);
    expect(download.suggestedFilename()).toMatch(
      /^pddt_whatif_screening_reverse_h_[A-Za-z0-9_-]+_\d{4}-\d{2}-\d{2}_[0-9a-f]{8}\.csv$/,
    );
    const lines = readFileSync((await download.path())!, "utf-8")
      .replace(String.fromCharCode(0xfeff), "")
      .split("\r\n")
      .filter(Boolean);
    const kpi = rows["What-if, kpi, reverse_flow_hours"]!;
    expect(lines).toContain(`# ${rows["What-if, file, order"]!.replace("{kpi}", kpi)}`);
    const body = lines.filter((l) => !l.startsWith("# "));
    expect(body[0]!.split(",").slice(0, 6)).toEqual([
      "position",
      "station_key",
      "station_name",
      "area",
      "counted",
      "note",
    ]);
    expect(body.slice(1).map((l) => JSON.parse(l.split(",")[1]!) as string)).toEqual(await rowKeys(page));
    await expect(save).toBeFocused();
    await expect(page.getByTestId("whatif-download-failed")).toHaveCount(0);

    const open2 = page
      .locator(`[data-testid="whatif-screened-row"][data-key="${second}"]`)
      .getByTestId("whatif-screened-open");
    await open2.focus();
    await page.keyboard.press("Enter");
    await expect(open2).toHaveAttribute("aria-current", "true");
    await expect(open2).toBeFocused();
    expect(page.url()).toContain(`run=${run}`);
    await expect(page.getByTestId("whatif-hourly")).toBeVisible({ timeout: 30_000 });
    // Opening a row is a pick: the grid's rings would go, the screening's stay.
    await expect(region).toHaveAttribute("data-screened", "3");
    await expect(page.getByTestId("legend-screened")).toBeVisible();
    const png = info.outputPath(`sites-${lang}.png`);
    await page.getByTestId("whatif").screenshot({ path: png });
    await info.attach(`sites-${lang}.png`, { path: png, contentType: "image/png" });

    // Leaving the run takes the rings and the key's row with it.
    await page.getByTestId("inspector-tab-headroom").click();
    await expect(region).toHaveAttribute("data-screened", "0");
    await expect(page.getByTestId("legend-mark-screened")).toHaveCount(0);
  });
}

/** The language of the nearest element around the text that declares one, below the page's own `<html lang>`; null when none does (nameLanguage.spec.ts). */
const langAround = (scope: Locator, text: string) =>
  scope
    .getByText(text)
    .first()
    .evaluate((e) => {
      for (let n: Element | null = e; n && n !== document.documentElement; n = n.parentElement)
        if (n.hasAttribute("lang")) return n.getAttribute("lang");
      return null;
    });

// A Japanese name under "Also screen at" and in "Substations screened" is tagged `lang="ja"` in either interface language, an English one carries no tag
// (WCAG 2.2 SC 3.1.2, Language of Parts; technique H58).
for (const lang of ["en", "ja"] as const) {
  test(`a Japanese name is tagged ja in the hits, the chips and the screened rows, an English one is not: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "one layout carries the table; desktop");
    const units = (await data.getBundle()).units;
    const [first, second] = await stations();
    const focus = first === JAPANESE_NAME.key ? second : first;
    const en = units.find(
      (u) => u.rankingEligible && u.key !== focus && u.key !== JAPANESE_NAME.key && u.name.startsWith("Substation "),
    )!;
    const site = (testid: string, key: string) => page.locator(`[data-testid="${testid}"][data-key="${key}"]`);
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(focus)}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();

    await page.getByTestId("whatif-sites-search").fill(JAPANESE_NAME.key);
    const hit = site("whatif-sites-hit", JAPANESE_NAME.key);
    expect(await langAround(hit, JAPANESE_NAME.name), "the hit").toBe("ja");
    await hit.click();
    await page.getByTestId("whatif-sites-search").fill(en.key);
    await site("whatif-sites-hit", en.key).click();
    expect(await langAround(site("whatif-site", JAPANESE_NAME.key), JAPANESE_NAME.name), "the chip").toBe("ja");
    expect(await langAround(site("whatif-site", en.key), en.name), "the English chip").toBeNull();

    await page.getByTestId("whatif-size_kw").fill(String(SIZE));
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    const row = (key: string) => site("whatif-screened-row", key).getByTestId("whatif-screened-open");
    await expect(row(JAPANESE_NAME.key)).toBeVisible();
    expect(await langAround(row(JAPANESE_NAME.key), JAPANESE_NAME.name), "the row").toBe("ja");
    expect(await langAround(row(en.key), en.name), "the English row").toBeNull();
  });
}
