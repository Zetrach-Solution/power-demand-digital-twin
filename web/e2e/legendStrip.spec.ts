import { expect, test } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { MAP_MARKS } from "../src/lib/legendMarks";
import { allAreas, mapArrives, open, openAllSymbols, openKey, pickArea, setSlider, show } from "./helpers";

// The legend names every mark in view and no other; the controls column holds controls only; the finding strip is drawn only from its copy rows.

test("the controls column holds controls only: the share by area is a result in the display region", async ({
  page,
}) => {
  // Nothing selected: the bars are the national and area Profile's.
  await page.goto("/map?lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible();
  await show(page, "function");
  await expect(page.getByTestId("function-region")).toBeVisible();
  await expect(page.getByTestId("function-region").getByTestId("ranking")).toHaveCount(0);
  await expect(page.getByTestId("function-region").getByTestId("ranking-note")).toHaveCount(0);
  // The bars are the Profile's result block; the controls column never holds them.
  await show(page, "display");
  await expect(page.getByTestId("profile-bars").getByTestId("ranking")).toBeVisible();
});

test("the headroom legend rows are its mark kinds, one each; the rows in view are those the map draws", async ({
  page,
}) => {
  const walk = async (path: string, kinds: readonly string[]) => {
    await page.goto(path);
    await expect(page.getByTestId("map-region")).toBeVisible();
    await openKey(page);
    const ids = async () =>
      await page
        .getByTestId("legend-marks")
        .locator("li")
        .evaluateAll((els) => els.map((e) => e.getAttribute("data-testid")!.replace("legend-mark-", "")));
    const inView = await ids();
    for (const id of inView) expect(kinds, `${path}: ${id} is a mark kind`).toContain(id);
    // "All symbols" lists every kind, in the table's order, and the rows in view are among them.
    await page.getByTestId("legend-all-symbols").click();
    // The ring of stations sent from the grid is listed only while such a set is on the map, and the ring of a what-if
    // run's screened stations only while its table is open (whatIfSites.spec.ts lists it there).
    // The long-feeder mark is an opt-in layer (off by default), so it is not listed either.
    expect(await ids()).toEqual(kinds.filter((k) => k !== "from-list" && k !== "screened" && k !== "long-feeder"));
    for (const id of inView) expect(kinds).toContain(id);
  };
  await walk("/map?layer=headroom&lang=en", MAP_MARKS.headroom);
});

test("the KPI strip keeps its height and the map keeps its place while the cursor is scrubbed", async ({
  page,
}, info) => {
  test.skip(info.project.name === "phone", "a phone draws no KPI strip: the sheet carries the KPI row");
  await open(page, "/map?lang=en");
  const strip = page.getByTestId("frame-scope-bar");
  await expect(strip).toBeVisible();
  const h0 = (await strip.boundingBox())!.height;
  const y0 = (await page.getByTestId("map-canvas-area").boundingBox())!.y;
  for (const hour of [100, 2000, 5000, 8000]) {
    await setSlider(page, hour);
    await expect(page.getByTestId("map-region")).toHaveAttribute("data-hour", String(hour));
    expect((await strip.boundingBox())!.height).toBe(h0);
    expect((await page.getByTestId("map-canvas-area").boundingBox())!.y).toBe(y0);
  }
  // The net-flow page draws no sentence bar and no build date over the map.
  await expect(page.getByTestId("finding-strip")).toHaveCount(0);
});

test("the headroom key counts the chosen area from the map served for it, not the national figure", async ({
  page,
}) => {
  await page.goto("/map?layer=headroom&lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible();
  const data = createFixtureData("member");
  const bundle = await data.getBundle();
  const map = (await data.getHeadroomMap("reverse"))!;
  // The expected count is the map's own: units of the area whose served value is absent (the data side's map_counts over that slice).
  const inArea = (area: string) => {
    let n = 0;
    let none = 0;
    bundle.units.forEach((u, i) => {
      if (u.area !== area) return;
      n++;
      if (Number.isNaN(map.values[i] ?? Number.NaN)) none++;
    });
    return { n, none };
  };
  const area = bundle.areas[0]!;
  const want = inArea(area);
  expect(want.n).toBeGreaterThan(0);
  await show(page, "function");
  await pickArea(page, area);
  await show(page, "map");
  const text = SERVED_COPY["workbench-controls"]!.en["Legend, no value, generation side"]!.replace(
    "{excluded}",
    String(want.none),
  ).replace("{total}", String(want.n));
  await openAllSymbols(page);
  await expect(page.getByTestId("legend-no-value-count")).toHaveText(text);
  // Back to every area: the country scope is the served map's own counts (units and units without a value), the same lists the map is drawn from.
  await show(page, "function");
  await allAreas(page);
  await show(page, "map");
  const counts = map.counts!;
  await expect(page.getByTestId("legend-no-value-count")).toHaveText(
    SERVED_COPY["workbench-controls"]!.en["Legend, no value, generation side"]!.replace(
      "{excluded}",
      String(counts.withoutValue),
    ).replace("{total}", String(counts.units)),
  );
});

test("stations sent from the grid add one legend row, in the PM's words, only while they are on the map", async ({
  page,
}, info) => {
  test.skip(info.project.name === "phone", "the select-all box is the table's; a phone ticks cards one by one");
  const row = (lang: "en" | "ja", key: string) => SERVED_COPY["workbench-controls"]![lang][key]!;
  await page.goto("/data/stations?lang=en");
  await expect(page.getByTestId("station-grid")).toBeVisible();
  await page.getByTestId("grid-select-all").check();
  await page.getByTestId("grid-show-on-map").click();
  await mapArrives(page);
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-shown", /^[1-9]/);
  await openKey(page);
  await expect(page.getByTestId("legend-mark-from-list")).toBeVisible();
  await expect(page.getByTestId("legend-from-list-short")).toHaveText(row("en", "Legend mark, from the list, short"));
  await page.getByTestId("legend-all-symbols").click();
  await expect(page.getByTestId("legend-from-list")).toHaveText(row("en", "Legend mark, from the list"));
  // Switching the language words the row again in place.
  await page.getByTestId("lang-switch").click();
  await expect(page.getByTestId("legend-from-list")).toHaveText(row("ja", "Legend mark, from the list"));
});
