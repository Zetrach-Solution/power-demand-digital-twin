import { expect, test } from "./base";
import { SERVED_COPY } from "../src/data/strings.served";
import {
  allAreas,
  byArea,
  cursorHour,
  mapArrives,
  open,
  pickArea,
  projectStable,
  setSlider,
  show,
  timeOnPhone,
  monthBarBox,
  openKey,
  openNotes,
} from "./helpers";

// The linking contract. Each region reads and writes one store; these tests prove a change in one is seen in the others.

// A pick from the search flies the map to the station (zoom 11); a test that goes on clicking tiles by their grid positions first puts the whole fixture back in view.
const backInView = async (page: import("@playwright/test").Page) => {
  await page.evaluate(() => window.__pgdtMap!.fitBounds([134.7, 33.8, 139.3, 35.4]));
  await page.waitForTimeout(1200);
};

test("dragging the time cursor moves the map frame, the chart cursor and every shown value", async ({ page }) => {
  await open(page);
  await show(page, "display");
  await show(page, "time");
  const map = page.getByTestId("map-region");
  // On a phone the sheet's time row writes the time; the panel under it does not repeat it.
  const timeText = page.getByTestId("cursor-text").or(page.getByTestId("phone-hour"));
  const before = {
    hour: await map.getAttribute("data-hour"),
    mean: await map.getAttribute("data-frame-mean"),
    value: await page.getByTestId("scope-figure-net").innerText(),
    text: await timeText.innerText(),
  };
  await setSlider(page, 3000);
  await expect(map).toHaveAttribute("data-hour", "3000");
  await expect(map).not.toHaveAttribute("data-frame-mean", before.mean!);
  await expect(page.getByTestId("scope-figure-net")).not.toHaveText(before.value);
  await expect(timeText).not.toHaveText(before.text);
  expect(before.hour).not.toBe("3000");
  // The time dock's cursor exists and sits inside its chart.
  await expect(page.getByTestId("dock-chart-cursor")).toHaveCount(1);
});

test("clicking a station highlights it on the map and opens its series and card", async ({ page }) => {
  await open(page);
  const px = await page.evaluate(() => window.__pgdtMap!.project([136.7, 34.3]));
  await page.mouse.click(px[0], px[1]);
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", "AREA_B/S06");
  // Picking a station opens the display region on a phone by itself; the test waits for that, and does not toggle it.
  await show(page, "display");
  await expect(page.getByTestId("inspector-name")).toHaveText("Substation B-06");
  await expect(page.getByTestId("dock-chart")).toBeVisible();
});

test("brushing the month bar zooms the time charts and leaves the map's values alone", async ({ page }) => {
  await open(page);
  await setSlider(page, 3000);
  const map = page.getByTestId("map-region");
  await expect(map).toHaveAttribute("data-hour", "3000");
  const hourMean = await map.getAttribute("data-frame-mean");
  await show(page, "time");
  const box = await monthBarBox(page);
  const y = box.y + box.height / 2;
  await page.mouse.move(box.x + box.width * 0.3, y);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.4, y, { steps: 8 });
  await page.mouse.up();
  await expect(page.getByTestId("window-label")).toBeVisible();
  await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", /^\d+,\d+$/);
  // The map reads the cursor, not the window: the same hour, the same frame.
  await expect(map).toHaveAttribute("data-hour", "3000");
  await expect(map).toHaveAttribute("data-frame-mean", hourMean!);
  // Show the whole year: the panel's text reset, or on a phone the sheet's time row's icon.
  await page.getByTestId("window-reset").or(page.getByTestId("phone-window-reset")).click();
  await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", "");
});

test("changing the area filter updates the ranking and the map", async ({ page }) => {
  await page.goto("/map?lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible();
  const map = page.getByTestId("map-region");
  const rows = page.getByTestId("ranking").locator("li");
  await byArea(page);
  await expect(rows).toHaveCount(3);
  await show(page, "function");
  await show(page, "time");
  const mean = await map.getAttribute("data-frame-mean");
  await pickArea(page, "AREA_A");
  await byArea(page);
  await expect(rows).toHaveCount(1);
  await expect(rows.first()).toHaveAttribute("data-area", "AREA_A");
  await expect(map).not.toHaveAttribute("data-frame-mean", mean!);
  await show(page, "function");
  await allAreas(page);
  await byArea(page);
  await expect(rows).toHaveCount(3);
});

test("linking is perceptible: one hour moves the dock's cursor by a few pixels and changes the value", async ({
  page,
}) => {
  // A two-day window, so one hour is a visible step on the dock's chart.
  await open(page, "/map?lang=en&window=1992,2039");
  await show(page, "display");
  await setSlider(page, 2005);
  const cursor = page.getByTestId("dock-chart-cursor");
  const x0 = (await cursor.boundingBox())!.x;
  const valueBefore = await page.getByTestId("scope-figure-net").innerText();
  await page.getByTestId("cursor-slider").focus();
  await page.keyboard.press("ArrowRight");
  expect(await cursorHour(page)).toBe(2006);
  await expect(page.getByTestId("scope-figure-net")).not.toHaveText(valueBefore);
  await expect.poll(async () => (await cursor.boundingBox())!.x - x0).toBeGreaterThanOrEqual(3);
});

test("the time dock draws one variable at a time, chosen in its header, and the strip marks the same one", async ({
  page,
}, info) => {
  test.skip(
    info.project.name !== "desktop",
    "the dock's header is a wide screen's; below 1100 px the strip chooses the variable",
  );
  await open(page);
  const pv = page.getByTestId("dock-variable-pv");
  await expect(page.getByTestId("dock-variable-net")).toHaveAttribute("aria-pressed", "true");
  await pv.click();
  await expect(pv).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByTestId("dock-variable-net")).toHaveAttribute("aria-pressed", "false");
  await expect(page.getByTestId("scope-cell-pv")).toHaveAttribute("aria-current", "true");
  await expect.poll(() => new URL(page.url()).searchParams.get("series")).toBe("pv");
  // The chart draws one line for the one station.
  await expect(page.getByTestId("dock-chart").locator('path[stroke-width="1.6"]')).toHaveCount(1);
});

test("a second station is added with shift-click and drawn next to the first", async ({ page }) => {
  await open(page);
  const map = page.getByTestId("map-region");
  const first = await map.getAttribute("data-selected");
  const px = await page.evaluate(() => window.__pgdtMap!.project([136.7, 34.3]));
  await page.keyboard.down("Shift");
  await page.mouse.click(px[0], px[1]);
  await page.keyboard.up("Shift");
  await expect(map).toHaveAttribute("data-stations", `${first},AREA_B/S06`);
  await expect(map).toHaveAttribute("data-selected", "AREA_B/S06");
  // Each station has its own colour, the same on its ring, its swatch and its line in the dock (#349).
  const rings = await map.getAttribute("data-ring-colours");
  expect(rings!.split(",")).toHaveLength(2);
  expect(new Set(rings!.split(",")).size).toBe(2);
  await expect(page.getByTestId("dock-chart-frame")).toHaveAttribute("data-stations", `${first},AREA_B/S06`);
  await expect(page.getByTestId("dock-chart-frame")).toHaveAttribute("data-colours", rings!);
  await show(page, "display");
  const list = page.getByTestId("compared");
  await expect(list.getByTestId("station-name")).toHaveCount(2);
  expect(
    await list.getByTestId("station-swatch").evaluateAll((els) => els.map((e) => e.getAttribute("data-colour"))),
  ).toEqual(rings!.split(","));
  // The highlighted station is drawn at full strength, the other dimmed, each its own line.
  await expect(page.getByTestId("dock-chart").locator('path[stroke-width="1.6"]')).toHaveCount(1);
  await expect(page.getByTestId("dock-chart").locator('path[stroke-width="1.2"]')).toHaveCount(1);
  // Removing one leaves the other in the list, as the one selected substation.
  await page.getByTestId("station-remove").first().click();
  await expect(list.getByTestId("station-name")).toHaveCount(1);
  await expect(map).toHaveAttribute("data-stations", "AREA_B/S06");
});

test("the view is mirrored in the URL and a reload reopens it", async ({ page }) => {
  await open(page);
  await show(page, "function");
  await setSlider(page, 3000);
  await show(page, "function");
  await pickArea(page, "AREA_A");
  await expect.poll(() => new URL(page.url()).searchParams.get("t")).toBe("3000");
  await expect.poll(() => new URL(page.url()).searchParams.get("area")).toBe("AREA_A");
  expect(new URL(page.url()).searchParams.get("lang")).toBe("en");
  await page.reload();
  await mapArrives(page);
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-hour", "3000");
  await show(page, "function");
  await expect(page.getByTestId("area-AREA_A")).toBeChecked();
});

test("the legend scale is fixed: Play does not change its ends, and following the hour is a labelled choice", async ({
  page,
}) => {
  await open(page);
  await timeOnPhone(page);
  const ends = page.getByTestId("legend-ends");
  const before = await ends.innerText();
  // On a phone play is in the sheet's time row; the panel under it does not repeat it.
  const bar = page.getByTestId("cursor-bar").or(page.getByTestId("phone-time-row"));
  await bar.getByRole("button", { name: "Play" }).click();
  const start = await cursorHour(page);
  await expect.poll(() => cursorHour(page)).not.toBe(start);
  expect(await ends.innerText()).toBe(before);
  await bar.getByRole("button", { name: "Pause" }).click();
  await show(page, "function");
  await expect(page.getByTestId("layer-legend-follow")).not.toBeChecked();
  await expect(page.getByText("Scale follows the hour")).toBeVisible();
});

// Only the headroom page has inspector tabs, so only its address names one; the net-flow page's details panel has none (#349, slice 3), and its address never carries `tab`.
test("only the headroom page's address names an inspector tab, and an old net-flow link with one opens and drops it", async ({
  page,
}) => {
  test.skip(test.info().project.name !== "desktop", "the address is the same at every width; one project is enough");
  const tab = () => new URL(page.url()).searchParams.get("tab");
  await open(page, "/map?layer=headroom&lang=en");
  await expect.poll(tab).toBe("headroom");
  await page.getByTestId("inspector-tab-method").click();
  await expect.poll(tab).toBe("method");
  await page.reload();
  await expect(page.getByTestId("inspector-body")).toHaveAttribute("data-tab", "method");
  // The store still holds the Method tab; the net-flow page neither reads nor writes it.
  await page.getByTestId("rail").locator('a[href^="/map?layer=net"]').click();
  await expect(page.getByTestId("map-region")).toBeVisible();
  await expect.poll(() => new URL(page.url()).searchParams.get("layer")).toBe("net");
  await expect.poll(tab).toBeNull();
  // An old net-flow link that still carries a tab opens as any other, and the next write of the address drops the tab.
  await open(page, "/map?layer=net&lang=en&tab=data");
  await expect.poll(tab).toBeNull();
  expect(new URL(page.url()).searchParams.get("lang")).toBe("en");
  await expect(page.getByTestId("inspector-tabs")).toHaveCount(0);
});

// L7. Switching module keeps the global state; the URL changes by path.
test("L7: switching module keeps the cursor and the selection", async ({ page }) => {
  await open(page);
  await setSlider(page, 3000);
  const focus = await page.getByTestId("map-region").getAttribute("data-selected");
  await page.getByTestId("rail").locator('a[href^="/map?layer=headroom"]').click();
  await expect(page).toHaveURL(/\/map\?layer=headroom/);
  await page.getByTestId("rail").locator('a[href^="/map?layer=net"]').click();
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-hour", "3000");
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", focus!);
});

// L9. Back and forward restore the previous view.
test("L9: back and forward restore the previous state", async ({ page }) => {
  await open(page);
  // On a tablet the drawer closes when an area is chosen in it, so it is opened again before each look at the chips.
  await show(page, "function");
  await pickArea(page, "AREA_A");
  await show(page, "function");
  await page.getByTestId("area-AREA_B").click();
  await expect.poll(() => new URL(page.url()).searchParams.get("area")).toBe("AREA_A,AREA_B");
  await page.goBack();
  await show(page, "function");
  await expect(page.getByTestId("area-AREA_B")).not.toBeChecked();
  await expect(page.getByTestId("area-AREA_A")).toBeChecked();
  // Choosing one area took two steps (the other two unticked): back goes through both.
  while (new URL(page.url()).searchParams.has("area")) await page.goBack();
  await show(page, "function");
  await expect(page.getByTestId("area-all")).toBeChecked();
  while (!new URL(page.url()).searchParams.has("area")) await page.goForward();
  await show(page, "function");
  await expect(page.getByTestId("area-AREA_A")).toBeChecked();
});

// L10. Changing the language changes labels and no other state.
test("L10: changing the language keeps the view", async ({ page }) => {
  await open(page);
  await setSlider(page, 3000);
  await show(page, "function");
  await pickArea(page, "AREA_A");
  await page.getByTestId("lang-switch").click();
  await expect(page.locator("html")).toHaveAttribute("lang", "ja");
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-hour", "3000");
  expect(new URL(page.url()).searchParams.get("area")).toBe("AREA_A");
  expect(new URL(page.url()).searchParams.get("t")).toBe("3000");
});

// L11. Hover highlights and writes nothing.
test("L11: hovering the map writes no state and no URL change", async ({ page }) => {
  await open(page);
  const url = page.url();
  const px = await page.evaluate(() => window.__pgdtMap!.project([136.7, 34.3]));
  await page.mouse.move(px[0], px[1], { steps: 5 });
  await page.waitForTimeout(300);
  expect(page.url()).toBe(url);
  await expect(page.getByTestId("map-region")).not.toHaveAttribute("data-selected", "AREA_B/S06");
});

// L13. Keyboard only: reach a station, then step the cursor.
test("L13: keyboard reaches a station and steps the cursor", async ({ page }) => {
  await open(page);
  await page.getByRole("application").focus();
  await page.keyboard.press("ArrowRight");
  await page.keyboard.press("ArrowRight");
  const map = page.getByTestId("map-region");
  await expect(map).not.toHaveAttribute("data-selected", "");
  const hour = await cursorHour(page);
  await page.getByTestId("cursor-slider").focus();
  await page.keyboard.press("ArrowRight");
  await expect.poll(() => cursorHour(page)).toBe(hour + 1);
  await expect(map).toHaveAttribute("data-hour", String(hour + 1));
});

// L14. On a phone, switching region keeps the pinned cursor and the state.
test("L14: on a phone, switching region keeps the cursor and the selection", async ({ page }, info) => {
  test.skip(info.project.name !== "phone");
  await open(page);
  await setSlider(page, 3000);
  const focus = await page.getByTestId("map-region").getAttribute("data-selected");
  await show(page, "function");
  await show(page, "display");
  // The sheet's time row writes the time on a phone; the time panel under it does not repeat it.
  await expect(page.getByTestId("phone-hour")).toBeVisible();
  expect(await cursorHour(page)).toBe(3000);
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", focus!);
});

test("flagged stations stay visible and searchable but never lead the ranking or the opening", async ({ page }) => {
  await open(page);
  await show(page, "display");
  // The opening station is eligible, and the ranking's values come from the eligible set only (a flagged station is 60 MW lower than any other).
  await expect(page.getByTestId("flagged")).toHaveCount(0);
  // The ranking draws only the served share of counted stations, a percentage, never an MW sum, so a flagged station cannot reach it.
  for (const v of await page.getByTestId("ranking").locator("li span.tabular-nums").allInnerTexts())
    expect(v).toMatch(/^(—|\d{1,3}%)$/);
  // Since decision 0038 a signed-in member is told the reason: the unit with no series of its own, served as series-shared (area A, the eighth), and the unit with
  // negative total demand (area B, the sixth) are both flagged, each with its reason. A station compared with its own measurement is counted, so it is not flagged.
  await show(page, "map");
  await page.getByTestId("map-search-input").fill("AREA_A/S08");
  await page.getByTestId("map-search-result").first().click();
  // The mark and its reason are the KPI strip's, behind its info button at every width; the inspector repeats neither.
  const reason = async () => {
    const button = page.getByTestId("strip-not-counted-info-button");
    await button.click();
    const text = await page.getByTestId("strip-not-counted-info-popover").innerText();
    // Closed by the button again: Escape on a tablet or a phone also closes the drawer and the selection with it.
    await button.click();
    return text;
  };
  await expect(page.getByTestId("strip-not-counted")).toBeVisible();
  // The sentence that names the reason is the product manager's row for the code; this test holds to what is true with or without that row: the strip says the station is not counted.
  expect(await reason()).toContain("Not among the counted substations");
  // The reason is said in a copy row, never as the code.
  expect(await reason()).not.toMatch(/series-shared|negative-demand/);
  await show(page, "map");
  await backInView(page);
  const px = await projectStable(page, [136.7, 34.3]);
  await page.mouse.click(px[0], px[1]);
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", "AREA_B/S06");
  const second = await reason();
  expect(second).toContain("Not among the counted substations");
  expect(second).toContain("estimated total demand is below zero");
  // Never a measured value, and never an identifier, beside it.
  expect(await page.getByTestId("inspector-frame").innerText()).not.toMatch(/stage2_|pvaware|truth|answer key/i);
});

// A double-click on the bar's right part, away from the handles (44 px targets on a phone).
const resetByDoubleClick = async (page: import("@playwright/test").Page) => {
  const bed = (await page.getByTestId("window-track-bed").boundingBox())!;
  await page.mouse.dblclick(bed.x + bed.width * 0.9, bed.y + 12);
};

test("the month bar names the year's months, and the span being dragged is drawn until the button is released", async ({
  page,
}) => {
  await open(page);
  await timeOnPhone(page);
  await show(page, "time");
  // The phone's row thins the labels to every third month. Under the open time dock the chart above names the whole year's months, so the bar leaves its row out (Zetrach-Solution/power-grid-dt-history#1813).
  const docked = (await page.getByTestId("time-region").getAttribute("data-dock")) === "open";
  const labels = page.viewportSize()!.width < 640 ? 4 : 12;
  await expect(page.getByTestId("year-months").locator("span")).toHaveCount(docked ? 0 : labels);
  const box = await monthBarBox(page);
  await page.mouse.move(box.x + box.width * 0.3, box.y + box.height / 2);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.5, box.y + box.height / 2, { steps: 5 });
  // While the button is held the span is drawn; on release the window is set and the brush is gone.
  await expect(page.getByTestId("window-brush")).toBeVisible();
  await page.mouse.up();
  await expect(page.getByTestId("window-brush")).toHaveCount(0);
  await expect(page.getByTestId("window-label")).toBeVisible();
  // Under a window the chart names days, and the bar names the year's months.
  await expect(page.getByTestId("year-months").locator("span")).toHaveCount(labels);
  // A double-click on the bar goes back to the whole year.
  await resetByDoubleClick(page);
  await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", "");
  // The brush works again after a reset, by a double-click and by Escape: the bar starts no native drag that would cancel the pointer.
  for (const reset of ["dblclick", "escape"] as const) {
    const again = await monthBarBox(page);
    await page.mouse.move(again.x + again.width * 0.2, again.y + again.height / 2);
    await page.mouse.down();
    await page.mouse.move(again.x + again.width * 0.6, again.y + again.height / 2, { steps: 6 });
    await page.mouse.up();
    await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", /^\d+,\d+$/);
    if (reset === "dblclick") await resetByDoubleClick(page);
    else await page.keyboard.press("Escape");
    await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", "");
  }
});

test("every unit in the bundle can be reached, as a polygon, as a point or by search, and each says how it is shown", async ({
  page,
}) => {
  // It walks every unit in the bundle, waiting for the map to settle at each; with twelve workers sharing the machine that exceeds the default 30 s, and the
  // page closing under it showed up as the map handle being undefined. On the CI pool it ran past 120 s when the shards loaded the host: three times the
  // configured budget, which is larger in CI.
  test.slow();
  await open(page);
  await show(page, "map");
  const map = page.getByTestId("map-region");
  // The fixture lays the units on a grid: area a, unit i at (135 + 1.4a + 0.3(i mod 4), 34 + 0.3 floor(i / 4)).
  for (let a = 0; a < 3; a++)
    for (let i = 0; i < 16; i++) {
      if (a === 1 && i === 15) continue; // AREA_B/S16 has null geometry: nothing is drawn, search finds it (below)
      // A pick opens the tablet's drawer over the map; the next tile is clicked with the map in view again.
      await show(page, "map");
      const px = await projectStable(page, [135 + 1.4 * a + 0.3 * (i % 4), 34 + 0.3 * Math.floor(i / 4)]);
      const key = `AREA_${"ABC"[a]}/S${String(i + 1).padStart(2, "0")}`;
      // A tile under the open legend, the toolbar or the search box (they are opaque where they are drawn) is reached by search, as a person would; every other tile by a click on the map.
      const covered = await page.evaluate(
        ([x, y]) =>
          !!document
            .elementFromPoint(x!, y!)
            ?.closest(
              '[data-testid="map-legend"], [data-testid="map-toolbar"], [data-testid="map-search"], [data-testid="map-legend-chip"]',
            ),
        px,
      );
      // The unit with no outline draws nothing, so only search reaches it.
      if (covered || key === "AREA_C/S10") {
        const input = page.getByTestId("map-search-input");
        await input.fill(key.slice(key.indexOf("/") + 1));
        await page.locator(`[data-testid="map-search-result"][data-key="${key}"]`).click();
        await backInView(page);
      } else await page.mouse.click(px[0], px[1]);
      await expect(map).toHaveAttribute("data-selected", key);
    }
  // On the station dots (the net-flow map's default) the unit with no outline has no dot either: a click where it stands does not select it (#305).
  await show(page, "map");
  const bare = await projectStable(page, [135 + 1.4 * 2 + 0.3 * (9 % 4), 34 + 0.3 * Math.floor(9 / 4)]);
  await page.mouse.click(bare[0], bare[1]);
  await expect(map).not.toHaveAttribute("data-selected", "AREA_C/S10");
  // The unit with no outline (AREA_C/S10) says so on its card; a unit with an outline does not.
  await page.getByTestId("map-search-input").fill("AREA_C/S10");
  await page.getByTestId("map-search-result").first().click();
  await expect(map).toHaveAttribute("data-selected", "AREA_C/S10");
  await show(page, "display");
  // The unit is drawn as nothing but a ring while selected, and its card says in the product manager's words that it has no estimated service area and is not drawn.
  await expect(page.getByTestId("no-outline")).toHaveText(
    SERVED_COPY["workbench-controls"]!.en["Station, no service area"]!,
  );
  await expect(page.getByTestId("inspector-frame")).not.toContainText("drawn as a point");
  await show(page, "map");
  // The unit with null geometry (AREA_B/S16) is not on the map; search reaches it and its card says it is not drawn.
  await page.getByTestId("map-search-input").fill("AREA_B/S16");
  await page.getByTestId("map-search-result").first().click();
  await expect(map).toHaveAttribute("data-selected", "AREA_B/S16");
  await show(page, "display");
  await expect(page.getByTestId("not-drawn")).toContainText("not drawn");
  await expect(page.getByTestId("no-outline")).toHaveCount(0);
  await show(page, "map");
  const other = await projectStable(page, [135, 34]);
  await page.mouse.click(other[0], other[1]);
  await show(page, "display");
  await expect(page.getByTestId("no-outline")).toHaveCount(0);
});

test("an area chosen after a search pick keeps the map on the area when the sheet resizes it, and a tap there selects", async ({
  page,
}) => {
  await open(page);
  await page.getByTestId("map-search-input").fill("AREA_A/S01");
  await page.locator('[data-testid="map-search-result"][data-key="AREA_A/S01"]').click();
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", "AREA_A/S01");
  // The area fits the map away from the picked station. Showing the map again changes its height on a phone (the sheet goes back to its peek), and that re-measure must not pull the
  // camera back to the station picked before the fit (#353). Area C's units lie in 137.8 to 138.7 east, 34 to 34.9 north.
  await show(page, "function");
  await pickArea(page, "AREA_C");
  await show(page, "map");
  await expect
    .poll(async () => {
      const [w, s, e, n] = await page.evaluate(() => window.__pgdtMap!.bounds());
      const [cx, cy] = [(w + e) / 2, (s + n) / 2];
      return cx > 137.8 && cx < 138.7 && cy > 34 && cy < 34.9;
    })
    .toBe(true);
  const [px, py] = await projectStable(page, [138.1, 34.3]);
  await page.mouse.click(px, py);
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", "AREA_C/S06");
});

test("search selects a station, with or without an outline", async ({ page }) => {
  await open(page);
  const input = page.getByTestId("map-search-input");
  await input.fill("S10");
  const hit = page.locator('[data-testid="map-search-result"][data-key="AREA_C/S10"]');
  await expect(hit).toBeVisible();
  await hit.click();
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", "AREA_C/S10");
  await input.fill("zzzz-no-such");
  await expect(page.getByTestId("map-search-none")).toBeVisible();
  await input.fill("Substation A-02");
  await input.press("Enter");
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", /AREA_A\//);
  await expect(page.getByTestId("no-outline")).toHaveCount(0);
});

test("each area row shows its served share below zero as a bar and a percentage", async ({ page }) => {
  await page.goto("/map?lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible();
  await byArea(page);
  // Every area carries the share the data side served: a percentage between 0 and 100 and a bar of that width.
  const rows = page.getByTestId("ranking-row");
  await expect(rows).toHaveCount(3);
  for (const row of await rows.all()) {
    const pct = Number((await row.locator("span.tabular-nums").innerText()).replace("%", ""));
    expect(pct).toBeGreaterThanOrEqual(0);
    expect(pct).toBeLessThanOrEqual(100);
    const width = await row.locator("span[style]").evaluate((n) => (n as HTMLElement).style.width);
    expect(Math.abs(parseFloat(width) - pct)).toBeLessThan(0.5);
  }
  await expect(page.getByTestId("ranking")).not.toContainText(/MW/);
  // A frame is written only where PGDT_FRAMES_DIR names a folder; by default the run writes nothing outside the build.
  if (process.env.PGDT_FRAMES_DIR)
    await page.getByTestId("ranking").screenshot({ path: `${process.env.PGDT_FRAMES_DIR}/area-frame-share.png` });
});

test("the map's notes about stations it does not draw are counts from the build, under the map on every width", async ({
  page,
}) => {
  await open(page);
  // On a phone the notes are rows in the legend's body, reached from its chip; elsewhere they are a note under the map.
  if (page.viewportSize()!.width >= 640) await show(page, "map");
  // The legend starts closed on a phone and on a canvas under 560 px tall (a tablet's); its notes are rows in its body.
  await openKey(page);
  // The two notes are under one collapsed row in the legend, with the count the page adds (one with no service area, one with no location).
  await expect(page.getByTestId("map-notes-summary")).toHaveText(
    SERVED_COPY["grid-web"]!.en["Map note, not drawn, all"]!.replace("{n}", "2"),
  );
  await openNotes(page);
  await expect(page.getByTestId("map-note-unplaced-chip")).toHaveCount(0);
  // A substation with no estimated service area draws no mark and has no legend row; there is no point row and no point note.
  await expect(page.getByTestId("map-note-points")).toHaveCount(0);
  await expect(page.getByTestId("legend-mark-point")).toHaveCount(0);
  // The count is a note under the map on every width, never behind a tap, from the build's geometry: one unit here, so the singular row.
  await expect(page.getByTestId("map-note-no-area")).toBeVisible();
  await expect(page.getByTestId("map-note-no-area")).toHaveText(
    SERVED_COPY["grid-web"]!.en["Map note, no service area_one"]!.replace("{n_points}", "1"),
  );
  await expect(page.getByTestId("map-note-no-area-chip")).toHaveCount(0);
  await expect(page.getByTestId("map-note-unplaced")).toBeVisible();
  // The wording is the product manager's row, with the count filled in; the test does not retype it.
  const rows = SERVED_COPY["grid-web"]!.en;
  await expect(page.getByTestId("map-note-unplaced")).toHaveText(
    rows["Map note, not drawn_one"]!.replace("{n_unplaced}", "1"),
  );
});

test("an internal build draws no point note", async ({ page }) => {
  await open(page, "/map?lang=en&audience=internal");
  await expect(page.getByTestId("map-note-points")).toHaveCount(0);
});

for (const lang of ["en", "ja"] as const)
  test(`the search list tags a substation that is not on the map, for either reason, and only that: ${lang}`, async ({
    page,
  }) => {
    const tag = SERVED_COPY["workbench-controls"]![lang]!["Search, tag, not on the map"]!;
    await open(page, `/map?lang=${lang}`);
    await show(page, "map");
    // AREA_C/S10 has no outline (drawn as nothing); AREA_B/S16 has neither outline nor coordinates; AREA_A/S09 is drawn.
    for (const [key, tagged] of [
      ["AREA_C/S10", true],
      ["AREA_B/S16", true],
      ["AREA_A/S09", false],
    ] as const) {
      await page.getByRole("combobox").fill(key);
      const hit = page.locator(`[data-testid="map-search-result"][data-key="${key}"]`);
      await expect(hit).toHaveCount(1);
      await expect(hit.getByTestId("map-search-not-on-map")).toHaveCount(tagged ? 1 : 0);
      if (tagged) await expect(hit.getByTestId("map-search-not-on-map")).toHaveText(tag);
    }
  });

test("on a phone the net-flow map's not-drawn notes are rows in the legend's body, not in the sheet", async ({
  page,
}, info) => {
  test.skip(info.project.name !== "phone", "the 390 px width is the phone's");
  await page.setViewportSize({ width: 390, height: 844 });
  await open(page, "/map?lang=en");
  // The sheet holds none of them at any snap; the legend chip opens them.
  await expect(page.getByTestId("dock-inspector").getByTestId("map-note-no-area")).toHaveCount(0);
  await openKey(page);
  await openNotes(page);
  const note = page.getByTestId("legend-notes").getByTestId("map-note-no-area");
  await expect(note).toBeVisible();
  await expect(note).toHaveText(
    SERVED_COPY["grid-web"]!.en["Map note, no service area_one"]!.replace("{n_points}", "1"),
  );
  await expect(page.getByTestId("map-note-unplaced")).toHaveText(
    SERVED_COPY["grid-web"]!.en["Map note, not drawn_one"]!.replace("{n_unplaced}", "1"),
  );
  // Inside the screen, whole.
  const n = (await note.boundingBox())!;
  expect(n.y + n.height).toBeLessThanOrEqual(844);
  expect(n.x + n.width).toBeLessThanOrEqual(390);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});
