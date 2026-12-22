import { describe, expect, it } from "vitest";
import type { Unit } from "@/data/types";
import {
  effectiveSort,
  ORDER_ROWS,
  buildRows,
  EMPTY,
  filterRows,
  isFiltered,
  paramsToState,
  orderCounts,
  sortRows,
  stateToParams,
  windowRange,
} from "./stationGrid";

const unit = (
  key: string,
  name: string,
  area: string,
  municipality: string | null,
  operatingCapacityMw: number | null,
): Unit => ({
  key,
  name,
  area,
  municipality,
  centre: null,
  hasSeries: true,
  rankingEligible: true,
  loadHeadroomEligible: true,
  reverseHeadroomEligible: true,
  operatingCapacityMw,
});
const AREAS = ["A", "B", "C"];
const units = [
  unit("B/2", "Beta", "B", "Town 2", 30),
  unit("A/3", "Alpha", "A", "Town 1", 20),
  unit("A/1", "Gamma", "A", "Town 1", null),
  unit("C/1", "Delta", "C", null, 10),
];
// Headroom values by unit index: generation has a value for B/2 and A/3 only; load for A/3 only.
const rows = buildRows(units, [NaN, 5, NaN, NaN], [9, 1, NaN, NaN]);

describe("the station grid's rows", () => {
  it("lists every unit, in the register's order by default: area, then key", () => {
    expect(sortRows(rows, null, AREAS).map((r) => r.unit.key)).toEqual(["A/1", "A/3", "B/2", "C/1"]);
  });
  it("reads a missing headroom value as no value, never as zero", () => {
    expect(rows.map((r) => r.generation)).toEqual([9, 1, undefined, undefined]);
    expect(rows.map((r) => r.load)).toEqual([undefined, 5, undefined, undefined]);
  });
});

describe("the filters", () => {
  it("combine with and, and clearing them restores the list", () => {
    expect(filterRows(rows, { ...EMPTY, areas: ["A"] }).map((r) => r.unit.key)).toEqual(["A/3", "A/1"]);
    expect(
      filterRows(rows, { ...EMPTY, areas: ["A"], municipalities: ["Town 1"], status: "value" }).map((r) => r.unit.key),
    ).toEqual(["A/3"]);
    expect(filterRows(rows, EMPTY)).toHaveLength(4);
  });
  it("filter on whether the reverse-flow side has a value, with no threshold", () => {
    expect(
      filterRows(rows, { ...EMPTY, status: "value" })
        .map((r) => r.unit.key)
        .sort(),
    ).toEqual(["A/3", "B/2"]);
    expect(
      filterRows(rows, { ...EMPTY, status: "none" })
        .map((r) => r.unit.key)
        .sort(),
    ).toEqual(["A/1", "C/1"]);
  });
  it("search by name or key, together with the filters", () => {
    expect(filterRows(rows, { ...EMPTY, text: "alpha" }).map((r) => r.unit.key)).toEqual(["A/3"]);
    expect(filterRows(rows, { ...EMPTY, text: "A/", areas: ["B"] })).toHaveLength(0);
  });
  it("limit to the map's extent when asked", () => {
    expect(filterRows(rows, { ...EMPTY, inView: true }, (u) => u.area === "C").map((r) => r.unit.key)).toEqual(["C/1"]);
  });
});

describe("the sort", () => {
  it("orders by the register's own attributes in both directions, with the key as the stable second order", () => {
    expect(sortRows(rows, { column: "station", dir: "asc" }, AREAS).map((r) => r.unit.name)).toEqual([
      "Alpha",
      "Beta",
      "Delta",
      "Gamma",
    ]);
    expect(sortRows(rows, { column: "capacity", dir: "desc" }, AREAS).map((r) => r.unit.key)).toEqual([
      "B/2",
      "A/3",
      "C/1",
      "A/1",
    ]);
    expect(sortRows(rows, { column: "municipality", dir: "asc" }, AREAS).map((r) => r.unit.key)).toEqual([
      "A/1",
      "A/3",
      "B/2",
      "C/1",
    ]);
  });
  it("puts a station with no value in the column last, in either direction", () => {
    expect(
      sortRows(rows, { column: "capacity", dir: "asc" }, AREAS)
        .map((r) => r.unit.key)
        .at(-1),
    ).toBe("A/1");
    expect(
      sortRows(rows, { column: "capacity", dir: "desc" }, AREAS)
        .map((r) => r.unit.key)
        .at(-1),
    ).toBe("A/1");
  });
  it("orders by a headroom value with the stations that have none after the ordered ones, by key, and counts both", () => {
    const desc = sortRows(rows, { column: "generation", dir: "desc" }, AREAS).map((r) => r.unit.key);
    expect(desc).toEqual(["B/2", "A/3", "A/1", "C/1"]);
    const asc = sortRows(rows, { column: "generation", dir: "asc" }, AREAS).map((r) => r.unit.key);
    expect(asc).toEqual(["A/3", "B/2", "A/1", "C/1"]);
    expect(orderCounts(rows, { column: "generation", dir: "desc" })).toEqual({ withValue: 2, none: 2 });
    expect(orderCounts(rows, { column: "load", dir: "asc" })).toEqual({ withValue: 1, none: 3 });
    expect(orderCounts(rows, { column: "capacity", dir: "asc" })).toBeNull();
    expect(orderCounts(rows, null)).toBeNull();
  });
  it("is the same list when run twice (stable)", () => {
    const a = sortRows(rows, { column: "area", dir: "asc" }, AREAS).map((r) => r.unit.key);
    expect(sortRows(rows, { column: "area", dir: "asc" }, AREAS).map((r) => r.unit.key)).toEqual(a);
  });
});

describe("the address", () => {
  it("round-trips the filters, the search, the sort and the map-view toggle", () => {
    const state = {
      areas: ["A", "B"],
      municipalities: ["Town 1"],
      status: "value" as const,
      text: "alp",
      sort: { column: "capacity" as const, dir: "desc" as const },
      inView: true,
    };
    const params = stateToParams(state, new URLSearchParams("lang=ja"));
    expect(params.get("lang")).toBe("ja");
    expect(paramsToState(params)).toEqual(state);
  });
  it("follows an address that asks to order by a headroom value, and not one that asks for a column the grid lacks", () => {
    expect(paramsToState(new URLSearchParams({ "g.sort": "load:desc" })).sort).toEqual({ column: "load", dir: "desc" });
    expect(paramsToState(new URLSearchParams({ "g.sort": "generation:asc" })).sort).toEqual({
      column: "generation",
      dir: "asc",
    });
    for (const bad of ["headroom:desc", "value:asc", "capacity:sideways"])
      expect(paramsToState(new URLSearchParams({ "g.sort": bad })).sort).toBeNull();
  });
  it("is empty for an address with no grid keys", () => {
    expect(isFiltered(paramsToState(new URLSearchParams("lang=en")))).toBe(false);
  });
});

describe("windowRange", () => {
  it("draws a few rows at the top of a register far larger than any screen", () => {
    const r = windowRange(0, 800, 136, 5968, 8);
    expect(r.first).toBe(0);
    expect(r.last).toBeLessThan(30);
  });
  it("reaches the last row at the end of the scroll, and never draws past the list", () => {
    const total = 5968;
    const slot = 136;
    const end = total * slot - 800;
    const r = windowRange(end, 800, slot, total, 8);
    expect(r.last).toBe(total);
    expect(r.first).toBeGreaterThan(total - 30);
  });
  it("covers every row of a 300-row list as the offset moves down by a screen at a time", () => {
    const seen = new Set<number>();
    for (let top = 0; top <= 300 * 136; top += 700) {
      const { first, last } = windowRange(top, 800, 136, 300, 8);
      for (let i = first; i < last; i++) seen.add(i);
    }
    expect(seen.size).toBe(300);
  });
});

describe("an order by a headroom value needs its three rows", () => {
  it("is followed where the key, count and count-all rows are served", () => {
    expect(effectiveSort({ column: "load", dir: "desc" }, true)).toEqual({ column: "load", dir: "desc" });
    expect(ORDER_ROWS).toHaveLength(3);
  });
  it("falls back to the default order where any row is absent, and leaves the register's columns alone", () => {
    expect(effectiveSort({ column: "load", dir: "desc" }, false)).toBeNull();
    expect(effectiveSort({ column: "generation", dir: "asc" }, false)).toBeNull();
    expect(effectiveSort({ column: "capacity", dir: "asc" }, false)).toEqual({ column: "capacity", dir: "asc" });
    expect(effectiveSort(null, false)).toBeNull();
  });
});
