import { expect, test, type Page } from "./base";
import { readFileSync } from "node:fs";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { openAllSymbols, openKey, openingStation, projectStable, show } from "./helpers";
import { hourParts } from "../src/lib/time";

/** The reason a station has no value: the strip's cell of the side on screen says it (short on the page, the whole sentence for a reader of the page). The inspector repeats it nowhere. */
const noValueReason = async (page: Page) => {
  const side = await page.getByTestId("map-region").getAttribute("data-direction");
  return page.getByTestId(`strip-figure-${side}`);
};

// The indicative headroom module. Fixtures only; no real figure appears here.

const open = async (page: Page, query = "") => {
  // The headroom map opens with nothing selected; the tests here work on a station, so the address names the opening one.
  await page.goto(`/map?layer=headroom&lang=en${query}${/[?&]st=/.test(query) ? "" : `&st=${await openingStation()}`}`);
  await expect(page.getByTestId("map-region")).toBeVisible();
  await expect(page.getByTestId("map-region")).not.toHaveAttribute("data-selected", "");
};

/** Screen position of unit `i` of area `a` (0 = A): the fixture lays them on a grid, four to a row. */
const unitAt = async (page: Page, a: number, i: number) =>
  projectStable(page, [135 + a * 1.4 + (i % 4) * 0.3, 34 + Math.floor(i / 4) * 0.3]);

/**
 * Selects the station the way a tap does. On a phone the legend's pill can lie over the station's dot (the dots sit at the map's foot), so a tap that selected nothing is followed by the address
 * that names the station, the same selection by its other route.
 */
const pickUnit = async (page: Page, a: number, i: number) => {
  const px = await unitAt(page, a, i);
  await page.mouse.click(px[0], px[1]);
  const map = page.getByTestId("map-region");
  if ((await map.getAttribute("data-selected")) === "") {
    const url = new URL(page.url());
    url.searchParams.set("st", `AREA_${"ABC"[a]}/S${String(i + 1).padStart(2, "0")}`);
    await page.goto(url.pathname + url.search);
    await expect(map).not.toHaveAttribute("data-selected", "");
  }
};

/** The share of hours the value is reached in, as the data side serves it in the key numbers: the tests compare against that, never a typed figure. */
const servedShare = async () =>
  ((await createFixtureData("member").getKeyNumbers()) as { headroom: { share_of_hours: number } }).headroom
    .share_of_hours;

test("the legend states the statistic and the unit, and has a no-value entry", async ({ page }) => {
  await open(page);
  // The page has no sentence bar over the map, so the key's title carries the statistic and the year.
  await expect(page.getByTestId("map-legend")).toContainText(`at least ${await servedShare()}% of FY2024 hours (MW)`);
  await expect(page.getByTestId("map-legend")).toContainText("MW");
  // The open key's row is short; the full words are behind "All symbols".
  await expect(page.getByTestId("legend-no-value-short")).toContainText("No value");
  await openAllSymbols(page);
  await expect(page.getByTestId("legend-no-value")).toContainText("No value");
});

// Since decision 0038 a signed-in member is served both headroom directions, as an internal build is: the load side and the reason a station has no
// value. One test, both audiences.
for (const [who, query] of [
  ["member", ""],
  ["internal", "&audience=internal"],
] as const)
  test(`${who} audience: both directions, one on screen at a time; the load map explains no value and jumps to the other`, async ({
    page,
  }) => {
    await open(page, query);
    await show(page, "function");
    await expect(page.locator('[data-testid^="tech-"]')).toHaveCount(4);
    // On first load the chip that matches the default direction (reverse flow) is on, and the direction is a read-only echo, not a control.
    await expect(page.getByTestId("tech-pv")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("direction-echo")).toHaveAttribute("data-direction", "reverse");
    await expect(page.locator('button[data-testid^="direction-"]')).toHaveCount(0);
    await page.getByTestId("tech-battery-charging").click();
    await expect(page.getByTestId("map-region")).toHaveAttribute("data-direction", "load");
    await expect(page.getByTestId("tech-battery-charging")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("tech-pv")).toHaveAttribute("aria-checked", "false");
    await expect(page.getByTestId("direction-echo")).toHaveAttribute("data-direction", "load");
    // The load map says how many substations show no value, from the map's own counts, with one line per reason.
    await show(page, "map");
    const counts = (await createFixtureData("member").getHeadroomMap("load"))!.counts!;
    await openAllSymbols(page);
    await expect(page.getByTestId("legend-no-value-count")).toContainText(
      `No load headroom value: ${counts.withoutValue} of ${counts.units} substations`,
    );
    expect(await page.getByTestId("legend-no-value-why").locator("li").count()).toBeGreaterThan(0);
    await expect(page.getByTestId("legend-no-value-why")).not.toContainText(/covariate|model|layer/i);
    // A z1s unit (area B) has no load value: its card says why and offers the reverse-flow map. The key is closed first: it lies over the map where it is open.
    await page.getByTestId("legend-toggle").click();
    await expect(page.getByTestId("legend-body")).toBeHidden();
    await pickUnit(page, 1, 0);
    await show(page, "display");
    await expect(await noValueReason(page)).toContainText("No published flow sets this substation's level");
    // The neighbours follow the reason and the way to the other side. In this fixture none of them shows a value on this side either, so the section is the count line alone.
    await expect(page.getByTestId("nearby")).toHaveText("3 others in Town B1 show no value on this side.");
    await expect(page.getByTestId("nearby-row")).toHaveCount(0);
    await page.getByTestId("no-value-jump").click();
    await expect(page.getByTestId("map-region")).toHaveAttribute("data-direction", "reverse");
    // The jump changed the direction; the chips follow it, so they never disagree.
    await show(page, "function");
    await expect(page.getByTestId("tech-pv")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("tech-battery-charging")).toHaveAttribute("aria-checked", "false");
    await show(page, "display");
    await expect(page.getByTestId("median")).toBeVisible();
    // The toolbar's resource-type control and the strip's cells follow the side in view.
    await expect(page.getByTestId("resource-reverse")).toHaveAttribute("aria-checked", "true");
    await expect(page.getByTestId("strip-cell-reverse")).toHaveAttribute("aria-pressed", "true");
    await page.getByTestId("resource-load").click();
    await expect(page.getByTestId("map-region")).toHaveAttribute("data-direction", "load");
    await expect(page.getByTestId("strip-cell-load")).toHaveAttribute("aria-pressed", "true");
    await page.getByTestId("strip-cell-reverse").click();
    await expect(page.getByTestId("map-region")).toHaveAttribute("data-direction", "reverse");
    await expect(page.getByTestId("resource-reverse")).toHaveAttribute("aria-checked", "true");
  });

test("a station with no operating capacity shows no value and says why on a member build, and a value is never zero by default", async ({
  page,
}) => {
  await open(page);
  await pickUnit(page, 2, 15);
  await show(page, "display");
  // A signed-in member is told why (decision 0038): the header says whose it is, there is no headline value, and the reason is on the card.
  await expect(page.getByTestId("inspector-name")).toBeVisible();
  await expect(page.getByTestId("headline")).toHaveCount(0);
  await expect(await noValueReason(page)).toContainText("this substation has no operating capacity");
  // On the generation side the card offers no jump: its one row says "added generation", so it would name a place it does not go.
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-direction", "reverse");
  await expect(page.getByTestId("no-value-jump")).toHaveCount(0);
  // What a member is still never shown on the card: a run id, an estimate release or a build id.
  expect(await page.getByTestId("display-region").innerText()).not.toMatch(NO_RUN);
});

test("H4/L16: the map value, the headline, the duration marker and the export row agree", async ({ page }) => {
  await open(page);
  await pickUnit(page, 0, 1);
  const map = page.getByTestId("map-region");
  await expect(map).toHaveAttribute("data-selected", "AREA_A/S02");
  const mapValue = await map.getAttribute("data-focus-value");
  await show(page, "display");
  // The value itself is the strip's cell now: its text is the map's value to the figure's own rounding.
  const headline = String(Number((await page.getByTestId("strip-figure-reverse").innerText()).replace(/[^0-9.]/g, "")));
  const marker = await page.getByTestId("duration-marker-90").getAttribute("data-value");
  expect(mapValue).not.toBe("");
  expect(Number(headline)).toBeCloseTo(Number(mapValue), 0);
  expect(marker).toBe(mapValue);
  // The two points are drawn by the chart (#321) and written out for a reader of the page; no drawing of their own lies over the chart.
  await expect(page.getByTestId("duration-marker-median")).toHaveText(/^Median: \d/);
  const frame = page.getByTestId("duration-chart").locator("xpath=..");
  await expect(frame.locator(":scope > svg")).toHaveCount(0);
  await show(page, "function");
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByTestId("export").click()]);
  const csv = readFileSync((await download.path())!, "utf-8");
  // The file starts with a byte order mark, so a spreadsheet opens the Japanese names as UTF-8.
  expect(csv.charCodeAt(0)).toBe(0xfeff);
  // One file for every substation that shows a value on this map, one row each; the selected station's row agrees with the map.
  const [head, ...rest] = csv.trim().split(String.fromCharCode(13, 10));
  const names = head!.replace(String.fromCharCode(0xfeff), "").split(",");
  expect(rest.length).toBeGreaterThan(1);
  const row = rest.find((r) => r.startsWith('"AREA_A/S02"'))!;
  const cols = row.match(/"([^"]|"")*"/g)!.map((c) => c.slice(1, -1).replace(/""/g, '"'));
  expect(Number(cols[names.indexOf("reached90_mw")])).toBeCloseTo(Number(mapValue), 6);
  // The caveat and the basis travel inside the export.
  expect(cols[names.indexOf("caveat")]).toContain("the caveat is in this file");
  for (const f of ["capacity_mw", "capacity_field", "as_of", "claim_id", "basis"])
    expect(cols[names.indexOf(f)]).toBeTruthy();
  // C is the operating capacity: no export names a registered capacity, whichever the audience.
  expect(csv).not.toMatch(/regist/i);
  // A member file carries no run id.
  expect(names).not.toContain("run_id");
});

test("H5/H6: the basis and the caveat are visible beside the value; there is no maximum and no ranking", async ({
  page,
}) => {
  await open(page);
  await pickUnit(page, 0, 1);
  await show(page, "display");
  // One date row, and it says what the date is: the estimate's build date, with no bare "As of" label beside it.
  await expect(page.getByTestId("as-of")).toHaveText("Estimate built 1 April 2024");
  await expect(page.getByTestId("display-region")).not.toContainText(/^As of /m);
  for (const id of [
    "capacity",
    "as-of",
    "screened-on",
    "median",
    "hours-above",
    "lowest",
    "duration-chart",
    "day-chart",
  ])
    await expect(page.getByTestId(id)).toBeVisible();
  // No member text says maximum, best, top or rank, with no exception: the nearby note names the order the list has, and never denies another.
  const text = await page.locator("body").innerText();
  expect(text).not.toMatch(/\bmax(imum)?\b/i);
  expect(text).not.toMatch(/\b(best|top \d+|rank\w*)\b/i);
  await expect(page.getByTestId("ranking")).toHaveCount(0);
  // The caveat is the strip's, once: the card carries no caveat box and no claim link of its own.
  await expect(page.getByTestId("caveat")).toHaveCount(0);
  await expect(page.getByTestId("claim")).toHaveCount(0);
  await expect(page.getByTestId("strip-caveat")).toBeVisible();
  // No project-size line: the only horizontal line on the day chart is the capacity.
  await expect(page.getByTestId("day-chart-reference")).toHaveCount(1);
});

for (const lang of ["en", "ja"] as const)
  test(`the day chart takes its day from the panel's day stepper, starting at the day of the station's lowest hour; the map does not move with it: ${lang}`, async ({
    page,
  }) => {
    await page.goto(`/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await openingStation())}`);
    await expect(page.getByTestId("cursor-slider")).toHaveCount(0);
    await show(page, "display");
    // The default day is the day of the lowest hour on the card, written in the page's language.
    const hr = (await createFixtureData("member").getHeadroom(await openingStation(), "reverse"))!;
    const dayOf = Math.floor(hr.lowest.hour / 24);
    await expect(page.getByTestId("day-text")).toHaveText(hourParts(dayOf * 24, lang).date);
    // The control says why it opened on that day, until the member picks another; the chart carries the day title as its accessible name.
    await expect(page.getByTestId("day-opening")).toHaveText(
      SERVED_COPY["workbench-controls"]![lang]!["Chart, day control, opening day"]!,
    );
    await expect(page.getByTestId("day-chart")).toHaveAttribute(
      "aria-label",
      SERVED_COPY["workbench-controls"]![lang]!["Chart, headroom on the day"]!,
    );
    // No numeric browser-format date is ever on the panel.
    await expect(page.getByTestId("display-region")).not.toContainText(/\d{1,2}\/\d{1,2}\/\d{4}/);
    const chart = page.getByTestId("day-chart");
    const before = await chart.innerHTML();
    const mapBefore = await page.getByTestId("map-region").getAttribute("data-focus-value");
    await page.getByTestId("day-next").click();
    await expect(page.getByTestId("day-opening")).toHaveCount(0);
    await expect(page.getByTestId("day-text")).toHaveText(hourParts((dayOf + 1) * 24, lang).date);
    await expect.poll(async () => await chart.innerHTML()).not.toBe(before);
    await page.getByTestId("day-prev").click();
    await expect(page.getByTestId("day-text")).toHaveText(hourParts(dayOf * 24, lang).date);
    // A jump: the picker's own value moves the day.
    await page.getByTestId("day-date").fill("2024-07-15");
    await expect(page.getByTestId("day-text")).toHaveText(hourParts(105 * 24, lang).date);
    // The step buttons stop at the first and last day, and each target is at least 32 px.
    await page.getByTestId("day-date").fill("2024-04-01");
    await expect(page.getByTestId("day-prev")).toBeDisabled();
    await page.getByTestId("day-date").fill("2025-03-31");
    await expect(page.getByTestId("day-next")).toBeDisabled();
    for (const id of ["day-prev", "day-next", "day-calendar"]) {
      const box = (await page.getByTestId(id).boundingBox())!;
      expect(Math.min(box.width, box.height), id).toBeGreaterThanOrEqual(32);
    }
    // The map's value is read where it stands: putting the drawer away would also put away the selection the value belongs to.
    await expect(page.getByTestId("map-region")).toHaveAttribute("data-focus-value", mapBefore!);
  });

test("a value above capacity says why, from a copy row", async ({ page }) => {
  await open(page);
  await pickUnit(page, 0, 0);
  await show(page, "display");
  // A quiet disclosure: closed, the sentence is not on the card; open, it is.
  await expect(page.getByTestId("above-capacity-text")).toBeHidden();
  await page.getByTestId("above-capacity-toggle").click();
  await expect(page.getByTestId("above-capacity-text")).toContainText("Above the operating capacity at these hours");
});

test("the capacity block says where the capacity comes from, in words and with no field name or date", async ({
  page,
}) => {
  await open(page);
  await pickUnit(page, 0, 0);
  await show(page, "display");
  const block = page.getByTestId("capacity-block");
  await expect(block.getByTestId("capacity-source")).toHaveText("As filed in the register");
  await expect(block).not.toContainText(/opcap|_mva/i);
});

test("the hours-above-capacity sentence is muted and regular weight, behind the same disclosure", async ({ page }) => {
  // Find a station of the fixture that has hours above its capacity, so the test does not depend on a unit's index.
  const data = createFixtureData("member");
  const units = (await data.getBundle()).units;
  let found: [number, number] | null = null;
  for (let a = 0; a < 3 && !found; a++)
    for (let i = 0; i < 16 && !found; i++) {
      const u = units[a * 16 + i];
      const h = u ? await data.getHeadroom(u.key, "reverse") : null;
      if (h && h.hoursAbove > 0) found = [a, i];
    }
  expect(found, "the fixture has a station with hours above its capacity").not.toBeNull();
  await open(page);
  await pickUnit(page, found![0], found![1]);
  await show(page, "display");
  await expect(page.getByTestId("exceeds")).toBeHidden();
  await page.getByTestId("above-capacity-toggle").click();
  await expect(page.getByTestId("exceeds")).toBeVisible();
  expect(await page.getByTestId("exceeds").evaluate((el) => getComputedStyle(el).fontWeight)).toBe("400");
});

test("internal audience: a station with no operating capacity states its reason", async ({ page }) => {
  await open(page, "&audience=internal");
  await pickUnit(page, 2, 15);
  await show(page, "display");
  await expect(await noValueReason(page)).toContainText("this substation has no operating capacity");
});

test("a member is told the reason for a missing value, as an internal caller is", async ({ page }) => {
  await open(page);
  // AREA_B/S06 has negative demand in the member fixture.
  await pickUnit(page, 1, 5);
  await show(page, "display");
  await expect(await noValueReason(page)).toContainText("below zero in at least one FY2024 hour");
});

test("a member render reads the same for a station in each area, whatever its estimate layer", async ({ page }) => {
  await open(page);
  // The three areas are on three different layers in the fixture's data; a member page must read the same for all of them. The row clicked lies below the open legend, which the no-value count now makes taller.
  const cards: string[] = [];
  for (const a of [0, 1, 2]) {
    await pickUnit(page, a, 0);
    await show(page, "display");
    await expect(page.getByTestId("display-region")).toBeVisible();
    const html = await page.content();
    expect(html).not.toMatch(/\bz1s?\b|\bz2\b|estimate layer|data-layer|\blayer-z/i);
    // The nearby list names the station's own neighbours and their bases, so it differs by station; the card without it is what must read the same.
    let card = (await page.getByTestId("display-region").innerText()) ?? "";
    for (const n of await page.getByTestId("nearby").allInnerTexts()) card = card.replace(n, "");
    cards.push(card.replace(/Substation [A-C]-\d+|Area [A-C]|Town \w+|Mon|Tue|Wed|Thu|Fri|Sat|Sun/g, ""));
    await show(page, "map");
  }
  // Apart from the station's own name, area and value, the card says the same for every layer. How many tick labels a chart carries follows the
  // station's values, so the lines that were only numbers are dropped before the comparison.
  const words = (c: string) => c.replace(/[\d.,-]+/g, "").replace(/\n\s*(?=\n)/g, "");
  expect(words(cards[1]!)).toBe(words(cards[0]!));
  expect(words(cards[2]!)).toBe(words(cards[0]!));
});

// A member build shows neither the estimate release tag nor any run id, on the headroom module (card, basis and caveat), in the download file and on the
// workbench. An internal build may show the run id. The fixture's run id has the shape of a real one so a leak is visible.
const RUN_ID = "stage2_pvaware_fy2024_fixture";
const NO_RUN = new RegExp(`${RUN_ID}|stage2_|pvaware|unreleased|estimate-fixture|run_id`, "i");

test("a member build shows no run id on the headroom module, in the download file or on the workbench", async ({
  page,
}) => {
  await open(page);
  await pickUnit(page, 0, 1);
  await show(page, "display");
  await expect(page.getByTestId("strip-caveat")).toBeVisible();
  await expect(page.getByTestId("run")).toHaveCount(0);
  expect(await page.content()).not.toMatch(NO_RUN);
  await show(page, "function");
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByTestId("export").click()]);
  const csv = readFileSync((await download.path())!, "utf-8");
  expect(csv).not.toMatch(NO_RUN);
  expect(csv).toContain("as_of"); // the build date stays
  // The member row's note names the build date and says the estimate is under development. It carries no run.
  expect(csv).toContain("from an estimate under development built 2026-10-20, as of 2024-04-01");
  await page.goto("/map?lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible();
  expect(await page.content()).not.toMatch(NO_RUN);
});

// The card's run row and the internal caveat are held-back rows, which the build's published copy never carries (issue #323), so the card names no run for any audience; the
// download file, which the data side writes, still does for an internal caller.
test("an internal build may show the run id in the download file; the card names none", async ({ page }) => {
  await open(page, "&audience=internal");
  await pickUnit(page, 0, 1);
  await show(page, "display");
  await expect(page.getByTestId("strip-caveat")).toBeVisible();
  await expect(page.getByTestId("run")).toHaveCount(0);
  await show(page, "function");
  const [download] = await Promise.all([page.waitForEvent("download"), page.getByTestId("export").click()]);
  const csv = readFileSync((await download.path())!, "utf-8");
  expect(csv).toContain(RUN_ID);
  // The internal file note and caveat keep the run, and carry no "under development" build date.
  expect(csv).toContain(`Indicative headroom, estimate ${RUN_ID}, as of 2024-04-01`);
  expect(csv).not.toContain("built 2026-10-20");
});

test("a member sees the no-own-series reason on a station that has a capacity but no series of its own", async ({
  page,
}) => {
  await open(page);
  await page.getByTestId("map-search-input").fill("AREA_A/S08");
  await page.getByTestId("map-search-result").first().click();
  await show(page, "display");
  // The headline is the member reason, not the neutral line and not the other reason.
  await expect(await noValueReason(page)).toContainText(
    "No headroom is shown: this substation has no series of its own.",
  );
});

// The reason a station has no value is written once, in the strip's cell: the inspector carries no sentence of it, only the way to the other side's map where there is one.
test("a station with no value has its reason in the strip and not in the inspector", async ({ page }) => {
  await open(page);
  await page.getByTestId("map-search-input").fill("AREA_A/S08");
  await page.getByTestId("map-search-result").first().click();
  await show(page, "display");
  const cell = await noValueReason(page);
  await expect(cell).toContainText("this substation has no series of its own");
  const whole = (await cell.textContent()) ?? "";
  const sentence = whole.slice(whole.indexOf("No headroom is shown")).trim();
  expect(sentence.length, "the strip carries the whole sentence").toBeGreaterThan(30);
  await expect(page.getByTestId("no-value-reason")).toHaveCount(0);
  await expect(page.getByTestId("no-value-neutral")).toHaveCount(0);
  expect(await page.getByTestId("display-region").innerText(), "the inspector repeats the sentence").not.toContain(
    sentence,
  );
});

// A buyer must never see an internal key. On a member build, no view renders a dotted lower-case identifier (a register field) or a snake_case
// field or run name (run_id, stage2_pvaware_fy2024), in either language, on the map, the headroom module and its card, the function region and the time view.
const INTERNAL_KEY = /\b[a-z][a-z0-9]*(?:\.[a-z][a-z0-9_]*)+\b|\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b/;

for (const lang of ["en", "ja"]) {
  test(`a member build renders no internal key on any view, ${lang}`, async ({ page }) => {
    const seen = async (label: string) => {
      const text = await page.locator("body").innerText();
      const hit = text.match(INTERNAL_KEY);
      expect(hit?.[0], `${label}: ${hit?.[0]}`).toBeUndefined();
    };
    await page.goto(`/map?layer=headroom&lang=${lang}`);
    await expect(page.getByTestId("map-region")).toBeVisible();
    await seen("headroom map");
    for (const key of ["AREA_A/S02", "AREA_A/S08", "AREA_C/S16"]) {
      await show(page, "map");
      await page.getByTestId("map-search-input").fill(key);
      await page.getByTestId("map-search-result").first().click();
      await show(page, "display");
      await seen(`headroom card ${key}`);
    }
    await show(page, "function");
    await seen("headroom function region");
    await page.goto(`/map?lang=${lang}`);
    await expect(page.getByTestId("map-region")).toBeVisible();
    await seen("net-flow map");
    for (const r of ["function", "display", "time"] as const) {
      await show(page, r);
      await seen(`net-flow ${r}`);
    }
  });
}

test("the strip's link opens the full caveat, the connection-study line and how this value differs from a utility's available capacity", async ({
  page,
}) => {
  await open(page);
  await pickUnit(page, 0, 1);
  const link = page.getByTestId("strip-caveat-link-button");
  await expect(link).toHaveText("What this value is, and its limits");
  await expect(page.getByTestId("caveat-rest")).toHaveCount(0);
  await link.click();
  // One text behind the link: the full caveat, which opens with the claim's sentence. The claim's own row is not shown beside it.
  await expect(page.getByTestId("caveat-rest")).toBeVisible();
  await expect(page.getByTestId("caveat-rest")).toContainText("Indicative headroom is a screening value");
  await expect(page.getByTestId("claim-text")).toHaveCount(0);
  const text = await page.getByTestId("caveat-rest").innerText();
  expect(text.split("Indicative headroom is a screening value").length - 1).toBe(1);
  await expect(page.getByTestId("connection-study")).toHaveText(
    "Whether a connection is possible is decided by the utility's connection study.",
  );
  await expect(page.getByTestId("differs")).toContainText("How this differs from a utility's available capacity");
  await expect(page.getByTestId("differs-text")).toContainText("different quantities, and they will not match");
  expect(await page.getByTestId("differs-text").locator("li").count()).toBeGreaterThan(2);
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("caveat-rest")).toHaveCount(0);
  await expect(link).toBeFocused();
});

// The strip keeps the one-line lead of the member caveat in view, and the full caveat is behind its link (PM's "Headroom, caveat, member, lead", Lead,
// 2026-10-23). The lead is the PM's row, whole: thermal only, and not a utility's available capacity or a connection study. It carries no date, so a member never sees a value without it.
const LEAD = {
  en: SERVED_COPY["headroom"]!.en["Headroom, caveat, member, lead"]!,
  ja: SERVED_COPY["headroom"]!.ja["Headroom, caveat, member, lead"]!,
};
for (const [lang, rest] of [
  ["en", "It does not test voltage"],
  ["ja", "電圧は確かめていません"], // cjk-ok: ja-ui
] as const)
  test(`the strip shows the caveat's lead line with and without a substation; the full caveat opens from its link (${lang})`, async ({
    page,
  }) => {
    await page.goto(`/map?layer=headroom&lang=${lang}`);
    await expect(page.getByTestId("map-region")).toBeVisible();
    const check = async (key: string) => {
      // The lead line is in the strip from 1280 px and, where the strip narrows, behind its info button.
      const wide = page.viewportSize()!.width >= 1280;
      const line = page.getByTestId("strip-caveat-line");
      if (wide) await expect(line, key).toHaveText(LEAD[lang]);
      else {
        await page.getByTestId("strip-caveat-info-button").click();
        await expect(page.getByTestId("strip-caveat-info-popover"), key).toContainText(LEAD[lang]);
        await page.keyboard.press("Escape");
      }
      if (wide) await expect(line, key).not.toContainText(rest); // the rest is behind the link
      await expect(page.getByTestId("caveat-rest"), key).toHaveCount(0);
      await page.getByTestId("strip-caveat-link-button").click();
      await expect(page.getByTestId("caveat-rest"), key).toContainText(rest);
      await page.keyboard.press("Escape");
    };
    await check("no substation");
    for (const key of ["AREA_A/S02", "AREA_B/S02", "AREA_C/S02", "AREA_A/S05"]) {
      await page.getByTestId("map-search-input").fill(key);
      await page.getByTestId("map-search-result").first().click();
      await expect(page.getByTestId("strip-hint")).toHaveCount(0);
      await check(key);
    }
  });

// An internal build reads the member's caveat, lead line and all: the internal caveat that named the run is a held-back row, which the build's published copy never carries
// (issue #323).
test("an internal build's strip shows the member's lead line and, behind its link, the member's full caveat", async ({
  page,
}) => {
  await open(page, "&audience=internal");
  await pickUnit(page, 0, 1);
  const line = page.getByTestId("strip-caveat-line");
  await expect(line).toHaveText(LEAD.en);
  await expect(line).not.toContainText("stage2_");
  await page.getByTestId("strip-caveat-link-button").click();
  await expect(page.getByTestId("caveat-rest")).toContainText("It does not test voltage");
  await expect(page.getByTestId("caveat-rest")).not.toContainText(RUN_ID);
});

test("a long feeder is flagged on the card in the PM's row, the legend explains the corner notch, and a station without the flag shows neither", async ({
  page,
}) => {
  // Invented in the fixture: every sixth unit (S05, S11, ...) has a large, sparsely populated service area.
  await page.goto("/map?layer=headroom&st=AREA_A%2FS05&lang=en");
  await show(page, "display");
  await expect(page.getByTestId("long-feeder-chip")).toContainText("Long feeder likely");
  await expect(page.getByTestId("long-feeder-note")).toBeVisible();
  await expect(page.getByTestId("long-feeder-note")).toContainText(/a long feeder is likely/);
  // The map's corner notch is an opt-in layer: with it off the legend has no row for it; the toggle brings the row and its note.
  await show(page, "map");
  await openKey(page);
  await page.getByTestId("legend-all-symbols").click();
  await expect(page.getByTestId("legend-long-feeder")).toHaveCount(0);
  await show(page, "function");
  await page.getByTestId("toggle-long-feeder").click();
  await show(page, "map");
  await openKey(page);
  await expect(page.getByTestId("legend-long-feeder")).toContainText(
    "No flag does not mean voltage will not limit connection",
  );
  await page.goto("/map?layer=headroom&st=AREA_A%2FS01&lang=en");
  await show(page, "display");
  await expect(page.getByTestId("median")).toBeVisible();
  await expect(page.getByTestId("long-feeder")).toHaveCount(0);
  await page.goto("/map?layer=headroom&st=AREA_A%2FS05&lang=ja");
  await show(page, "display");
  await expect(page.getByTestId("long-feeder-chip")).toContainText("長い配電線の見込み"); // cjk-ok: ja-ui
});

test("the function region says what the map shows, and the long-feeder toggle switches the notch and its legend line", async ({
  page,
}) => {
  await open(page);
  await show(page, "function");
  await expect(page.getByTestId("map-shows")).toContainText(
    `Headroom reached or exceeded in at least ${await servedShare()}% of FY2024 hours`,
  );
  // Off by default: the map carries no corner notch and the legend no row for it.
  await expect(page.getByTestId("toggle-long-feeder")).toHaveAttribute("aria-pressed", "false");
  await show(page, "map");
  await openKey(page);
  await page.getByTestId("legend-all-symbols").click();
  await expect(page.getByTestId("legend-mark-long-feeder")).toHaveCount(0);
  await show(page, "function");
  await page.getByTestId("toggle-long-feeder").click();
  await expect(page.getByTestId("toggle-long-feeder")).toHaveAttribute("aria-pressed", "true");
  await show(page, "map");
  await openKey(page);
  await expect(page.getByTestId("legend-mark-long-feeder")).toHaveAttribute("data-in-view", "true");
});

test("a flagged station with no value still shows the long-feeder chip on its card", async ({ page }) => {
  // A-08 has no series of its own, so there is no headroom record; the map's flag for the unit speaks for it.
  await page.goto("/map?layer=headroom&st=AREA_A%2FS08&lang=en");
  await show(page, "display");
  await expect(page.getByTestId("headline")).toHaveCount(0);
  await expect(page.getByTestId("long-feeder-chip")).toContainText("Long feeder likely");
});

test("the notes are reachable from the strip at every selection: how this differs, and the connection-study line", async ({
  page,
}) => {
  const en = ["How this differs from a utility's available capacity", "decided by the utility's connection study"];
  const ja = ["電力会社の空容量との違い", "接続検討"]; // cjk-ok: ja-ui
  for (const [path, [differs, study]] of [
    ["/map?layer=headroom&lang=en", en],
    ["/map?layer=headroom&st=AREA_A%2FS01&lang=en", en],
    ["/map?layer=headroom&st=AREA_A%2FS01&lang=ja", ja],
  ] as const) {
    await page.goto(path);
    await expect(page.getByTestId("map-region")).toBeVisible();
    await page.getByTestId("strip-caveat-link-button").click();
    await expect(page.getByTestId("differs")).toContainText(differs!);
    await expect(page.getByTestId("connection-study")).toContainText(study!);
  }
});

test("the reverse-flow key counts the served map's own counts; the strip's first line carries no count", async ({
  page,
}) => {
  await page.goto("/map?layer=headroom&lang=en");
  await expect(page.getByTestId("map-region")).toBeAttached();
  const counts = (await createFixtureData("member").getHeadroomMap("reverse"))!.counts!;
  const text = `No reverse-flow headroom value: ${counts.withoutValue.toLocaleString("en")} of ${counts.units.toLocaleString("en")} substations`;
  await openAllSymbols(page);
  await expect(page.getByTestId("legend-no-value-count")).toContainText(text);
  // The page has no sentence bar: the strip names no count, and the key's title says what the map shows.
  await expect(page.getByTestId("finding-text")).toHaveCount(0);
  await expect(page.getByTestId("scope-bar")).not.toContainText(/\d+ of \d+/);
  await expect(page.getByText("missing key number")).toHaveCount(0);
});

for (const lang of ["en", "ja"] as const)
  test(`the headroom map draws no mark for a substation with no service area, and one note carries the count: ${lang}`, async ({
    page,
  }) => {
    await page.goto(`/map?layer=headroom&lang=${lang}`);
    await expect(page.getByTestId("map-region")).toBeVisible();
    const row = SERVED_COPY["grid-web"]![lang]!["Map note, no service area" + (lang === "en" ? "_one" : "")]!;
    await expect(page.getByTestId("map-note-no-area")).toHaveText(row.replace("{n_points}", "1"));
    await expect(page.getByTestId("legend-mark-point")).toHaveCount(0);
  });

test("the nearby list keeps the register order, whatever the values: it is not sorted by value", async ({ page }) => {
  // From the second substation of Town A1 the neighbours' values read 8.6, 15.7 and 11.7 MW in register order, so a list sorted by value in either direction would differ.
  await open(page, "&st=AREA_A%2FS02");
  await show(page, "display");
  const rows = (await page.getByTestId("nearby").locator("li").allInnerTexts()).map((t) => ({
    key: /Substation A-0\d/.exec(t)![0],
    mw: Number(/([\d.]+) MW/.exec(t)![1]),
  }));
  const keys = rows.map((r) => r.key);
  expect(keys).toEqual(["Substation A-01", "Substation A-03", "Substation A-04"]);
  const byValue = [...rows].sort((a, b) => a.mw - b.mw).map((r) => r.key);
  expect(keys).not.toEqual(byValue);
  expect(keys).not.toEqual([...byValue].reverse());
});
