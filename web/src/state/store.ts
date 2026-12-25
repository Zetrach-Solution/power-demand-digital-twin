import { create } from "zustand";
import type { FiscalYear, HeadroomKind, Variable } from "@/data/types";

/**
 * The shared state of an analysis module. Every region (map, time, function, display) reads it and writes it through the actions below;
 * none keeps a copy. Server data stays in TanStack Query. Hover is not state: it writes nothing here.
 *
 * Two slices, as the information architecture draws them:
 * - global: the time cursor, the time window, and the selection (areas, stations, focus);
 * - module view: layers, the series drawn, and the play state.
 * The shareable part is mirrored in the URL (see ./url.ts).
 */
export interface Layers {
  serviceAreas: boolean;
  /** Off by default: the colour scale is fixed. On, it follows the hour shown (a labelled choice). */
  legendFollowsHour: boolean;
}

/**
 * The hours of the served year (the bundle's `year`, held in the store once it is read). Until the bundle has named the year it has no end, so an address read before
 * then keeps its hours and is held inside the year when `setYear` arrives.
 */
export const yearHours = (): number => useGrid.getState().year?.hours ?? Number.POSITIVE_INFINITY;
/** Hour 0 of the served year, 00:00 on its first day, as a UTC timestamp: times are shown as the data states them (no time-zone shift). NaN until the year is known. */
export const yearStart = (): number => {
  const y = useGrid.getState().year;
  return y ? Date.parse(`${y.start}T00:00:00Z`) : Number.NaN;
};
/** The whole served year, the time window's default. */
export const wholeYear = (): [number, number] => [0, yearHours() - 1];
/** The smallest time window, in hours (docs/design/spec-time-mode.md, item 2). */
export const MIN_WINDOW_HOURS = 24;

const clampHour = (h: number, hours = yearHours()) => Math.max(0, Math.min(hours - 1, Math.round(h)));

/**
 * The window with one end moved to `hour`: rounded, held inside the year, and never closer than `MIN_WINDOW_HOURS` to the other end, which stays where it is. One rule for a
 * dragged handle, an arrow key and a tap on the year track.
 */
export function windowWithEnd(w: readonly [number, number], edge: "from" | "to", hour: number): [number, number] {
  const h = clampHour(hour);
  return edge === "from"
    ? [Math.min(h, w[1] - MIN_WINDOW_HOURS + 1), w[1]]
    : [w[0], Math.max(h, w[0] + MIN_WINDOW_HOURS - 1)];
}

/** The end of the window nearer to `hour`, the one a tap on the year track moves (WCAG 2.2 SC 2.5.7); a tie moves the start. */
export const nearerEnd = (w: readonly [number, number], hour: number): "from" | "to" =>
  Math.abs(hour - w[0]) <= Math.abs(hour - w[1]) ? "from" : "to";

/** True when a time window is the whole year, the default: nothing is zoomed. */
export const isWholeYear = (w: readonly [number, number]) => w[0] === 0 && w[1] === yearHours() - 1;

/**
 * A time window as the store keeps it: hours of the year in order, inclusive, at least `MIN_WINDOW_HOURS` long. A shorter span grows about its middle and is
 * kept inside the year.
 */
export function normaliseWindow(w: readonly [number, number], hours = yearHours()): [number, number] {
  let from = clampHour(Math.min(w[0], w[1]), hours);
  let to = clampHour(Math.max(w[0], w[1]), hours);
  if (to - from + 1 < MIN_WINDOW_HOURS) {
    from = Math.floor((from + to + 1) / 2) - MIN_WINDOW_HOURS / 2;
    from = Math.max(0, Math.min(hours - MIN_WINDOW_HOURS, from));
    to = from + MIN_WINDOW_HOURS - 1;
  }
  return [from, to];
}

/** An hour held inside a time window. */
export const clampToWindow = (hour: number, w: readonly [number, number]) =>
  Math.max(w[0], Math.min(w[1], clampHour(hour)));

/** The hour playback shows after `cursor`: one hour on, and from the window's last hour back to its first. */
export const nextPlayHour = (cursor: number, w: readonly [number, number]) =>
  cursor < w[0] || cursor >= w[1] ? w[0] : cursor + 1;

export interface GlobalState {
  /** Selection: the area filter. Empty means every area. */
  areas: string[];
  /** Selection: the stations shown together, by register key. */
  stations: string[];
  /** Selection: the station the card is about and the time dock draws at full strength; one of `stations`, or null. */
  focus: string | null;
  /** Stations the grid sent to the map (Show on map): ringed and fitted to once, nothing else. Never in the URL, never part of `stations` (the compare chart and the series requests read that). A pick clears it. */
  shown: string[];
  /**
   * The substations of the multi-site what-if run on screen, in the stations route's order (#1989): ringed on the headroom map beside `shown`. Set and cleared by the
   * run's table ("Substations screened"); a pick keeps it, as the member opens the run's rows one by one. Never in the URL, never part of `stations`.
   */
  screening: string[];
  /**
   * The screening's map layer (#2034, #2073), while "Colour the map by firm size" or "by trading revenue" is pressed: every row of the run, its value by
   * `measure` (the first part's firm size or the first store's trading revenue) and whether counted by register key, and the first part's kind. The headroom
   * map draws it in place of the headroom fill. Cleared with `screening`; never in the URL.
   */
  screeningLayer: {
    values: Record<string, number | null>;
    counted: Record<string, boolean>;
    part: string;
    measure: "firm" | "revenue";
  } | null;
  /** The rows ticked in the station grid, by register key: kept while the person is on the map and comes back to the grid. Not the selection; nothing reads it but the grid. */
  ticked: string[];
  /** A municipality the member picked in the search: its name and its substations' keys, listed in the panel until a station is chosen. */
  place: { name: string; keys: string[] } | null;
  /** The served year: its first day and its hours, from the bundle (`setYear`); null until the bundle has arrived. Not part of the address. */
  year: FiscalYear | null;
  /** The time cursor, an hour of the year, from 0 to the year's hours less one. */
  cursor: number;
  /**
   * The time window [from, to], hours inclusive: the span the time charts show, the slider's limits and the loop playback runs in. The whole year by default; a drag
   * across the year chart narrows it (a zoom). Nothing is averaged over it and the map never reads it. The cursor always lies inside it.
   */
  timeWindow: [number, number];
}

export interface ViewState {
  layers: Layers;
  /** The variable the time dock draws and the strip marks as the layer in view: one at a time, kept as a list because the address's `series` is one. */
  series: Variable[];
  /** The headroom direction on screen: reverse flow (default) or load. One at a time. */
  direction: HeadroomKind;
  /** What the visitor wants to connect; it chooses the direction (a data centre and battery charging read the load map, PV and battery discharging the reverse-flow map). */
  technology: Technology;
  /** The headroom page's inspector tab: kept when the scope changes and in that page's address (`tab`). The net-flow page's details panel has no tabs (#349, slice 3). */
  tab: InspectorTab;
  /** Whether the headroom map draws the long-feeder corner notch: off by default (the flag is a claim about one station and lives on its card). A view toggle, not part of the shared address. */
  showLongFeeder: boolean;
  playing: boolean;
}

export interface Bookkeeping {
  /** True once the build's opening finding, or the URL, has set the first cursor and selection. */
  seeded: boolean;
  /** What the address supplied; the opening finding fills only what the address left out. */
  fromUrl: { cursor: boolean; stations: boolean };
  /** How many times the user has chosen a station; the opening finding's selection is not counted. */
  picks: number;
}

export interface Actions {
  /** The build's opening hour, and its opening station unless `station` is false (a module that opens with nothing selected). */
  seed: (hour: number, unitKey: string, station?: boolean) => void;
  hydrate: (partial: Partial<GlobalState & ViewState>) => void;
  /** The served year, read from the bundle: the time window and the cursor are held inside it from then on. */
  setYear: (year: FiscalYear) => void;
  setCursor: (hour: number) => void;
  /** Zoom the time charts to a window; the cursor is moved to the window's nearest end if it lay outside. Play is left as it is. */
  setTimeWindow: (w: readonly [number, number]) => void;
  /** Back to the whole year. */
  resetTimeWindow: () => void;
  toggleArea: (area: string) => void;
  clearAreas: () => void;
  /** Choose a station. `additive` adds it to (or removes it from) the compared set; otherwise it replaces the set. A null key clears. */
  select: (key: string | null, additive?: boolean) => void;
  setFocus: (key: string) => void;
  /** Send stations to the map to be ringed and fitted to; they are not the selection. */
  show: (keys: string[]) => void;
  /** The multi-site run's substations, or none; none also clears the firm-size layer. */
  setScreening: (keys: string[]) => void;
  /** The screening's firm-size layer, or null for the headroom fill. */
  setScreeningLayer: (layer: GlobalState["screeningLayer"]) => void;
  setTicked: (keys: string[]) => void;
  setPlace: (place: { name: string; keys: string[] } | null) => void;
  setLayer: (name: keyof Layers, on: boolean) => void;
  /** Draw one variable in the time dock. */
  setSeries: (v: Variable) => void;
  setDirection: (d: HeadroomKind) => void;
  setTechnology: (t: Technology) => void;
  setTab: (t: InspectorTab) => void;
  setShowLongFeeder: (on: boolean) => void;
  setPlaying: (p: boolean) => void;
}

export type Technology = "data-centre" | "battery-charging" | "battery-discharging" | "pv";
/**
 * The headroom page's inspector tabs, in their order (docs/design/spec-inspector-structure.md); the first is where the page opens. `whatif` is drawn only for an account whose
 * token names one organisation (`NO_ORGANISATION_TABS` otherwise).
 */
export const INSPECTOR_TABS = ["headroom", "data", "method", "whatif"] as const;
export type InspectorTab = (typeof INSPECTOR_TABS)[number];
export const NO_ORGANISATION_TABS: readonly InspectorTab[] = INSPECTOR_TABS.filter((t) => t !== "whatif");

export const TECHNOLOGIES: Technology[] = ["data-centre", "battery-charging", "battery-discharging", "pv"];
export const DIRECTION_OF: Record<Technology, HeadroomKind> = {
  "data-centre": "load",
  "battery-charging": "load",
  "battery-discharging": "reverse",
  pv: "reverse",
};

export type GridState = GlobalState & ViewState & Bookkeeping & Actions;

export const initialState: GlobalState & ViewState & Bookkeeping = {
  areas: [],
  stations: [],
  focus: null,
  shown: [],
  screening: [],
  screeningLayer: null,
  ticked: [],
  place: null,
  year: null,
  cursor: 0,
  // The whole year: without an end until the bundle names the year (`yearHours`).
  timeWindow: [0, Number.POSITIVE_INFINITY],
  layers: { serviceAreas: false, legendFollowsHour: false },
  series: ["net"],
  direction: "reverse",
  technology: "pv",
  tab: "headroom",
  showLongFeeder: false,
  playing: false,
  seeded: false,
  fromUrl: { cursor: false, stations: false },
  picks: 0,
};

export const useGrid = create<GridState>((set) => ({
  ...initialState,
  seed: (hour, unitKey, station = true) =>
    set((s) =>
      s.seeded
        ? {}
        : {
            seeded: true,
            ...(s.fromUrl.cursor ? {} : { cursor: clampToWindow(hour, s.timeWindow) }),
            ...(s.fromUrl.stations || !station ? {} : { stations: [unitKey], focus: unitKey }),
          },
    ),
  hydrate: (partial) =>
    set((s) => {
      const timeWindow = partial.timeWindow === undefined ? s.timeWindow : normaliseWindow(partial.timeWindow);
      return {
        ...partial,
        timeWindow,
        cursor: clampToWindow(partial.cursor === undefined ? s.cursor : partial.cursor, timeWindow),
        // The first hydration (the address on arrival) records what it supplied; a later one (Back, Forward) is a complete state.
        fromUrl: s.seeded
          ? s.fromUrl
          : { cursor: partial.cursor !== undefined, stations: partial.stations !== undefined },
      };
    }),
  setYear: (year) =>
    set((s) => {
      const timeWindow = normaliseWindow(s.timeWindow, year.hours);
      return { year, timeWindow, cursor: clampToWindow(s.cursor, timeWindow) };
    }),
  // The cursor never leaves the time window: the slider's limits are the window's.
  setCursor: (hour) => set((s) => ({ cursor: clampToWindow(hour, s.timeWindow) })),
  setTimeWindow: (w) =>
    set((s) => {
      const timeWindow = normaliseWindow(w);
      return { timeWindow, cursor: clampToWindow(s.cursor, timeWindow) };
    }),
  resetTimeWindow: () => set({ timeWindow: wholeYear() }),
  toggleArea: (area) =>
    set((s) => ({ areas: s.areas.includes(area) ? s.areas.filter((a) => a !== area) : [...s.areas, area] })),
  clearAreas: () => set({ areas: [] }),
  setPlace: (place) => set({ place }),
  select: (key, additive = false) =>
    set((s) => {
      if (key === null) return { stations: [], focus: null, shown: [] };
      if (!additive) return { stations: [key], focus: key, shown: [], place: null, picks: s.picks + 1 };
      if (s.stations.includes(key)) {
        const stations = s.stations.filter((k) => k !== key);
        return {
          stations,
          focus: s.focus === key ? (stations[stations.length - 1] ?? null) : s.focus,
          picks: s.picks + 1,
        };
      }
      return { stations: [...s.stations, key], focus: key, picks: s.picks + 1 };
    }),
  show: (shown) => set({ shown }),
  setScreening: (screening) => set(screening.length === 0 ? { screening, screeningLayer: null } : { screening }),
  setScreeningLayer: (screeningLayer) => set({ screeningLayer }),
  setTicked: (ticked) => set({ ticked }),
  setFocus: (key) => set((s) => (s.stations.includes(key) ? { focus: key } : {})),
  setLayer: (name, on) => set((s) => ({ layers: { ...s.layers, [name]: on } })),
  setSeries: (v) => set({ series: [v] }),
  setDirection: (direction) => set({ direction }),
  setTechnology: (technology) => set({ technology, direction: DIRECTION_OF[technology] }),
  setTab: (tab) => set({ tab }),
  setShowLongFeeder: (showLongFeeder) => set({ showLongFeeder }),
  setPlaying: (playing) => set({ playing }),
}));
