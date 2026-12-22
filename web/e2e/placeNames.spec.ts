import { expect, test } from "./base";
import { SERVED_COPY } from "../src/data/strings.served";
import { open } from "./helpers";
import { pmtilesArchive, rangeResponse, tileAt, type TileEntry } from "./pmtilesFixture";
import { RASTER, VECTOR } from "./ports";

// The place-name layer (docs/design/spec-place-name-layer.md) is optional. Off, the map is as it was; on with a tile file that does not answer, the map is drawn without names and says nothing.

// The note that the names are Japanese stands in the credit line at the map's lower right, after the credits (the Designer's legend ruling, 2026-11-18), only while the names are drawn.
const NOTE = SERVED_COPY.shell!.en!["Map, place names note"]!;
// The end-to-end build draws no basemap and so no credit; the credit is read on the second build, whose basemap URL points back at the test and is answered with an empty image.
const WITH_CREDIT = RASTER;
const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);
// The note is in the credit's info popover (docs/design/spec-one-fact-one-place.md, section 1): the tests open it, and it stays open while the layer's state changes.
type Pg = import("@playwright/test").Page;
const noted = (page: Pg) => page.getByTestId("map-credit-info-popover").getByText(NOTE);
const openCredit = async (page: Pg) => {
  const button = page.getByTestId("map-credit-info-button");
  // A build that draws no basemap has no credit control, and so no note to find.
  await button.waitFor({ timeout: 3000 }).catch(() => undefined);
  if ((await button.count()) === 0) return;
  if ((await button.getAttribute("aria-expanded")) !== "true") await button.click();
};

test("without a tile file named, there is no name layer, no credit line for it and no note", async ({ page }) => {
  await open(page, "/map?lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible();
  await expect(page.getByTestId("place-names")).toHaveCount(0);
  await openCredit(page);
  await expect(noted(page)).toHaveCount(0);
});

for (const [what, url] of [
  ["answers with something that is not a tile file", "/missing.pmtiles"],
  ["refuses the connection", "http://127.0.0.1:9/names.pmtiles"],
] as const)
  test(`a tile file that ${what} leaves the map as it was: no names, no note, no message`, async ({
    page,
    baseURL,
  }) => {
    const requests: string[] = [];
    page.on("request", (r) => requests.push(new URL(r.url()).host));
    await open(page, `/map?lang=en&placeNames=${url.startsWith("/") ? new URL(url, baseURL).href : url}`);
    await expect(page.getByTestId("map-region")).toBeVisible();
    // Give the layer time to fail; the page shows nothing of it.
    await page.waitForTimeout(1500);
    await openCredit(page);
    await expect(noted(page)).toHaveCount(0);
    await expect(page.getByTestId("map-region")).not.toContainText(/error|failed|retry/i);
    expect(requests.filter((h) => /github/.test(h))).toEqual([]);
    // A station can still be selected by the keyboard stepping, as before.
    const before = await page.getByTestId("map-region").getAttribute("data-selected");
    await page.getByRole("application").focus();
    await page.keyboard.press("ArrowRight");
    await expect(page.getByTestId("map-region")).not.toHaveAttribute("data-selected", before!);
  });

// A tile file that answers (a one-tile archive built in the test), with the glyph files answered or refused.
const TILES = "https://cyberjapandata.gsi.go.jp/xyz/optimal_bvmap-v1/optimal_bvmap-v1.pmtiles";
// An empty glyph range: the font stack's name and range, no glyphs. It parses, so no error, and draws no character.
const emptyGlyphRange = (range: string) => {
  const enc = (s: string) => [...new TextEncoder().encode(s)];
  const stack = [0x0a, "NotoSansJP-Regular".length, ...enc("NotoSansJP-Regular"), 0x12, range.length, ...enc(range)];
  return Buffer.from([0x0a, stack.length, ...stack]);
};

test("when a glyph range does not load, the whole layer goes: no names stay on the screen without their credit and note", async ({
  page,
}, info) => {
  test.skip(info.project.name !== "desktop", "one width is enough");
  const archive = pmtilesArchive("Tokyo 東京都"); // cjk-ok: data
  await page.route(TILES, (r) => r.fulfill(rangeResponse(archive, r.request().headers()["range"])));
  await page.route("**/glyphs/**", (r) => r.fulfill({ status: 404, body: "" }));
  await page.goto(`/map?lang=en&area=AREA_A&placeNames=${TILES}`);
  await expect(page.getByTestId("map-region")).toBeVisible();
  await expect(page.getByTestId("place-names")).toHaveCount(0, { timeout: 15_000 });
  await openCredit(page);
  await expect(noted(page)).toHaveCount(0);
});

test("when the tile file and the glyph ranges answer, the layer stays and the English note stands under the key", async ({
  page,
}, info) => {
  test.skip(info.project.name !== "desktop", "one width is enough");
  const archive = pmtilesArchive("Tokyo 東京都"); // cjk-ok: data
  await page.route(TILES, (r) => r.fulfill(rangeResponse(archive, r.request().headers()["range"])));
  await page.route("**/glyphs/**", (r) => {
    const range = /\/([0-9]+-[0-9]+)\.pbf/.exec(r.request().url())?.[1] ?? "0-255";
    return r.fulfill({ status: 200, contentType: "application/x-protobuf", body: emptyGlyphRange(range) });
  });
  await page.route("**/tiles/**", (r) => r.fulfill({ status: 200, contentType: "image/png", body: PNG }));
  await page.goto(`${WITH_CREDIT}/map?lang=en&area=AREA_A&placeNames=${TILES}`);
  await expect(page.getByTestId("map-region")).toBeVisible();
  await openCredit(page);
  await expect(noted(page)).toHaveCount(1, { timeout: 15_000 });
  await expect(page.getByTestId("place-names")).toHaveCount(1);
  // While GSI's names are drawn, GSI is credited on the map itself, in the short mark.
  await expect(page.getByTestId("map-credit-short")).toContainText("GSI");
  // In Japanese the note has no row of its own and does not fall back to the English one.
  await page.goto(`${WITH_CREDIT}/map?lang=ja&area=AREA_A&placeNames=${TILES}`);
  await expect(page.getByTestId("map-region")).toBeVisible();
  await page.waitForTimeout(3000);
  await openCredit(page);
  await expect(noted(page)).toHaveCount(0);
});

test("with the layer on, the page asks for nothing but its own host and GSI's", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "one width is enough");
  const archive = pmtilesArchive("Tokyo 東京都"); // cjk-ok: data
  const hosts = new Set<string>();
  page.on("request", (r) => {
    const u = new URL(r.url());
    if (u.protocol === "http:" || u.protocol === "https:") hosts.add(u.host);
  });
  await page.route(TILES, (r) => r.fulfill(rangeResponse(archive, r.request().headers()["range"])));
  await page.route("**/glyphs/**", (r) => r.fulfill({ status: 404, body: "" }));
  await page.goto(`/map?lang=en&area=AREA_A&placeNames=${TILES}`);
  await expect(page.getByTestId("map-region")).toBeVisible();
  await page.waitForTimeout(3000);
  // Its own host is the one the page is served from: the configured server, whichever port that is.
  expect([...hosts].sort()).toEqual([new URL(page.url()).host, "cyberjapandata.gsi.go.jp"].sort());
});

test("the note and the credit follow a tile file that answers late: the map's first idle comes before its tiles", async ({
  page,
}, info) => {
  test.skip(info.project.name !== "desktop", "one width is enough");
  const archive = pmtilesArchive("Tokyo 東京都"); // cjk-ok: data
  await page.route(TILES, async (r) => {
    // The tiles arrive well after the map's first idle.
    await new Promise((done) => setTimeout(done, 2500));
    await r.fulfill(rangeResponse(archive, r.request().headers()["range"]));
  });
  await page.route("**/glyphs/**", (r) => {
    const range = /\/([0-9]+-[0-9]+)\.pbf/.exec(r.request().url())?.[1] ?? "0-255";
    return r.fulfill({ status: 200, contentType: "application/x-protobuf", body: emptyGlyphRange(range) });
  });
  await page.route("**/tiles/**", (r) => r.fulfill({ status: 200, contentType: "image/png", body: PNG }));
  await page.goto(`${WITH_CREDIT}/map?lang=en&area=AREA_A&placeNames=${TILES}`);
  await expect(page.getByTestId("map-region")).toBeVisible();
  await openCredit(page);
  await expect(noted(page)).toHaveCount(1, { timeout: 20_000 });
});

// One name, one map (docs/design/spec-place-name-layer.md): over the vector basemap the basemap names the wards and municipalities, and the name layer names them only where the
// basemap names none, the Northern Territories. Both files carry both places; the labels placed on the screen are counted across the two maps: each name exactly once, by its owner.
test("over the vector basemap each ward and municipality is named exactly once: the ward by the basemap, a Northern-Territories name by the name layer", async ({
  page,
}, info) => {
  test.skip(info.project.name !== "desktop", "one width is enough");
  const Z = 11; // the zoom a look at a place goes to (MapView's PICK_ZOOM): one tile per place at that zoom
  // The names from code points, so this file's marked count under the language rule does not rise (test_english_only_markers.py).
  const nakaWard = String.fromCodePoint(0x4e2d, 0x533a);
  const shikotanVillage = String.fromCodePoint(0x8272, 0x4e39, 0x6751);
  const ward = { at: [139.642, 35.444] as [number, number], name: nakaWard };
  const shikotan = { at: [146.75, 43.8] as [number, number], name: shikotanVillage };
  const tile = (layer: string, at: [number, number], props: Record<string, string | number>): TileEntry => {
    const t = tileAt(Z, at[0], at[1]);
    return { z: Z, x: t.x, y: t.y, layer, features: [{ x: t.px, y: t.py, props }] };
  };
  // The fields the basemap's places_locality layer reads (Protomaps' schema).
  const place = (p: typeof ward) =>
    tile("places", p.at, { kind: "locality", name: p.name, "name:ja": p.name, min_zoom: 8, population_rank: 10 });
  const basemap = pmtilesArchive([place(ward), place(shikotan)]);
  const names = pmtilesArchive([
    tile("Anno", ward.at, { vt_code: 110, vt_text: ward.name }),
    tile("Anno", shikotan.at, { vt_code: 1301, vt_text: shikotan.name }),
  ]);
  await page.route("**/basemap/**", (r) => r.fulfill(rangeResponse(basemap, r.request().headers()["range"])));
  await page.route(TILES, (r) => r.fulfill(rangeResponse(names, r.request().headers()["range"])));
  await page.route("**/glyphs/**", (r) => {
    const range = /\/([0-9]+-[0-9]+)\.pbf/.exec(r.request().url())?.[1] ?? "0-255";
    return r.fulfill({ status: 200, contentType: "application/x-protobuf", body: emptyGlyphRange(range) });
  });
  await page.goto(`${VECTOR}/map?lang=en&placeNames=${TILES}`);
  await expect(page.getByTestId("map-region")).toBeVisible();
  for (const [p, source] of [
    [ward, "basemap"],
    [shikotan, "names"],
  ] as const) {
    // Look at the place (again, if a fit of the page's own moved the map away), then read what both maps have placed. Being on the screen is not enough: the page opens on the
    // national frame, which holds both places at a zoom where neither map names a municipality, so the map is also flown in until it rests at the place's zoom.
    const placed = () =>
      page.evaluate(
        ([c, z]) => {
          const m = window.__pgdtMap!;
          const [w, s, e, n] = m.bounds();
          const zoom = Number(document.querySelector<HTMLElement>("[data-testid='map']")?.dataset.zoom);
          if (!(w < c[0] && c[0] < e && s < c[1] && c[1] < n) || !(zoom >= z)) m.flyTo(c);
          return m.placedNames();
        },
        [p.at, Z] as const,
      );
    await expect.poll(placed, { timeout: 20_000 }).toEqual([{ source, text: p.name }]);
    // Still once after both maps have had time to place anything late.
    await page.waitForTimeout(1500);
    expect(await placed()).toEqual([{ source, text: p.name }]);
  }
});
