import { DARK, LIGHT, layers, type Flavor } from "@protomaps/basemaps";
import type { FilterSpecification, StyleSpecification } from "maplibre-gl";
import { JAPAN_OUTLINE, NORTHERN_TERRITORIES } from "./japanOutline";
import { NATIONAL_BELOW_ZOOM } from "./placeNames";

/**
 * The vector basemap: one self-hosted PMTiles file (OpenStreetMap data, Protomaps' tile schema), drawn in a style of ours whose every colour is a `--map-*`
 * token (src/styles/tokens.css), in a light and a dark theme. It replaces the third party's pale raster where the build names the file (VITE_BASEMAP_PMTILES_URL);
 * the raster is the fallback where it does not. The file is served from our own host or the loopback, and the style names no third-party host (the place names, where on, are a second layer from GSI).
 */
export type BasemapTheme = "light" | "dark";

/** The credit the OpenStreetMap licence (ODbL) asks for, with the link to the copyright page. */
export const OSM_CREDIT =
  '<a href="https://www.openstreetmap.org/copyright" target="_blank" rel="noopener">© OpenStreetMap contributors</a>';
/** The tile schema and the build of the file are Protomaps'. Only the OpenStreetMap credit is required; Protomaps' own MapLibre example shows its name beside it, and so does the credit here. */
export const PROTOMAPS_CREDIT = '<a href="https://protomaps.com" target="_blank" rel="noopener">Protomaps</a>';
/** The credit shown while the vector basemap is on: both, in the order Protomaps' example shows. */
export const BASEMAP_CREDIT = `${PROTOMAPS_CREDIT} ${OSM_CREDIT}`;

/** The colours the style takes, resolved from the `--map-*` tokens of the theme on screen. */
export interface MapColours {
  water: string;
  land: string;
  park: string;
  road: string;
  roadCasing: string;
  boundary: string;
  label: string;
  labelHalo: string;
  labelWater: string;
  /** The coastline, drawn in the dark theme at national scale. */
  coast: string;
  /** The land fill below zoom 7 (it eases to `land` by zoom 8). */
  landNational: string;
}

/** The name of each token the colours are read from. */
export const MAP_TOKENS: Record<keyof MapColours, string> = {
  water: "--map-water",
  land: "--map-land",
  park: "--map-park",
  road: "--map-road",
  roadCasing: "--map-road-casing",
  boundary: "--map-boundary",
  label: "--map-label",
  labelHalo: "--map-label-halo",
  labelWater: "--map-label-water",
  coast: "--map-coast",
  landNational: "--map-land-national",
};

/** The flavour: the library's own for the theme, with every colour that carries a meaning on this map replaced by a token. Nothing of the stock palette's accents is left. */
export function flavorFor(theme: BasemapTheme, c: MapColours, font: string): Flavor {
  const stock = theme === "dark" ? DARK : LIGHT;
  return {
    ...stock,
    background: c.water,
    water: c.water,
    earth: c.land,
    // Land uses all take the land colour, the green ones the park colour: the map is a ground for the stations, not a land-use map.
    park_a: c.park,
    park_b: c.park,
    wood_a: c.park,
    wood_b: c.park,
    scrub_a: c.park,
    scrub_b: c.park,
    hospital: c.land,
    industrial: c.land,
    school: c.land,
    zoo: c.park,
    military: c.land,
    pedestrian: c.land,
    glacier: c.land,
    sand: c.land,
    beach: c.land,
    aerodrome: c.land,
    runway: c.road,
    pier: c.road,
    buildings: c.roadCasing,
    landcover: {
      barren: c.land,
      farmland: c.land,
      forest: c.park,
      glacier: c.land,
      grassland: c.park,
      scrub: c.park,
      urban_area: c.land,
    },
    boundaries: c.boundary,
    railway: c.boundary,
    ...Object.fromEntries(
      [
        "tunnel_other",
        "tunnel_minor",
        "tunnel_link",
        "tunnel_major",
        "tunnel_highway",
        "other",
        "minor_service",
        "minor_a",
        "minor_b",
        "link",
        "major",
        "highway",
        "bridges_other",
        "bridges_minor",
        "bridges_link",
        "bridges_major",
        "bridges_highway",
      ].map((k) => [k, c.road]),
    ),
    ...Object.fromEntries(
      [
        "tunnel_other_casing",
        "tunnel_minor_casing",
        "tunnel_link_casing",
        "tunnel_major_casing",
        "tunnel_highway_casing",
        "minor_service_casing",
        "minor_casing",
        "link_casing",
        "major_casing_late",
        "highway_casing_late",
        "major_casing_early",
        "highway_casing_early",
        "bridges_other_casing",
        "bridges_minor_casing",
        "bridges_link_casing",
        "bridges_major_casing",
        "bridges_highway_casing",
      ].map((k) => [k, c.roadCasing]),
    ),
    roads_label_minor: c.label,
    roads_label_major: c.label,
    roads_label_minor_halo: c.labelHalo,
    roads_label_major_halo: c.labelHalo,
    ocean_label: c.labelWater,
    subplace_label: c.label,
    subplace_label_halo: c.labelHalo,
    city_label: c.label,
    city_label_halo: c.labelHalo,
    state_label: c.label,
    state_label_halo: c.labelHalo,
    country_label: c.label,
    address_label: c.label,
    address_label_halo: c.labelHalo,
    // The glyph files on our host are one font; every weight asks for it.
    regular: font,
    bold: font,
    italic: font,
  };
}

/**
 * The style for a PMTiles file. Points of interest and house numbers are left out (they would need a sprite sheet and add clutter under the stations); the text is Japanese
 * where the file has it. `glyphs` is the glyph address on our own host.
 */
export function basemapStyle(opts: {
  pmtilesUrl: string;
  glyphs: string;
  theme: BasemapTheme;
  colours: MapColours;
  font: string;
}): StyleSpecification {
  const flavor = flavorFor(opts.theme, opts.colours, opts.font);
  const all = layers("protomaps", flavor, { lang: "ja" }) as StyleSpecification["layers"];
  // In the dark theme the water and the land are told apart by a 1 px coastline too, at national scale only: the city views keep the basemap as it is.
  const coast = {
    id: "water-coast",
    type: "line",
    source: "protomaps",
    "source-layer": "earth",
    maxzoom: COAST_MAXZOOM,
    paint: {
      "line-color": opts.colours.coast,
      "line-width": 1,
      "line-opacity": ["interpolate", ["linear"], ["zoom"], 8, 1, 9, 0],
    },
  } as unknown as StyleSpecification["layers"][number];
  // Below zoom 7 the dark land is a step lighter, easing back to the land token by zoom 8, so the land and the water read apart at national scale.
  const national =
    opts.theme === "dark"
      ? ["interpolate", ["linear"], ["zoom"], 7, opts.colours.landNational, 8, opts.colours.land]
      : null;
  const shaded = national
    ? all.map((l) => {
        // The land cover is what is drawn over the earth below zoom 7 (it fades out by then), so it takes the same fill; the green of its forest kinds would read as a second land colour.
        const fill = l.id === "earth" ? national : l.id === "landcover" ? opts.colours.landNational : null;
        return fill ? ({ ...l, paint: { ...(l as { paint?: object }).paint, "fill-color": fill } } as typeof l) : l;
      })
    : all;
  const base = withForeignLabelsAside(shaded.filter((l) => !/^pois|address/.test(l.id)));
  const at = base.findIndex((l) => l.id === "water");
  const layersOut = opts.theme === "dark" && at >= 0 ? [...base.slice(0, at + 1), coast, ...base.slice(at + 1)] : base;
  return {
    version: 8,
    glyphs: opts.glyphs,
    sources: {
      protomaps: {
        type: "vector",
        url: `pmtiles://${opts.pmtilesUrl}`,
        // The credit for the OpenStreetMap data (ODbL) and for Protomaps' schema. The file's own metadata carries one, but MapLibre does not pass it on from a PMTiles file, so it is set here.
        attribution: BASEMAP_CREDIT,
      },
    },
    layers: layersOut,
  };
}

/** The coastline is drawn below this zoom: the national and regional views. */
export const COAST_MAXZOOM = 9;

/** The zoom from which the place names of other countries are drawn at all. */
export const ABROAD_MINZOOM = 7;
/** A place label outside Japan is one size step below the Japanese labels (they are 12 to 13 px) and muted, no further than 4.5:1 on the land and the water allows (basemapStyle.test.ts). */
const ABROAD_TEXT_SIZE = 11;
export const ABROAD_TEXT_OPACITY = 0.75;

/** A flavour's filters are in the legacy form (`["==", "kind", "locality"]`); `within` exists only as an expression, and the two forms cannot be mixed, so the legacy ones are written as expressions first. */
function asExpression(f: unknown): unknown {
  if (!Array.isArray(f)) return f;
  const [op, key, ...rest] = f as [string, unknown, ...unknown[]];
  if (op === "all" || op === "any") return [op, ...[key, ...rest].map(asExpression)];
  if ((op === "==" || op === "!=") && typeof key === "string") return [op, ["get", key], rest[0]];
  if (op === "in" && typeof key === "string") return ["in", ["get", key], ["literal", rest]];
  return f;
}

const inNorthernTerritories = ["within", NORTHERN_TERRITORIES] as unknown as FilterSpecification;
const inJapan = ["within", JAPAN_OUTLINE] as unknown as FilterSpecification;

/**
 * Place labels (the `places_*` layers) of Japan are drawn as the flavour has them from zoom 6; below it the national view names the ten utility areas itself (nationalLabels.ts). The same labels outside Japan are not drawn at national scale: from zoom 7 they appear,
 * smaller and muted, in a layer of their own, so they never carry the weight of Sapporo or Osaka.
 */
export function withForeignLabelsAside(all: StyleSpecification["layers"]): StyleSpecification["layers"] {
  return all.flatMap((l) => {
    if (!/^places_/.test(l.id) || l.type !== "symbol") return [l];
    const was = asExpression((l as { filter?: FilterSpecification }).filter) as FilterSpecification | undefined;
    const notThere = ["!", inNorthernTerritories];
    const home = {
      ...l,
      minzoom: Math.max(l.minzoom ?? 0, NATIONAL_BELOW_ZOOM),
      filter: ["all", ...(was ? [was] : []), inJapan, notThere],
    } as unknown as typeof l;
    const abroad = {
      ...l,
      id: `${l.id}_abroad`,
      minzoom: Math.max(l.minzoom ?? 0, ABROAD_MINZOOM),
      filter: ["all", ...(was ? [was] : []), ["!", inJapan], notThere],
      layout: { ...l.layout, "text-size": ABROAD_TEXT_SIZE },
      paint: { ...l.paint, "text-opacity": ABROAD_TEXT_OPACITY },
    } as unknown as typeof l;
    return [home, abroad];
  });
}
