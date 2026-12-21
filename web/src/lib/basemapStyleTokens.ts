import { hslTripletToRgb, type Rgb } from "./color";
import { contrast } from "./noValueTile";

/**
 * The basemap's tokens and the contrast pairs of its labels. Nothing here reaches the map library or the build's environment, so the Vitest table
 * (basemapStyle.test.ts, on the stylesheets) and the end-to-end case (e2e/basemapOn.spec.ts, on the cascade the browser resolves) import the same pairs.
 */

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

/** A place label outside Japan is muted to this opacity, no further than 4.5:1 on the land and the water allows. */
export const ABROAD_TEXT_OPACITY = 0.75;

/** WCAG 2.2 SC 1.4.3: the contrast text needs against its ground. */
export const TEXT_CONTRAST_MIN = 4.5;

/** Every token the pairs read: the map's, and the page's ink and ground under the place names. */
export const PAIR_TOKENS = [...Object.values(MAP_TOKENS), "--ink", "--bg"];

const over = (fg: Rgb, bg: Rgb, alpha: number): Rgb =>
  fg.map((v, i) => Math.round(bg[i]! + (v - bg[i]!) * alpha)) as Rgb;

/** Each label colour on each ground it is drawn on, with its WCAG contrast ratio, from token values as `H S% L%` triplets. */
export function labelPairs(t: Record<string, string>): [string, number][] {
  const c = (name: string): Rgb => {
    const rgb = hslTripletToRgb(t[name] ?? "");
    if (!rgb) throw new Error(`${name} is not an H S% L% triplet: "${t[name] ?? ""}"`);
    return rgb;
  };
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
}
