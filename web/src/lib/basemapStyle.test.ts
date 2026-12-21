import { validateStyleMin } from "@maplibre/maplibre-gl-style-spec";
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { hslTripletToRgb, type Rgb } from "./color";
import { contrast } from "./noValueTile";
import {
  ABROAD_MINZOOM,
  ABROAD_TEXT_OPACITY,
  basemapStyle,
  flavorFor,
  MAP_TOKENS,
  BASEMAP_CREDIT,
  OSM_CREDIT,
  PROTOMAPS_CREDIT,
  type MapColours,
} from "./basemapStyle";
import { JAPAN_OUTLINE, NORTHERN_TERRITORIES } from "./japanOutline";

const colours = (seed: string): MapColours =>
  Object.fromEntries(
    Object.keys(MAP_TOKENS).map((k, i) => [k, `#${seed}${i}${seed}`.slice(0, 7)]),
  ) as unknown as MapColours;
const opts = (theme: "light" | "dark") => ({
  pmtilesUrl: "/basemap/japan.pmtiles",
  glyphs: "/glyphs/{fontstack}/{range}.pbf",
  theme,
  colours: colours(theme === "dark" ? "1a" : "e0"),
  font: "NotoSansJP-Regular",
});

describe("the vector basemap's style", () => {
  it("reads one self-hosted PMTiles source, carries the ODbL credit, and draws text from our own glyphs", () => {
    const s = basemapStyle(opts("light"));
    expect(Object.keys(s.sources)).toEqual(["protomaps"]);
    expect(s.sources.protomaps).toMatchObject({
      type: "vector",
      url: "pmtiles:///basemap/japan.pmtiles",
      attribution: BASEMAP_CREDIT,
    });
    expect(BASEMAP_CREDIT).toContain("OpenStreetMap contributors");
    expect(BASEMAP_CREDIT).toContain("Protomaps");
    expect(BASEMAP_CREDIT).toContain(OSM_CREDIT);
    expect(BASEMAP_CREDIT).toContain(PROTOMAPS_CREDIT);
    expect(s.glyphs).toBe("/glyphs/{fontstack}/{range}.pbf");
    // No third-party host anywhere in the style.
    expect(JSON.stringify(s)).not.toMatch(/https?:\/\/(?!www\.openstreetmap\.org\/copyright|protomaps\.com)/);
  });

  it("leaves out points of interest and house numbers, and every layer reads the one source", () => {
    const s = basemapStyle(opts("light"));
    expect(s.layers.length).toBeGreaterThan(20);
    expect(s.layers.some((l) => /^pois|address/.test(l.id))).toBe(false);
    for (const l of s.layers) if ("source" in l) expect(l.source).toBe("protomaps");
    const fonts = s.layers.flatMap((l) => (l.type === "symbol" ? JSON.stringify(l.layout?.["text-font"] ?? []) : []));
    expect(fonts.every((f) => !/Noto Sans (Regular|Medium|Italic)/.test(f))).toBe(true);
  });

  it("takes its colours from the tokens, and the two themes are two palettes", () => {
    const c = colours("e0");
    const f = flavorFor("light", c, "NotoSansJP-Regular");
    expect(f.water).toBe(c.water);
    expect(f.earth).toBe(c.land);
    expect(f.highway).toBe(c.road);
    expect(f.city_label).toBe(c.label);
    expect(f.city_label_halo).toBe(c.labelHalo);
    const light = JSON.stringify(basemapStyle(opts("light")).layers);
    const dark = JSON.stringify(basemapStyle(opts("dark")).layers);
    expect(light).not.toBe(dark);
    expect(light).toContain(colours("e0").water);
    expect(dark).toContain(colours("1a").water);
  });
});

describe("place labels outside Japan", () => {
  const places = basemapStyle(opts("light")).layers.filter((l) => /^places_/.test(l.id));
  it("every place layer of Japan keeps the flavour's look and is limited to the outline; its twin for other countries starts at zoom 7, smaller and muted", () => {
    const home = places.filter((l) => !l.id.endsWith("_abroad"));
    const abroad = places.filter((l) => l.id.endsWith("_abroad"));
    expect(home.map((l) => l.id).sort()).toEqual([
      "places_country",
      "places_locality",
      "places_region",
      "places_subplace",
    ]);
    expect(abroad.map((l) => l.id.replace("_abroad", "")).sort()).toEqual(home.map((l) => l.id).sort());
    for (const l of abroad) {
      expect(l.minzoom).toBeGreaterThanOrEqual(ABROAD_MINZOOM);
      expect(ABROAD_MINZOOM).toBe(7);
      expect((l as { paint: Record<string, unknown> }).paint["text-opacity"]).toBeLessThan(1);
      expect((l as { layout: Record<string, unknown> }).layout["text-size"]).toBeLessThanOrEqual(11);
      expect(JSON.stringify((l as { filter: unknown }).filter)).toContain('"!"');
    }
    for (const l of home) {
      expect(JSON.stringify((l as { filter: unknown }).filter)).toContain('"within"');
      // Below zoom 6 the national view names its own ten cities.
      expect(l.minzoom).toBeGreaterThanOrEqual(6);
    }
  });
  it("the outline holds the Japanese cities and islands and leaves out the neighbours' cities", () => {
    const inside = (lon: number, lat: number) =>
      JAPAN_OUTLINE.coordinates.some((poly) => {
        const ring = poly[0]!;
        let c = false;
        for (let i = 0, j = ring.length - 1; i < ring.length; j = i++) {
          const [xi, yi] = ring[i]!;
          const [xj, yj] = ring[j]!;
          if (yi! > lat !== yj! > lat && lon < ((xj! - xi!) * (lat - yi!)) / (yj! - yi!) + xi!) c = !c;
        }
        return c;
      });
    const japan: [string, number, number][] = [
      ["Sapporo", 141.35, 43.06],
      ["Tokyo", 139.69, 35.69],
      ["Osaka", 135.5, 34.69],
      ["Fukuoka", 130.4, 33.59],
      ["Tsushima", 129.3, 34.4],
      ["Naha", 127.68, 26.21],
      ["Ishigaki", 124.16, 24.34],
      ["Wakkanai", 141.67, 45.41],
      ["Hachijo", 139.8, 33.1],
      ["Kunashiri (Yuzhno-Kurilsk)", 145.8, 44.03],
      ["Etorofu", 147.6, 45.0],
      ["Shikotan", 146.75, 43.8],
      ["Habomai", 146.0, 43.5],
      ["Takeshima", 131.87, 37.24],
      ["Senkaku", 123.5, 25.75],
      ["Okinotorishima", 136.08, 20.42],
      ["Minamitorishima", 153.98, 24.29],
    ];
    const abroad: [string, number, number][] = [
      ["Seoul", 126.98, 37.57],
      ["Busan", 129.04, 35.1],
      ["Jeju", 126.53, 33.5],
      ["Pohang", 129.37, 36.03],
      ["Shanghai", 121.47, 31.23],
      ["Beijing", 116.4, 39.9],
      ["Pyongyang", 125.75, 39.02],
      ["Taipei", 121.56, 25.04],
      ["Vladivostok", 131.89, 43.12],
      ["Korsakov", 142.78, 46.63],
      ["Ulleungdo", 130.91, 37.49],
    ];
    for (const [n, x, y] of japan) expect(inside(x, y), n).toBe(true);
    for (const [n, x, y] of abroad) expect(inside(x, y), n).toBe(false);
  });
});

describe("the Northern Territories", () => {
  const ring = (c: number[][][]) => c[0]!;
  const inside = (polys: number[][][][], lon: number, lat: number) =>
    polys.some((poly) => {
      const r = ring(poly);
      let c = false;
      for (let i = 0, j = r.length - 1; i < r.length; j = i++) {
        const [xi, yi] = r[i]!;
        const [xj, yj] = r[j]!;
        if (yi! > lat !== yj! > lat && lon < ((xj! - xi!) * (lat - yi!)) / (yj! - yi!) + xi!) c = !c;
      }
      return c;
    });
  it("no basemap place layer draws there, at any zoom: GSI's Japanese names label these islands", () => {
    const places = basemapStyle(opts("light")).layers.filter((l) => /^places_/.test(l.id));
    expect(places.length).toBe(8);
    for (const l of places) {
      expect(JSON.stringify((l as { filter: unknown }).filter), l.id).toContain(
        JSON.stringify(["!", ["within", NORTHERN_TERRITORIES]]),
      );
    }
  });
  it("the box holds the Russian-named places of the islands and leaves out the Nemuro peninsula and the rest of Hokkaido", () => {
    const polys = NORTHERN_TERRITORIES.coordinates;
    expect(inside(polys, 145.8, 44.03), "Yuzhno-Kurilsk, Kunashiri").toBe(true);
    expect(inside(polys, 147.6, 45.0), "Etorofu").toBe(true);
    expect(inside(polys, 146.75, 43.8), "Shikotan").toBe(true);
    expect(inside(polys, 146.0, 43.5), "Habomai").toBe(true);
    expect(inside(polys, 145.58, 43.33), "Nemuro").toBe(false);
    expect(inside(polys, 144.38, 43.33), "Kushiro").toBe(false);
    expect(inside(polys, 141.67, 45.41), "Wakkanai").toBe(false);
  });
});

// The labels are drawn into a WebGL canvas, which axe cannot read, so their contrast (WCAG 2.2 SC 1.4.3, 4.5:1) is measured here on the stylesheets the map reads its tokens from.
// Two cascades: the page's (tokens.css, with its dark block on the root), and the Control frame's, where the map runs (control.css over tokens.css; the page root carries no theme).
const block = (file: string, selector: string): Record<string, string> => {
  const css = readFileSync(new URL(`../styles/${file}`, import.meta.url), "utf8").replace(/\/\*[\s\S]*?\*\//g, "");
  const at = css.indexOf(`${selector} {`);
  expect(at, `${selector} in ${file}`).toBeGreaterThan(-1);
  const body = css.slice(at, css.indexOf("}", at));
  return Object.fromEntries([...body.matchAll(/(--[\w-]+): *([^;]+);/g)].map((m) => [m[1]!, m[2]!.trim()]));
};
const page = block("tokens.css", ":root");
const CASCADES = {
  "page light": page,
  "page dark": { ...page, ...block("tokens.css", ':root[data-theme="dark"]') },
  "frame light": { ...page, ...block("control.css", '[data-look="control"][data-theme="light"]') },
  "frame dark": { ...page, ...block("control.css", '[data-look="control"][data-theme="dark"]') },
};
const over = (fg: Rgb, bg: Rgb, alpha: number): Rgb =>
  fg.map((v, i) => Math.round(bg[i]! + (v - bg[i]!) * alpha)) as Rgb;
const pairs = (t: Record<string, string>): [string, number][] => {
  const c = (name: string) => hslTripletToRgb(t[name] ?? "")!;
  const abroad = `--map-label at ${ABROAD_TEXT_OPACITY}`;
  return [
    ["--map-label on --map-land", contrast(c("--map-label"), c("--map-land"))],
    ["--map-label on --map-label-halo", contrast(c("--map-label"), c("--map-label-halo"))],
    ["--map-label-water on --map-water", contrast(c("--map-label-water"), c("--map-water"))],
    ["--map-label-water on --map-label-halo", contrast(c("--map-label-water"), c("--map-label-halo"))],
    [
      `${abroad} on --map-land`,
      contrast(over(c("--map-label"), c("--map-land"), ABROAD_TEXT_OPACITY), c("--map-land")),
    ],
    [
      `${abroad} on --map-water`,
      contrast(over(c("--map-label"), c("--map-water"), ABROAD_TEXT_OPACITY), c("--map-water")),
    ],
    ["--ink on --bg (place names)", contrast(c("--ink"), c("--bg"))],
    ["--map-label-water on --bg (place names)", contrast(c("--map-label-water"), c("--bg"))],
  ];
};
/** Pairs measured short today and open on defect #304 (docs/product/defects.md). Each is asserted to be still short, so a fix fails here until its entry is removed. */
const OPEN = new Set([
  "page dark: --map-label-water on --bg (place names)",
  "frame light: --map-label-water on --map-water",
  "frame light: --map-label-water on --map-label-halo",
  "frame light: --map-label-water on --bg (place names)",
  "frame dark: --map-label on --map-land",
  "frame dark: --map-label-water on --map-label-halo",
  "frame dark: --map-label at 0.75 on --map-land",
  "frame dark: --map-label at 0.75 on --map-water",
]);

describe("the contrast of the map's labels, in both themes and both cascades", () => {
  const table = Object.entries(CASCADES).flatMap(([name, t]) =>
    pairs(t).map(([pair, ratio]) => [`${name}: ${pair}`, ratio] as const),
  );
  it("every pair reaches 4.5:1, but for those open on #304", () => {
    console.info(table.map(([p, r]) => `${r.toFixed(2)}  ${p}${OPEN.has(p) ? "  (open, #304)" : ""}`).join("\n"));
    for (const [p, r] of table) {
      expect(Number.isFinite(r), p).toBe(true);
      if (OPEN.has(p)) expect(r, `${p} now passes: remove it from OPEN`).toBeLessThan(4.5);
      else expect(r, p).toBeGreaterThanOrEqual(4.5);
    }
    expect([...OPEN].filter((p) => !table.some(([q]) => q === p))).toEqual([]);
  });
});

describe("the style as MapLibre reads it", () => {
  it("has no validation error in either theme (a filter in the legacy form beside `within` was one, and only drawing it showed)", () => {
    const valid = Object.fromEntries(Object.keys(MAP_TOKENS).map((k) => [k, "#e0e0e0"])) as unknown as MapColours;
    for (const theme of ["light", "dark"] as const)
      expect(validateStyleMin(basemapStyle({ ...opts(theme), colours: valid }) as never).map((e) => e.message)).toEqual(
        [],
      );
  });
});
