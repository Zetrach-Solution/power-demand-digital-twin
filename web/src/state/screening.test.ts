import { readFileSync } from "node:fs";
import { beforeEach, describe, expect, it } from "vitest";
import { toParams } from "./url";
import { initialState, useGrid } from "./store";

// Multi-site screening on the map (#1989): the run's stations are ringed beside the grid's, and a pick keeps them, where it clears the grid's.

beforeEach(() => useGrid.setState({ ...initialState }));

describe("the screening", () => {
  it("is kept through a pick, a pick added to the set and a cleared selection; the grid's set is not", () => {
    const { setScreening, show, select } = useGrid.getState();
    setScreening(["A/1", "B/2", "C/3"]);
    show(["D/4"]);
    select("B/2");
    expect(useGrid.getState().screening).toEqual(["A/1", "B/2", "C/3"]);
    expect(useGrid.getState().shown).toEqual([]);
    select("C/3", true);
    select(null);
    expect(useGrid.getState().screening).toEqual(["A/1", "B/2", "C/3"]);
    setScreening([]);
    expect(useGrid.getState().screening).toEqual([]);
  });

  it("is never written to the address", () => {
    useGrid.getState().setScreening(["A/1", "B/2"]);
    const p = toParams(useGrid.getState(), new URLSearchParams(), { tabs: true }).toString();
    expect(p).not.toMatch(/A%2F1|A\/1|screen/);
  });
});

describe("one fit rule", () => {
  // The grid's Show on map and the screening's both take their box from geo's centresView; neither computes one of its own.
  it.each(["../regions/headroom/HeadroomMap.tsx", "../regions/whatif/Sites.tsx"])(
    "%s fits through centresView",
    (f) => {
      const src = readFileSync(new URL(f, import.meta.url), "utf-8");
      expect(src).toMatch(/centresView\(units,/);
      expect(src).not.toMatch(/Math\.min\(\.\.\.lon\)/);
    },
  );
});
