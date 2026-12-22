import * as maplibregl from "maplibre-gl";
import { NORTHERN_TERRITORIES } from "./japanOutline";
import { ensurePmtilesProtocol } from "./pmtilesProtocol";
import { create } from "zustand";
import { resolved } from "./origin";

/**
 * The place-name layer (docs/design/spec-place-name-layer.md): the names of prefectures, municipalities and water bodies from GSI's optimal vector tiles, drawn in
 * a second map above the deck canvas so that no service-area fill covers them. It is optional: it exists only where the build names the tile file
 * (VITE_PLACE_NAMES_URL), and if the file or a glyph does not answer, the map is drawn exactly as without it, with no message.
 *
 * The codes are GSI's `vt_code` values of its `Anno` source layer, read from the sample style and checked against tiles on 2026-11-11.
 */
// A development build can also be pointed at a tile file by ?placeNames=<url>, to see the layer (or its silent absence) without a rebuild.
export const PLACE_NAMES_URL = resolved(
  (import.meta.env.DEV && typeof window !== "undefined"
    ? new URLSearchParams(window.location.search).get("placeNames")
    : null) ||
    (import.meta.env.VITE_PLACE_NAMES_URL as string | undefined) ||
    undefined,
);

/**
 * Whether the names are on the screen now: true once the name map has drawn with its tile file and glyphs answering, false while it has not and the moment anything fails.
 * The credit and the note under the legend are drawn only while it is true.
 */
export const useNamesDrawn = create<{ drawn: boolean; set: (v: boolean) => void }>((set) => ({
  drawn: false,
  set: (drawn) => set({ drawn }),
}));

/** The name classes that are drawn, and nothing else: no roads, rail, contours, points of interest or symbols. */
export const PLACE_CODES = {
  prefecture: [140],
  /** Wards (110), designated cities, cities, towns and villages (1301 to 1303, 1401 to 1403). */
  municipality: [110, 1301, 1302, 1303, 1401, 1402, 1403],
  /** Lakes, rivers and the named parts of the sea. */
  water: [321, 322, 323, 341, 342, 343, 344, 345, 346, 347],
} as const;

/** Below this zoom the national view names the ten utility areas itself (nationalLabels.ts), and the source's own labels and the basemap's place names are not drawn. */
export const NATIONAL_BELOW_ZOOM = 6;

/** The zoom from which sea and lake names are drawn. */
export const WATER_MINZOOM = 9;

/** The font stack the glyph files are served for, from our own host (the glyph files come from the build, never from a third party at run time). */
export const PLACE_FONT = "NotoSansJP-Regular";

/** A design-system colour token (an `H S% L%` triplet on :root) as a colour MapLibre can parse. */
export function tokenColour(name: string, fallback: string, from: Element = document.documentElement): string {
  try {
    const raw = getComputedStyle(from).getPropertyValue(name).trim();
    const m = /^(\d+(?:\.\d+)?)\s+(\d+(?:\.\d+)?)%\s+(\d+(?:\.\d+)?)%$/.exec(raw);
    return m ? `hsl(${m[1]},${m[2]}%,${m[3]}%)` : fallback;
  } catch {
    return fallback;
  }
}

/** The interface's own font stack (the --font-sans token), read where it is set so the map names cannot drift from the page's text. */
export function fontStack(): string {
  try {
    const raw = getComputedStyle(document.documentElement).getPropertyValue("--font-sans").trim();
    return raw || "'Noto Sans JP', system-ui, sans-serif";
  } catch {
    return "'Noto Sans JP', system-ui, sans-serif";
  }
}

/**
 * The labels-only style. Sizes: 12 px where names first appear, 13 px from city zoom; prefecture names the same size. Water names take `waterInk` (the map's water-label token, no hue).
 * `allMunicipalities` is for the raster fallback, whose blank tiles name nothing: the municipalities are then this layer's everywhere.
 */
export function placeNameStyle(
  glyphs: string,
  tileUrl: string,
  ink: string,
  halo: string,
  waterInk: string = ink,
  allMunicipalities = false,
): maplibregl.StyleSpecification {
  const base = {
    type: "symbol" as const,
    source: "names",
    "source-layer": "Anno",
    // Below zoom 6 the national view names the ten utility areas (nationalLabels.ts); the source's own labels start there.
    minzoom: NATIONAL_BELOW_ZOOM,
    layout: {
      "text-field": ["get", "vt_text"] as maplibregl.ExpressionSpecification,
      "text-font": [PLACE_FONT],
      "text-size": ["interpolate", ["linear"], ["zoom"], 8, 12, 11, 13] as maplibregl.ExpressionSpecification,
      "text-max-width": 8,
      "text-allow-overlap": false,
      "text-padding": 2,
    },
  };
  const filter = (codes: readonly number[]): maplibregl.FilterSpecification => [
    "all",
    ["==", ["geometry-type"], "Point"],
    ["in", ["get", "vt_code"], ["literal", [...codes]]],
  ];
  const paint = (colour: string) => ({ "text-color": colour, "text-halo-color": halo, "text-halo-width": 2 });
  return {
    version: 8,
    glyphs,
    sources: { names: { type: "vector", url: `pmtiles://${tileUrl}`, minzoom: 4, maxzoom: 16 } },
    layers: [
      // Sea and lake names are spread across a whole sea by their own spacing: below city zoom they cover a framed island and its key, so they are drawn only closer in.
      {
        ...base,
        id: "names-water",
        minzoom: WATER_MINZOOM,
        filter: filter(PLACE_CODES.water),
        paint: paint(waterInk),
      },
      // Over the vector basemap, municipality names come from this source only in the Northern Territories, where the basemap names nothing (its own labels are not drawn there,
      // basemapStyle.ts); everywhere else the basemap names them and this layer does not, so each place is named once. Over the raster fallback this layer names them all.
      {
        ...base,
        id: "names-municipality",
        filter: allMunicipalities
          ? filter(PLACE_CODES.municipality)
          : ([
              "all",
              filter(PLACE_CODES.municipality),
              ["within", NORTHERN_TERRITORIES],
            ] as unknown as maplibregl.FilterSpecification),
        paint: paint(ink),
      },
      { ...base, id: "names-prefecture", filter: filter(PLACE_CODES.prefecture), paint: paint(ink) },
    ],
  };
}

let registered = false;
/** What the glyph protocol calls when a glyph range does not load: it removes the layer in use. */
let onGlyphFailure: (() => void) | undefined;

/**
 * MapLibre reports no error when a glyph range fails to load, so the glyph files are read through a protocol of ours, which does: a range that is not served removes the layer.
 * The files are the build's own (public/glyphs), on the page's own host.
 */
async function glyphRange(params: { url: string }): Promise<{ data: ArrayBuffer }> {
  const path = params.url.replace(/^namesglyph:\/\//, "");
  try {
    const res = await fetch(`${import.meta.env.BASE_URL}glyphs/${path}.pbf`);
    if (!res.ok) throw new Error(`glyph range ${path}: ${res.status}`);
    return { data: await res.arrayBuffer() };
  } catch (e) {
    onGlyphFailure?.();
    throw e;
  }
}

/**
 * Starts the name layer in a layer of its own over `main`'s canvases (above the overlay's), which takes no pointer events and is hidden from assistive technology
 * (the names are decoration; the station card names the station), and keeps it on the same camera as `main`. Returns what removes it, and what lists the names it has placed
 * on the screen now (for the end-to-end tests). A failure of any kind leaves nothing behind and says nothing.
 */
export function attachPlaceNames(
  main: maplibregl.Map,
  tileUrl: string,
  allMunicipalities = false,
): { remove: () => void; placed: () => string[] } {
  let names: maplibregl.Map | null = null;
  // Placed symbols only (queryRenderedFeatures reads the collision index); a layer the style does not have yet is not asked for, since asking reports an error, and an error removes the layer.
  const placed = () => {
    const layers = ["names-water", "names-municipality", "names-prefecture"].filter((id) => names?.getLayer(id));
    return names && layers.length
      ? names.queryRenderedFeatures({ layers }).map((f) => String(f.properties?.vt_text ?? ""))
      : [];
  };
  const container = document.createElement("div");
  container.setAttribute("aria-hidden", "true");
  container.setAttribute("data-testid", "place-names");
  container.style.cssText = "position:absolute;inset:0;pointer-events:none;z-index:2";
  main.getContainer().appendChild(container);
  try {
    if (!registered) {
      ensurePmtilesProtocol();
      maplibregl.addProtocol("namesglyph", glyphRange);
      registered = true;
    }
    const glyphs = "namesglyph://{fontstack}/{range}";
    names = new maplibregl.Map({
      container,
      style: placeNameStyle(
        glyphs,
        tileUrl,
        tokenColour("--ink", "#141c27", main.getContainer()),
        tokenColour("--bg", "#f3f5f8", main.getContainer()),
        tokenColour("--map-label-water", "#767b81", main.getContainer()),
        allMunicipalities,
      ),
      center: main.getCenter(),
      zoom: main.getZoom(),
      interactive: false,
      attributionControl: false,
      fadeDuration: 0,
      // Japanese characters are drawn with the product's own font stack (the interface's --font-sans), as the interface text is, not from glyph files: the names match the page,
      // and the layer costs one glyph range (about 144 KB) at Tokyo Bay rather than 73 ranges (8.9 MB).
      localIdeographFontFamily: fontStack(),
    });
    // Nothing is reported. A tile file or a glyph that does not answer is the layer's absence, not a state of the page: the whole layer goes, so that names never stay on the
    // screen without the credit and the note that go with them.
    const follow = () => names?.jumpTo({ center: main.getCenter(), zoom: main.getZoom() });
    const resize = () => names?.resize();
    const drop = () => {
      main.off("move", follow);
      main.off("resize", resize);
      names?.remove();
      names = null;
      container.remove();
      if (onGlyphFailure === drop) onGlyphFailure = undefined;
      useNamesDrawn.getState().set(false);
    };
    names.on("error", drop);
    onGlyphFailure = drop;
    // The names count as drawn once the tile file's source has loaded and nothing has failed (a failure removes the layer, so reaching here means none has).
    const markDrawn = () => {
      if (names?.getLayer("names-municipality") && names.isSourceLoaded("names")) useNamesDrawn.getState().set(true);
    };
    names.on("sourcedata", markDrawn);
    names.on("idle", markDrawn);
    main.on("move", follow);
    main.on("resize", resize);
    follow();
    return { remove: drop, placed };
  } catch {
    names?.remove();
    names = null;
    container.remove();
    return { remove: () => undefined, placed };
  }
}
