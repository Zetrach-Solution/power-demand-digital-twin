import { VARIABLES, type Variable } from "@/data/types";
import {
  INSPECTOR_TABS,
  TECHNOLOGIES,
  isWholeYear,
  normaliseWindow,
  wholeYear,
  yearHours,
  type InspectorTab,
  type GlobalState,
  type Technology,
  type ViewState,
} from "./store";

/**
 * The shareable part of the state, as URL query parameters: t (cursor hour), window (the time window as `from,to` hours, absent for the whole year), st (stations, comma-separated; the last is the focus),
 * area (area filter), series (the one variable the time dock draws), dir (headroom direction), tech (what to connect), tab (the headroom page's inspector tab). `lang` and `fy` belong to the
 * shell and are never touched here.
 */
export const URL_KEYS = ["t", "window", "st", "area", "series", "dir", "tech", "tab"] as const;

type Shared = Pick<GlobalState, "areas" | "stations" | "focus" | "cursor" | "timeWindow"> &
  Pick<ViewState, "series" | "direction" | "technology"> &
  Partial<Pick<ViewState, "tab">>;

/**
 * Which page an address belongs to. Only the headroom page has inspector tabs (`tabs: true`), so only its address reads and writes `tab`. The net-flow page neither reads nor writes it: an old
 * link that still carries one opens as if it did not, and the next write drops it.
 */
export interface AddressOptions {
  tabs?: boolean;
}

const list = (v: string | null) => (v ? v.split(",").filter(Boolean) : []);
// An hour of the served year; before the bundle names the year any hour is kept, and the store holds it inside the year once it is known.
const hour = (v: string | null) => {
  const n = Number(v);
  return v !== null && Number.isInteger(n) && n >= 0 && n < yearHours() ? n : null;
};

/** The state a URL describes. Parameters that are absent or invalid are left out, so they do not override anything. */
export function fromParams(p: URLSearchParams, { tabs = false }: AddressOptions = {}): Partial<Shared> {
  const out: Partial<Shared> = {};
  const t = hour(p.get("t"));
  if (t !== null) out.cursor = t;
  const w = /^(\d+),(\d+)$/.exec(p.get("window") ?? "");
  const from = hour(w?.[1] ?? null);
  const to = hour(w?.[2] ?? null);
  if (from !== null && to !== null) out.timeWindow = normaliseWindow([from, to]);
  const st = list(p.get("st"));
  if (st.length > 0) {
    out.stations = st;
    out.focus = st[st.length - 1] ?? null;
  }
  if (p.has("area")) out.areas = list(p.get("area"));
  // One variable at a time: the first the address names.
  const series = list(p.get("series")).filter((v): v is Variable => (VARIABLES as string[]).includes(v));
  if (series.length > 0) out.series = [series[0]!];
  if (p.get("dir") === "load" || p.get("dir") === "reverse") out.direction = p.get("dir") as "load" | "reverse";
  const tech = p.get("tech");
  if (tech && (TECHNOLOGIES as string[]).includes(tech)) out.technology = tech as Technology;
  const tab = tabs ? p.get("tab") : null;
  if (tab && (INSPECTOR_TABS as readonly string[]).includes(tab)) out.tab = tab as InspectorTab;
  return out;
}

/** The URL's parameters for a state; defaults are omitted so a fresh page has a clean URL. Every shareable key is rewritten, so a key this page does not write (a stale `tab`) is dropped. */
export function toParams(s: Shared, base: URLSearchParams, { tabs = false }: AddressOptions = {}): URLSearchParams {
  const p = new URLSearchParams(base);
  for (const k of URL_KEYS) p.delete(k);
  p.set("t", String(s.cursor));
  if (!isWholeYear(s.timeWindow)) p.set("window", s.timeWindow.join(","));
  if (s.stations.length > 0) {
    // The focus is written last.
    const order = s.focus ? [...s.stations.filter((k) => k !== s.focus), s.focus] : s.stations;
    p.set("st", order.join(","));
  }
  if (s.areas.length > 0) p.set("area", s.areas.join(","));
  if (s.series.join() !== "net") p.set("series", s.series.join(","));
  if (s.direction !== "reverse") p.set("dir", s.direction);
  if (s.technology !== "pv") p.set("tech", s.technology);
  // The headroom page's address always names its tab.
  if (tabs && s.tab) p.set("tab", s.tab);
  return p;
}

/** The state a URL describes with every shareable key reset to its default when absent: what back and forward must restore. */
export function fromParamsFull(p: URLSearchParams, options: AddressOptions = {}): Partial<Shared> {
  return {
    areas: [],
    stations: [],
    focus: null,
    timeWindow: wholeYear(),
    series: ["net"],
    direction: "reverse",
    technology: "pv",
    ...(options.tabs ? { tab: INSPECTOR_TABS[0] } : {}),
    ...fromParams(p, options),
  };
}

/**
 * True when two parameter sets differ only in the cursor (t) or the inspector tab: such a change replaces the history entry instead of adding one (Back leaves the page, not its tab). Dropping a
 * stale `tab` from a net-flow address is such a change too.
 */
export function onlyCursorDiffers(a: URLSearchParams, b: URLSearchParams): boolean {
  const strip = (p: URLSearchParams) => {
    const c = new URLSearchParams(p);
    c.delete("t");
    c.delete("tab");
    return [...c.entries()].sort().join("&");
  };
  return strip(a) === strip(b);
}

const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/**
 * The scenario run the address names (`run`), so a reload resumes polling it; null when absent or not a UUID. `compare` names a scenario comparison's other
 * runs (#1488), read alike: this reads the first of them, `scenarioComparesOf` them all. Not shareable keys: `toParams` keeps them as they are.
 */
export function scenarioRunOf(p: URLSearchParams, key: "run" | "compare" = "run"): string | null {
  const run = p.get(key);
  return run && UUID.test(run) ? run : null;
}

/** Every run a repeated `compare` names (`?compare=<b>&compare=<c>`), in the order written; one not a UUID is left out. */
export const scenarioComparesOf = (p: URLSearchParams): string[] => p.getAll("compare").filter((r) => UUID.test(r));

/**
 * The address with a scenario run on it: `run` set, `compare` written once per other run of a comparison in the order given (none for an empty list), every
 * other key as it was. Handed to the router's `setSearchParams`, the page's one writer of the address, so the router's params name the run and a store write
 * that follows keeps it.
 */
export function withRun(prev: URLSearchParams, runId: string, compare: string[]): URLSearchParams {
  const p = new URLSearchParams(prev);
  p.set("run", runId);
  p.delete("compare");
  for (const c of compare) p.append("compare", c);
  return p;
}

/** The fiscal year the address pins (`fy`, a shell key like `lang`): a whole number, else null. Whether a build of it exists is the list's to say (data/fiscalYear.ts `resolveYear`). */
export function yearOf(p: URLSearchParams): number | null {
  const v = p.get("fy");
  return v !== null && /^\d{4}$/.test(v) ? Number(v) : null;
}

/** The address with `fy` set, or dropped when null, every other key as it was: what the fiscal-year selector writes, and what drops a year the list does not hold. */
export function withYear(prev: URLSearchParams, fy: number | null): URLSearchParams {
  const p = new URLSearchParams(prev);
  if (fy === null) p.delete("fy");
  else p.set("fy", String(fy));
  return p;
}

/** A parameter set as one comparable string, independent of key order. */
export const canonical = (p: URLSearchParams) => [...p.entries()].sort().join("&");
