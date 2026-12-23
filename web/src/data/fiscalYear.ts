import { createContext } from "react";
import type { paths } from "./schema";
import type { PublishedYear } from "./types";

/**
 * The fiscal year a request pins with `fy` (GET /v1/fiscal-years lists the years). A global dimension filter, kept in the address as `fy` beside `lang`: the shell resolves it and
 * sets it here before any screen asks, and one rule (`withFiscalYear`) adds it to a request whose route takes it. Null sends no `fy`, and the API's default year answers.
 */
let requested: number | null = null;
export const requestedYear = () => requested;
export const setRequestedYear = (fy: number | null) => {
  requested = fy;
};

/**
 * The routes the web sends `fy` on: every route the contract gives `fy` but `/v1/key-numbers`, whose figures are the published year's whatever year is selected (CLAUDE.md discipline 2:
 * published figures come only from `docs/key_numbers.json`). Scenario routes, `/v1/version` and `/v1/fiscal-years` take none.
 */
export const FY_PATHS = [
  "/v1/files",
  "/v1/bundle",
  "/v1/service-areas",
  "/v1/service-areas/{buildHash}",
  "/v1/frames",
  "/v1/frames/columns",
  "/v1/frames/file",
  "/v1/lens/{lens}",
  "/v1/lens/{lens}/geometry",
  "/v1/lens/{lens}/frame",
  "/v1/stations/{key}/series",
  "/v1/stations/{key}/series.bin",
  "/v1/stations/{key}/typical",
  "/v1/stations/{key}/duration",
  "/v1/stations",
  "/v1/areas/frame",
  "/v1/aggregate",
  "/v1/headroom/map",
  "/v1/headroom/export",
  "/v1/stations/{key}/headroom",
  "/v1/stations/{key}/headroom/series",
  "/v1/findings/opening",
  "/v1/copy",
] as const;

/** The one route the contract gives `fy` that the web never sends it on: the key numbers stay on the published year. */
type PublishedYearOnly = "/v1/key-numbers";

// The list is the contract's, less `PublishedYearOnly`: a route whose GET takes `fy` and is missing here, or a listed route that takes none, fails the type check.
type QueryOf<P extends keyof paths> = paths[P] extends { get: { parameters: { query?: infer Q } } }
  ? NonNullable<Q>
  : never;
type TakesFy = {
  [P in keyof paths]: [QueryOf<P>] extends [never] ? never : "fy" extends keyof QueryOf<P> ? P : never;
}[keyof paths];
type Listed = (typeof FY_PATHS)[number];
type Same<A, B> = [A] extends [B] ? ([B] extends [A] ? true : false) : false;
const fyPathsMatchContract: Same<Listed, Exclude<TakesFy, PublishedYearOnly>> = true;
void fyPathsMatchContract;

const FY_SET: ReadonlySet<string> = new Set(FY_PATHS);

/** The request's address with `fy` added: only where the route takes it, a year is pinned, and the address does not already carry one (an href the API built). */
export function withFiscalYear(url: URL, schemaPath: string, fy: number | null = requested): URL {
  if (fy === null || !FY_SET.has(schemaPath) || url.searchParams.has("fy")) return url;
  const out = new URL(url);
  out.searchParams.set("fy", String(fy));
  return out;
}

/** The years the shell may offer, one per fiscal year, newest first, with the one a request without `fy` is served marked `default`. */
export function distinctYears(rows: readonly PublishedYear[]): PublishedYear[] {
  const out = new Map<number, PublishedYear>();
  for (const r of rows) {
    const seen = out.get(r.fiscalYear);
    if (!seen) out.set(r.fiscalYear, { fiscalYear: r.fiscalYear, builtAt: r.builtAt, default: r.default });
    else if (r.default) out.set(r.fiscalYear, { ...seen, default: true });
  }
  return [...out.values()].sort((a, b) => b.fiscalYear - a.fiscalYear);
}

/**
 * The year the shell serves: the address's `fy` when the list holds it (`requested`, sent on every route that takes it), else the list's default row (`requested` null, so no `fy`
 * is sent). `shown` is the year the copy names; `rows` is the list, empty when it failed or the route is missing; `row` is the selected row, whose `builtAt` a member is shown.
 */
export interface ServedYear {
  requested: number | null;
  shown: number | null;
  rows: PublishedYear[];
  row: PublishedYear | null;
}

export function resolveYear(rows: readonly PublishedYear[], fy: number | null): ServedYear {
  const listed = rows.find((r) => r.fiscalYear === fy) ?? null;
  const row = listed ?? rows.find((r) => r.default) ?? rows[0] ?? null;
  return { requested: listed ? fy : null, shown: row?.fiscalYear ?? null, rows: [...rows], row };
}

/**
 * Whether the served year is the one the API answers without `fy`: the selected row is the default, or no list is known and none is sent. A route that takes no `fy` (the station
 * statistics, the series and station exports) answers that year only, so a screen reads one, and names its year, only while this holds.
 */
export const servesDefaultYear = (s: ServedYear) => s.row?.default ?? true;

/** The served year as the shell resolved it (`Gate`); outside the shell, no year is pinned and no list is known. */
export const FiscalYearContext = createContext<ServedYear>({ requested: null, shown: null, rows: [], row: null });
