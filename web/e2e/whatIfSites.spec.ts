import { readFileSync } from "node:fs";
import type { Locator } from "@playwright/test";
import { expect, test, type Page } from "./base";
import { JAPANESE_NAME, createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import type { ScenarioScreenOrder } from "../src/data/types";
import { nf } from "../src/lib/time";
import { open, openKey, show, signInWithOrganisation } from "./helpers";

/** The form's bound of chips and of rows shown before "Show all": the API's x-screening, as the page reads it. */
const STATIONS_MAX = (
  JSON.parse(readFileSync(new URL("../src/data/scenarioBounds.json", import.meta.url), "utf-8")) as {
    screening: { stations_max: number };
  }
).screening.stations_max;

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
async function served(keys: string[], order: ScenarioScreenOrder): Promise<string[]> {
  return (await servedRows(keys, order)).map((s) => s.station_id);
}

/** The route's rows of the same project's run, in its order by `order`. */
async function servedRows(keys: string[], order: ScenarioScreenOrder) {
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
  return (await data.getScenarioStations(run_id, order)).stations;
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
    // an added load first: the firm-size order is the default (#2022)
    await expect(page.getByTestId("whatif-screened-order")).toHaveValue("firm_size_kw");
    expect(await rowKeys(page)).toEqual(await served([first, second, third], "firm_size_kw"));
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

// Area screening (#2022): a member chooses every counted substation of the inspector's area, sees the count before Run, is refused an hourly file, runs an
// added load, reads the rows ranked by the first part's firm size as the route serves them, shows all, and opens a row. The fixture's areas each hold more
// counted units than the form's bound. English and Japanese, desktop and phone.
for (const lang of ["en", "ja"] as const) {
  test(`one project screened at every counted substation of an area, ranked by firm size, shown in full and opened: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    const bundle = await data.getBundle();
    const [focus] = await stations();
    const code = bundle.units.find((u) => u.key === focus)!.area;
    const keys = [
      focus,
      ...bundle.units.filter((u) => u.area === code && u.rankingEligible && u.key !== focus).map((u) => u.key),
    ];
    expect(keys.length).toBeGreaterThanOrEqual(STATIONS_MAX + 2);
    const name = bundle.areaNames[code]![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(focus)}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();

    await page.getByTestId("whatif-where-area").check();
    await expect(page.getByTestId("whatif-area-count")).toHaveText(
      rows["What-if, sites, area, count"]!.replace("{n}", String(keys.length)).replace("{area}", name),
    );
    const form = info.outputPath(`area-form-${lang}-${info.project.name}.png`);
    await page.getByTestId("whatif-where").screenshot({ path: form });
    await info.attach(`area-form-${lang}-${info.project.name}.png`, { path: form, contentType: "image/png" });
    await expect(page.getByTestId("whatif-sites-search")).toHaveCount(0);
    // A custom profile carries a year of hours per station: refused before Run, with the reason under it.
    await page.getByTestId("whatif-size_kw").fill(String(SIZE));
    await page.getByTestId("whatif-profile").selectOption("custom");
    await expect(page.getByTestId("whatif-submit-reason")).toHaveText(
      rows["What-if, submit, area"]!.replace("{fields}", rows["What-if, profile, file"]!),
    );
    await page.getByTestId("whatif-profile").selectOption("flat");
    await expect(page.getByTestId("whatif-submit-reason")).toHaveCount(0);

    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    const order = await served(keys, "firm_size_kw");
    await expect(page.getByTestId("whatif-screened-order")).toHaveValue("firm_size_kw");
    await expect(page.getByTestId("whatif-screened-row")).toHaveCount(STATIONS_MAX);
    expect(await rowKeys(page)).toEqual(order.slice(0, STATIONS_MAX));
    const scope = page.getByTestId("whatif-screened-scope");
    await expect(scope).toContainText(rows["What-if, sites, scope, area"]!.replace("{area}", name));
    await expect(scope).toContainText(rows["What-if, sites, scope, firm"]!.split("{counted}")[0]!.split("{n}")[0]!);
    await expect(page.getByTestId("map-region")).toHaveAttribute("data-screened", String(STATIONS_MAX));
    await expect(page.getByTestId("whatif-screened")).not.toContainText(
      /\b(fits|suitable|best|recommended|candidate|passes)\b/i,
    );

    await page.getByTestId("whatif-screened").getByRole("heading").scrollIntoViewIfNeeded();
    const top = info.outputPath(`area-top-${lang}-${info.project.name}.png`);
    await page.screenshot({ path: top });
    await info.attach(`area-top-${lang}-${info.project.name}.png`, { path: top, contentType: "image/png" });
    const all = page.getByTestId("whatif-screened-all");
    await expect(all).toHaveText(rows["What-if, sites, show all"]!.replace("{n}", String(keys.length)));
    await all.click();
    await expect(page.getByTestId("whatif-screened-row")).toHaveCount(keys.length);
    expect(await rowKeys(page)).toEqual(order);
    await expect(page.getByTestId("whatif-screened-open").nth(STATIONS_MAX)).toBeFocused();
    await expect(all).toHaveCount(0);
    await expect(page.getByTestId("map-region")).toHaveAttribute("data-screened", String(keys.length));
    const png = info.outputPath(`area-${lang}-${info.project.name}.png`);
    await page.getByTestId("whatif-screened").screenshot({ path: png });
    await info.attach(`area-${lang}-${info.project.name}.png`, { path: png, contentType: "image/png" });

    const second = page.getByTestId("whatif-screened-open").nth(1);
    const key = order[1]!;
    await second.click();
    await expect(
      page.locator(`[data-testid="whatif-screened-row"][data-key="${key}"]`).getByTestId("whatif-screened-open"),
    ).toHaveAttribute("aria-current", "true");
    await expect(page.getByTestId("whatif-hourly")).toBeVisible({ timeout: 30_000 });

    // The firm-size layer (#2034): the map coloured by the first part's firm size at every row of the run, on its own ramp to the run's largest counted firm
    // size, with its own key; pressed again, or once the run is left, the headroom map again. Then the same rows as GeoJSON, in the table's order.
    const controls = SERVED_COPY["workbench-controls"]![lang]!;
    const kw = (v: number) => `${nf(v, lang, 0)} ${rows["What-if, unit, power"]!}`;
    const region = page.getByTestId("map-region");
    const listed = await servedRows(keys, "firm_size_kw");
    const counted = listed.filter((s) => s.counted && s.firm_size_kw !== null).map((s) => s.firm_size_kw!);
    const cap = Math.max(...counted);
    expect(new Set(counted).size).toBeGreaterThan(1); // the fixture's firm sizes span a range
    await expect(region).toHaveAttribute("data-fill", "headroom");
    const toggle = page.getByTestId("whatif-screened-firm-layer");
    await expect(toggle).toHaveText(rows["What-if, sites, colour by firm size"]!);
    await expect(toggle).toHaveAttribute("aria-pressed", "false");
    await toggle.click();
    await expect(toggle).toHaveAttribute("aria-pressed", "true");
    await expect(toggle).toBeFocused();
    await expect(region).toHaveAttribute("data-fill", "firm-size");
    await expect(region).toHaveAttribute("data-fill-cap", String(cap));
    const key_ = page.getByTestId("legend-body");
    await expect(key_).toContainText(controls["Legend, firm size, demand"]!);
    await expect(page.getByTestId("legend-ends")).toHaveText(`0${kw(cap)}`);
    const layered = info.outputPath(`area-layer-${lang}-${info.project.name}.png`);
    await page.screenshot({ path: layered });
    await info.attach(`area-layer-${lang}-${info.project.name}.png`, { path: layered, contentType: "image/png" });
    await toggle.click();
    await expect(region).toHaveAttribute("data-fill", "headroom");
    await expect(key_).not.toContainText(controls["Legend, firm size, demand"]!);

    const geo = page.getByTestId("whatif-screened-geojson");
    await expect(geo).toHaveText(rows["What-if, sites, download, geojson"]!);
    await expect(geo).toHaveAccessibleName(rows["What-if, sites, download, geojson, name"]!);
    const [download] = await Promise.all([page.waitForEvent("download"), geo.click()]);
    expect(download.suggestedFilename()).toMatch(
      /^pddt_whatif_screening_firm_kw_[A-Za-z0-9_-]+_[0-9-]+_[0-9a-f]{8}\.geojson$/,
    );
    const features = (
      JSON.parse(readFileSync((await download.path())!, "utf-8")) as {
        features: { properties: { station_key: string; firm_size_kw: number | null } }[];
      }
    ).features;
    expect(features.map((f) => f.properties.station_key)).toEqual(await rowKeys(page));
    expect(features.map((f) => f.properties.firm_size_kw)).toEqual(listed.map((s) => s.firm_size_kw));
    await expect(geo).toBeFocused();

    await toggle.click();
    await expect(region).toHaveAttribute("data-fill", "firm-size");
    if (info.project.name === "desktop") {
      // An arrow-key step says the substation and its firm size, or the layer's no-value row where hatched.
      const from = await region.getAttribute("data-selected");
      await page.getByRole("application").focus();
      await page.keyboard.press("ArrowRight");
      await expect(region).not.toHaveAttribute("data-selected", from ?? "");
      const at = await region.getAttribute("data-selected");
      const stepped = listed.find((s) => s.station_id === at);
      const status = page.getByTestId("map-step-status");
      if (stepped?.counted && stepped.firm_size_kw !== null)
        await expect(status).toContainText(
          controls["Map, step, firm size"]!.replace("{value}", kw(stepped.firm_size_kw)),
        );
      else if (stepped) await expect(status).toContainText(controls["Legend mark, firm size, no value"]!);
    }
    // Leaving the run, here for the inspector's headroom tab, gives the headroom map back.
    await page.getByTestId("inspector-tab-headroom").click();
    await expect(region).toHaveAttribute("data-fill", "headroom");
    await expect(region).toHaveAttribute("data-screened", "0");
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
