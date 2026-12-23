import { beforeEach, expect, test } from "vitest";
import { FIXTURE_YEAR } from "@/data/fixture";
import { initialState as opening, useGrid } from "./store";
import { canonical, fromParams, fromParamsFull, onlyCursorDiffers, scenarioRunOf, toParams, withRun } from "./url";

// The store once the bundle has named the fixture's year: the whole of it is the window.
beforeEach(() => {
  useGrid.setState({ ...opening });
  useGrid.getState().setYear(FIXTURE_YEAR);
});
const initialState = { ...opening, year: FIXTURE_YEAR, timeWindow: [0, FIXTURE_YEAR.hours - 1] as [number, number] };

test("a reload resumes the scenario run the address names, and a state write keeps it", () => {
  const run = "00000000-0000-4000-8000-000000000001";
  const p = toParams(initialState, new URLSearchParams(`run=${run}`));
  expect(scenarioRunOf(p)).toBe(run);
  expect(scenarioRunOf(new URLSearchParams("run=not-a-uuid"))).toBeNull();
  expect(scenarioRunOf(new URLSearchParams(""))).toBeNull();
});

test("a reload resumes a scenario comparison's second run, UUID-checked like the first, and a state write keeps it", () => {
  const second = "00000000-0000-4000-8000-000000000002";
  const p = toParams(initialState, new URLSearchParams(`compare=${second}`));
  expect(scenarioRunOf(p, "compare")).toBe(second);
  expect(scenarioRunOf(p)).toBeNull();
  expect(scenarioRunOf(new URLSearchParams("compare=../runs"), "compare")).toBeNull();
});

test("withRun sets and replaces run, adds and drops compare, and leaves every other key alone", () => {
  const [a, b, c] = ["1", "2", "3"].map((n) => `00000000-0000-4000-8000-00000000000${n}`) as [string, string, string];
  const base = new URLSearchParams("t=4739&st=AREA_A%2FS01&tab=whatif&lang=ja");
  const first = withRun(base, a, null);
  expect(first.get("run")).toBe(a);
  expect(first.has("compare")).toBe(false);
  const pair = withRun(first, b, c);
  expect([pair.get("run"), pair.get("compare")]).toEqual([b, c]);
  const ended = withRun(pair, b, null);
  expect(ended.get("run")).toBe(b);
  expect(ended.has("compare")).toBe(false);
  for (const k of ["t", "st", "tab", "lang"]) expect(ended.get(k)).toBe(base.get(k));
  // The input is not changed.
  expect(base.has("run")).toBe(false);
});

test("a state write after the router's params took the run keeps it (#1719)", () => {
  const run = "00000000-0000-4000-8000-000000000001";
  const p = toParams({ ...initialState, direction: "load" }, withRun(new URLSearchParams("lang=en"), run, null));
  expect(scenarioRunOf(p)).toBe(run);
  expect(p.get("dir")).toBe("load");
});

test("a state round-trips through the URL, and lang is left alone", () => {
  const state = {
    ...initialState,
    cursor: 3000,
    timeWindow: [100, 200] as [number, number],
    stations: ["AREA_A/S01", "AREA_B/S06"],
    focus: "AREA_A/S01",
    areas: ["AREA_A"],
    series: ["pv"] as "pv"[],
  };
  const p = toParams(state, new URLSearchParams("lang=ja"));
  expect(p.get("lang")).toBe("ja");
  const back = fromParams(p);
  expect(back).toMatchObject({
    cursor: 3000,
    timeWindow: [100, 200],
    stations: ["AREA_B/S06", "AREA_A/S01"],
    focus: "AREA_A/S01",
    areas: ["AREA_A"],
    series: ["pv"],
  });
});

test("the time dock draws one variable: an address that names several opens on the first", () => {
  expect(fromParams(new URLSearchParams("series=demand,net"))).toEqual({ series: ["demand"] });
  expect(fromParams(new URLSearchParams("series=bogus,pv"))).toEqual({ series: ["pv"] });
});

test("invalid or absent parameters override nothing", () => {
  expect(fromParams(new URLSearchParams("t=99999&window=5&series=bogus"))).toEqual({});
  expect(fromParams(new URLSearchParams("t=12"))).toEqual({ cursor: 12 });
});

test("defaults leave the URL clean", () => {
  const p = toParams(initialState, new URLSearchParams());
  expect([...p.keys()]).toEqual(["t"]);
});

test("a net-flow address carries no tab, whatever tab the store holds", () => {
  const p = toParams({ ...initialState, tab: "data" }, new URLSearchParams("layer=net&lang=en"));
  expect(p.has("tab")).toBe(false);
  expect(fromParams(p)).not.toHaveProperty("tab");
  expect(fromParamsFull(p)).not.toHaveProperty("tab");
});

test("a headroom address names its tab and round-trips it; Back to an address without one opens the Headroom tab", () => {
  const opts = { tabs: true };
  expect(toParams(initialState, new URLSearchParams("layer=headroom"), opts).get("tab")).toBe("headroom");
  const p = toParams({ ...initialState, tab: "method" }, new URLSearchParams("layer=headroom"), opts);
  expect(p.get("tab")).toBe("method");
  expect(fromParams(p, opts)).toMatchObject({ tab: "method" });
  expect(fromParams(new URLSearchParams("tab=bogus"), opts)).toEqual({});
  expect(fromParamsFull(new URLSearchParams("layer=headroom"), opts)).toMatchObject({ tab: "headroom" });
});

test("an old net-flow link with a tab loads as if it had none, and the next write drops it without a history entry", () => {
  const old = new URLSearchParams("layer=net&lang=en&t=12&tab=profile");
  expect(fromParams(old)).toEqual({ cursor: 12 });
  expect(fromParams(new URLSearchParams("tab=data"))).toEqual({});
  const next = toParams({ ...initialState, cursor: 12 }, old);
  expect(next.has("tab")).toBe(false);
  expect(next.get("lang")).toBe("en");
  expect(canonical(next)).not.toBe(canonical(old));
  expect(onlyCursorDiffers(next, old)).toBe(true);
});
