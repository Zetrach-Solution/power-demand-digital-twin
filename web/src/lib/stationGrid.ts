import type { Unit } from "@/data/types";
import { searchUnits } from "@/lib/search";

/**
 * The station grid's rows, filters, sort and address (docs/design/spec-station-grid.md, rule 5). The default order is the register's own (area, then key); any column can order the
 * rows, and an order by a headroom value comes with the grid's key line, its denominator and the count with no value (decision 0044), which the page draws. The only rank is the
 * row's position. A filter is on the register's own attributes (area, municipality) or on whether a value exists (never on how large it is).
 */

/** The columns the rows can be ordered by. `load` and `generation` are the two indicative headroom values; the register's own attributes are the others. */
export const SORT_COLUMNS = ["station", "area", "municipality", "capacity", "load", "generation", "key"] as const;
/** The columns that carry an indicative headroom value: an order by one of them is drawn with its key line. */
export const HEADROOM_COLUMNS: readonly SortColumn[] = ["load", "generation"];
export type SortColumn = (typeof SORT_COLUMNS)[number];
/** The three rows an order by a headroom value needs: the key line and the two count lines (decision 0044). */
export const ORDER_ROWS = [
  "Grid, order, headroom, key",
  "Grid, order, headroom, count",
  "Grid, order, headroom, count, all",
] as const;
/** The sort the grid follows: an order by a headroom value only where all three rows are served in the page's language, otherwise the default order. */
export function effectiveSort<S extends { column: SortColumn } | null>(sort: S, served: boolean): S | null {
  return sort && HEADROOM_COLUMNS.includes(sort.column) && !served ? null : sort;
}
export interface Sort {
  column: SortColumn;
  dir: "asc" | "desc";
}

/** The reverse-flow side's status, with no threshold: has a value, or has none. */
export type Status = "value" | "none";

export interface GridState {
  areas: string[];
  municipalities: string[];
  status: Status | null;
  text: string;
  sort: Sort | null;
  /** Limits the rows to stations inside the map's visible extent. */
  inView: boolean;
}

export const EMPTY: GridState = { areas: [], municipalities: [], status: null, text: "", sort: null, inView: false };

export interface Row {
  unit: Unit;
  /** The unit's index in the bundle, so the map can be asked about it. */
  index: number;
  /** Indicative headroom for added load and for added generation, or undefined where the map has no value. */
  load: number | undefined;
  generation: number | undefined;
}

const finite = (v: number | undefined): number | undefined => (v !== undefined && Number.isFinite(v) ? v : undefined);

export function buildRows(
  units: Unit[],
  load: ArrayLike<number> | undefined,
  generation: ArrayLike<number> | undefined,
): Row[] {
  return units.map((unit, index) => ({
    unit,
    index,
    load: finite(load?.[index]),
    generation: finite(generation?.[index]),
  }));
}

/** Compares two strings the way the register lists them: by the language-neutral code order, so the same list reads the same in both languages. */
const cmp = (a: string, b: string) => (a < b ? -1 : a > b ? 1 : 0);

/**
 * The default order, and the stable second order of every sort: the area's place in the register's fixed order, then the station key.
 * `areaOrder` is the bundle's area list.
 */
function byAreaThenKey(areaOrder: string[]) {
  const rank = new Map(areaOrder.map((a, i) => [a, i] as const));
  return (a: Row, b: Row) =>
    (rank.get(a.unit.area) ?? 99) - (rank.get(b.unit.area) ?? 99) || cmp(a.unit.key, b.unit.key);
}

export function filterRows(rows: Row[], state: GridState, inExtent?: (unit: Unit) => boolean): Row[] {
  const text = state.text.trim();
  const found =
    text === ""
      ? null
      : new Set(
          searchUnits(
            rows.map((r) => r.unit),
            text,
            rows.length,
          ).map((h) => h.unit.key),
        );
  return rows.filter((r) => {
    if (state.areas.length > 0 && !state.areas.includes(r.unit.area)) return false;
    if (state.municipalities.length > 0 && !(r.unit.municipality && state.municipalities.includes(r.unit.municipality)))
      return false;
    if (state.status === "value" && r.generation === undefined) return false;
    if (state.status === "none" && r.generation !== undefined) return false;
    if (found && !found.has(r.unit.key)) return false;
    if (state.inView && inExtent && !inExtent(r.unit)) return false;
    return true;
  });
}

/** The denominator of an order by a headroom column: the stations with a value (those in the order) and the stations with none, of the rows given. Null for any other column. */
export function orderCounts(rows: Row[], sort: Sort | null): { withValue: number; none: number } | null {
  if (!sort || !HEADROOM_COLUMNS.includes(sort.column)) return null;
  const has = (r: Row) => (sort.column === "load" ? r.load : r.generation) !== undefined;
  const withValue = rows.filter(has).length;
  return { withValue, none: rows.length - withValue };
}

export function sortRows(rows: Row[], sort: Sort | null, areaOrder: string[]): Row[] {
  if (!sort) return [...rows].sort(byAreaThenKey(areaOrder));
  const sign = sort.dir === "asc" ? 1 : -1;
  const value = (r: Row): string | number | null => {
    switch (sort.column) {
      case "station":
        return r.unit.name;
      case "area":
        return areaOrder.indexOf(r.unit.area);
      case "municipality":
        return r.unit.municipality;
      case "capacity":
        return r.unit.operatingCapacityMw;
      case "load":
        return r.load ?? null;
      case "generation":
        return r.generation ?? null;
      case "key":
        return r.unit.key;
    }
  };
  return [...rows].sort((a, b) => {
    const x = value(a);
    const y = value(b);
    // A station with no value in the column is not in the order: it follows the ordered ones in either direction, and the page says how many have none. Then the station key (the stable second order).
    if (x === null && y !== null) return 1;
    if (y === null && x !== null) return -1;
    if (x !== null && y !== null && x !== y) {
      const c = typeof x === "number" && typeof y === "number" ? x - y : cmp(String(x), String(y));
      if (c !== 0) return sign * c;
    }
    return cmp(a.unit.key, b.unit.key);
  });
}

// The address: filters, search, sort and the map-view toggle, so a list can be sent as a link. Every key is namespaced `g.` so it never meets the module's own.
const KEYS = {
  areas: "g.area",
  municipalities: "g.muni",
  status: "g.status",
  text: "g.q",
  sort: "g.sort",
  inView: "g.view",
} as const;

export function stateToParams(state: GridState, into: URLSearchParams): URLSearchParams {
  for (const k of Object.values(KEYS)) into.delete(k);
  if (state.areas.length) into.set(KEYS.areas, state.areas.join(","));
  if (state.municipalities.length) into.set(KEYS.municipalities, state.municipalities.join("|"));
  if (state.status) into.set(KEYS.status, state.status);
  if (state.text.trim() !== "") into.set(KEYS.text, state.text.trim());
  if (state.sort) into.set(KEYS.sort, `${state.sort.column}:${state.sort.dir}`);
  if (state.inView) into.set(KEYS.inView, "1");
  return into;
}

export function paramsToState(params: URLSearchParams): GridState {
  const list = (v: string | null, sep: string) => (v ? v.split(sep).filter((x) => x !== "") : []);
  const status = params.get(KEYS.status);
  const [column, dir] = (params.get(KEYS.sort) ?? "").split(":");
  // An address that asks for a column the grid does not have is not followed.
  const sort: Sort | null =
    (SORT_COLUMNS as readonly string[]).includes(column ?? "") && (dir === "asc" || dir === "desc")
      ? { column: column as SortColumn, dir }
      : null;
  return {
    areas: list(params.get(KEYS.areas), ","),
    municipalities: list(params.get(KEYS.municipalities), "|"),
    status: status === "value" || status === "none" ? status : null,
    text: params.get(KEYS.text) ?? "",
    sort,
    inView: params.get(KEYS.inView) === "1",
  };
}

export const isFiltered = (s: GridState) =>
  s.areas.length > 0 || s.municipalities.length > 0 || s.status !== null || s.text.trim() !== "" || s.inView;

/** The slice of rows to draw for a scroll offset: the rows in view and `overscan` more each side, so the whole list is reachable while only a few are drawn. */
export function windowRange(top: number, height: number, slot: number, total: number, overscan: number) {
  const first = Math.max(0, Math.floor(top / slot) - overscan);
  const last = Math.min(total, Math.ceil((top + height) / slot) + overscan);
  return { first, last };
}
