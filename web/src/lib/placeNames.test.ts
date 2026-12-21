import { describe, expect, it } from "vitest";
import { NATIONAL_BELOW_ZOOM, PLACE_CODES, placeNameStyle, WATER_MINZOOM } from "@/lib/placeNames";

const style = placeNameStyle(
  "https://host.example/glyphs/{fontstack}/{range}.pbf",
  "https://tiles.example/x.pmtiles",
  "#141c27",
  "#f3f5f8",
);

describe("the place-name style", () => {
  it("draws prefectures, municipalities and water, from the Anno layer only, and nothing else", () => {
    const codes = (id: string) =>
      JSON.stringify(
        style.layers.find((l) => l.id === id) && (style.layers.find((l) => l.id === id) as { filter: unknown }).filter,
      );
    expect(style.layers.map((l) => l.id)).toEqual(["names-water", "names-municipality", "names-prefecture"]);
    for (const l of style.layers) expect((l as { "source-layer": string })["source-layer"]).toBe("Anno");
    // No road number (2901, 2903, 2904, 7701), contour or depth, rail or point-of-interest class is listed.
    const listed = new Set<number>([...PLACE_CODES.prefecture, ...PLACE_CODES.municipality, ...PLACE_CODES.water]);
    for (const road of [2901, 2903, 2904, 7701, 2941, 5801, 6301, 7101, 7102]) expect(listed.has(road)).toBe(false);
    expect(codes("names-prefecture")).toContain("140");
  });

  it("takes municipality names from this source only inside the Northern Territories, where the basemap names nothing, so each place is named once", () => {
    const f = JSON.stringify((style.layers.find((l) => l.id === "names-municipality") as { filter: unknown }).filter);
    expect(f).toContain('"within"');
    expect(f).toContain("1301");
    // Over the raster fallback, which names nothing, the municipalities are this source's everywhere.
    const all = placeNameStyle("g", "t", "#141c27", "#f3f5f8", "#767b81", true).layers.find(
      (l) => l.id === "names-municipality",
    );
    expect(JSON.stringify((all as { filter: unknown }).filter)).not.toContain("within");
    expect(JSON.stringify((all as { filter: unknown }).filter)).toContain("1301");
    // Prefectures and water are this source's everywhere.
    expect(
      JSON.stringify((style.layers.find((l) => l.id === "names-prefecture") as { filter: unknown }).filter),
    ).not.toContain("within");
  });

  it("draws sea and lake names only from city zoom, so a framed island is not covered by names spread across a sea", () => {
    const minzoom = (id: string) => (style.layers.find((l) => l.id === id) as { minzoom?: number }).minzoom;
    expect(WATER_MINZOOM).toBe(9);
    expect(minzoom("names-water")).toBe(WATER_MINZOOM);
    // Below zoom 6 the national view names the ten utility areas, and the source's labels are ignored.
    expect(minzoom("names-municipality")).toBe(NATIONAL_BELOW_ZOOM);
    expect(minzoom("names-prefecture")).toBe(NATIONAL_BELOW_ZOOM);
  });

  it("asks for glyphs from the page's own host and for the tile file through the pmtiles protocol", () => {
    expect(style.glyphs).toBe("https://host.example/glyphs/{fontstack}/{range}.pbf");
    expect(JSON.stringify(style.sources)).toContain("pmtiles://https://tiles.example/x.pmtiles");
    expect(JSON.stringify(style)).not.toContain("github");
  });

  it("sets the ink with a 2 px halo in the page ground, 12 px growing to 13 px", () => {
    for (const l of style.layers.filter((x) => x.id !== "names-water")) {
      const paint = (l as { paint: Record<string, unknown> }).paint;
      expect(paint["text-color"]).toBe("#141c27");
      expect(paint["text-halo-color"]).toBe("#f3f5f8");
      expect(paint["text-halo-width"]).toBe(2);
      expect(JSON.stringify((l as { layout: Record<string, unknown> }).layout["text-size"])).toBe(
        JSON.stringify(["interpolate", ["linear"], ["zoom"], 8, 12, 11, 13]),
      );
    }
  });

  it("draws water names in the water-label ink handed to it, never a hue of its own", () => {
    const water = placeNameStyle("g", "t", "#141c27", "#f3f5f8", "hsl(213,4%,48%)").layers.find(
      (l) => l.id === "names-water",
    );
    const paint = (water as { paint: Record<string, unknown> }).paint;
    expect(paint["text-color"]).toBe("hsl(213,4%,48%)");
    expect(paint["text-halo-width"]).toBe(2);
    expect(JSON.stringify(style)).not.toContain("247");
  });
});
