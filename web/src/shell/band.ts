import { useSyncExternalStore } from "react";

/**
 * The three widths of the frame (docs/design/spec-shell-control.md section 8, "The frame by width"): 1100 and wider is the desktop, 640 to 1099 the tablet, and under 640 the phone.
 * The band is decided by the same media queries as the frame's classes (`desk:` and `max-desk:`, `sm:` and `max-sm:`; the `--breakpoint-*` theme of src/styles/index.css), never by `window.innerWidth`: on a 125%
 * display the CSS width can lie between two whole pixels, where `innerWidth` is rounded and a `max-width` query is false, and the page would draw one band while the code picks another.
 * Each max form is the exact complement of its min form, so every width is in exactly one band.
 */
export type Band = "desktop" | "tablet" | "phone";

export const TABLET_FROM = 640;
export const DESKTOP_FROM = 1100;
export const TABLET_QUERY = `(min-width: ${TABLET_FROM}px)`;
export const DESKTOP_QUERY = `(min-width: ${DESKTOP_FROM}px)`;

/** The band of the window now, by the frame's media queries. */
export function currentBand(): Band {
  return window.matchMedia(DESKTOP_QUERY).matches
    ? "desktop"
    : window.matchMedia(TABLET_QUERY).matches
      ? "tablet"
      : "phone";
}

const subscribe = (notify: () => void) => {
  const queries = [window.matchMedia(DESKTOP_QUERY), window.matchMedia(TABLET_QUERY)];
  queries.forEach((m) => m.addEventListener("change", notify));
  window.addEventListener("resize", notify);
  return () => {
    queries.forEach((m) => m.removeEventListener("change", notify));
    window.removeEventListener("resize", notify);
  };
};

/** The band of the window now. It follows a resize. */
export function useBand(): Band {
  return useSyncExternalStore(subscribe, currentBand, () => "desktop");
}

/** A short window (under this many CSS px tall): a small laptop, or 150% browser zoom on one. The map is never left smaller than 240 px, so the time panel is its one-row form here. */
export const SHORT_WINDOW = 560;
/** On a tablet's width the scope bar wraps to four lines and the frame's bars take about 465 px, so the map keeps its 240 px only from this height; below it the time panel is its one row there too. */
export const SHORT_TABLET_WINDOW = 710;

/** Whether a window of this band and height is short: the rule is about the map keeping 240 px, which is a different height at a tablet's width than at a desktop's. */
export const isShortWindow = (band: Band, height: number): boolean =>
  height < SHORT_WINDOW || (band === "tablet" && height < SHORT_TABLET_WINDOW);

export function useShortWindow(): boolean {
  return useSyncExternalStore(
    subscribe,
    () => isShortWindow(currentBand(), window.innerHeight),
    () => false,
  );
}

/** The width of the tablet's inspector drawer: 360 px, or 90% of the viewport under 720. */
export const drawerWidth = (viewport: number): number => (viewport < 720 ? Math.round(viewport * 0.9) : 360);

/** The three heights of the phone's bottom sheet, as a share of the frame's main area: the peek, the middle (60%, so a station's card headline shows under the key figures) and full. */
export const SHEET_SNAPS = [0.22, 0.6, 0.92] as const;
