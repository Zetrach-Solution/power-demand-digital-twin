import { PUBLISHED_COPY } from "virtual:published-copy";
import { beforeEach, describe, expect, it } from "vitest";
import { FIXTURE_YEAR } from "@/data/fixture";
import {
  clampToWindow,
  initialState,
  isWholeYear,
  MIN_WINDOW_HOURS,
  nearerEnd,
  nextPlayHour,
  normaliseWindow,
  useGrid,
  windowWithEnd,
} from "./store";
import { fromParams, fromParamsFull, toParams } from "./url";

// The time window (docs/design/spec-time-mode.md, #320): a drag sets it, the charts zoom into it, playback loops inside it, and nothing is averaged over it.

const HOURS = FIXTURE_YEAR.hours;
beforeEach(() => {
  useGrid.setState({ ...initialState });
  useGrid.getState().setYear(FIXTURE_YEAR);
});

describe("setting the window", () => {
  it("is the whole year by default", () => {
    expect(useGrid.getState().timeWindow).toEqual([0, HOURS - 1]);
    expect(isWholeYear(useGrid.getState().timeWindow)).toBe(true);
  });
  it("keeps a brushed span in order, inclusive, whichever way it was dragged", () => {
    useGrid.getState().setTimeWindow([1200, 1000]);
    expect(useGrid.getState().timeWindow).toEqual([1000, 1200]);
    expect(isWholeYear(useGrid.getState().timeWindow)).toBe(false);
  });
  it("never gets shorter than a day, and a short span grows about its middle inside the year", () => {
    expect(MIN_WINDOW_HOURS).toBe(24);
    expect(normaliseWindow([100, 100])).toEqual([88, 111]);
    expect(normaliseWindow([0, 3])).toEqual([0, 23]);
    expect(normaliseWindow([HOURS - 2, HOURS - 1])).toEqual([HOURS - 24, HOURS - 1]);
    expect(normaliseWindow([-50, 99_999])).toEqual([0, HOURS - 1]);
  });
  it("leaves the cursor where it is when it lies inside, and moves it to the nearest end when it does not", () => {
    useGrid.setState({ cursor: 1100 });
    useGrid.getState().setTimeWindow([1000, 1200]);
    expect(useGrid.getState().cursor).toBe(1100);
    useGrid.setState({ cursor: 50 });
    useGrid.getState().setTimeWindow([1000, 1200]);
    expect(useGrid.getState().cursor).toBe(1000);
    useGrid.setState({ cursor: 5000 });
    useGrid.getState().setTimeWindow([1000, 1200]);
    expect(useGrid.getState().cursor).toBe(1200);
  });
  it("does not stop playback", () => {
    useGrid.setState({ playing: true });
    useGrid.getState().setTimeWindow([1000, 1200]);
    expect(useGrid.getState().playing).toBe(true);
  });
  it("holds the cursor inside the window: the slider's limits are the window's", () => {
    useGrid.getState().setTimeWindow([1000, 1200]);
    useGrid.getState().setCursor(9000);
    expect(useGrid.getState().cursor).toBe(1200);
    useGrid.getState().setCursor(-3);
    expect(useGrid.getState().cursor).toBe(1000);
    expect(clampToWindow(1100.4, [1000, 1200])).toBe(1100);
  });
});

// A handle drag, an arrow key and a tap on the year track (WCAG 2.2 SC 2.5.7, #1592) move one end of the window by one rule.
describe("moving one end of the window", () => {
  it("moves the nearer end: the start outside on the left, the end outside on the right, either inside, and the start on a tie", () => {
    expect(nearerEnd([3000, 5000], 100)).toBe("from");
    expect(nearerEnd([3000, 5000], 8000)).toBe("to");
    expect(nearerEnd([3000, 5000], 3900)).toBe("from");
    expect(nearerEnd([3000, 5000], 4100)).toBe("to");
    expect(nearerEnd([3000, 5000], 4000)).toBe("from");
  });
  it("holds the moved end inside the year and leaves the other where it is", () => {
    expect(windowWithEnd([3000, 5000], "from", -40)).toEqual([0, 5000]);
    expect(windowWithEnd([3000, 5000], "to", 99_999)).toEqual([3000, HOURS - 1]);
    expect(windowWithEnd([0, HOURS - 1], "to", HOURS - 1)).toEqual([0, HOURS - 1]);
  });
  it("stops a day short of the other end", () => {
    expect(windowWithEnd([3000, 3030], "from", 3020)).toEqual([3030 - MIN_WINDOW_HOURS + 1, 3030]);
    expect(windowWithEnd([3000, 3030], "to", 2000)).toEqual([3000, 3000 + MIN_WINDOW_HOURS - 1]);
    expect(windowWithEnd([3000, 5000], "to", 3000 + MIN_WINDOW_HOURS - 1)).toEqual([3000, 3023]);
  });
  it("rounds a fractional hour", () => {
    expect(windowWithEnd([3000, 5000], "from", 1234.4)).toEqual([1234, 5000]);
    expect(windowWithEnd([3000, 5000], "to", 6000.6)).toEqual([3000, 6001]);
  });
});

describe("clearing the window", () => {
  it("returns to the whole year and keeps the cursor", () => {
    useGrid.getState().setTimeWindow([1000, 1200]);
    useGrid.getState().setCursor(1150);
    useGrid.getState().resetTimeWindow();
    expect(isWholeYear(useGrid.getState().timeWindow)).toBe(true);
    expect(useGrid.getState().cursor).toBe(1150);
  });
});

describe("playback loops inside the window", () => {
  it("steps one hour, and from the window's last hour back to its first", () => {
    expect(nextPlayHour(1000, [1000, 1200])).toBe(1001);
    expect(nextPlayHour(1199, [1000, 1200])).toBe(1200);
    expect(nextPlayHour(1200, [1000, 1200])).toBe(1000);
  });
  it("never leaves the window over a whole loop and more", () => {
    let h = 1000;
    const seen = new Set<number>();
    for (let i = 0; i < 500; i++) {
      h = nextPlayHour(h, [1000, 1200]);
      seen.add(h);
    }
    expect(Math.min(...seen)).toBe(1000);
    expect(Math.max(...seen)).toBe(1200);
    expect(seen.size).toBe(201);
  });
  it("loops the year when the window is the whole year", () => {
    expect(nextPlayHour(HOURS - 1, [0, HOURS - 1])).toBe(0);
    expect(nextPlayHour(41, [0, HOURS - 1])).toBe(42);
  });
  it("starts from the window's first hour when the cursor lies outside it", () => {
    expect(nextPlayHour(5, [1000, 1200])).toBe(1000);
    expect(nextPlayHour(5000, [1000, 1200])).toBe(1000);
  });
});

describe("the window in the URL", () => {
  it("round-trips as window=from,to", () => {
    const p = toParams({ ...initialState, cursor: 1100, timeWindow: [1000, 1200] }, new URLSearchParams("lang=ja"));
    expect(p.get("window")).toBe("1000,1200");
    expect(p.get("lang")).toBe("ja");
    expect(fromParams(p)).toMatchObject({ cursor: 1100, timeWindow: [1000, 1200] });
  });
  it("is absent for the whole year, and the earlier range keys are not written", () => {
    const p = toParams(useGrid.getState(), new URLSearchParams());
    expect(p.has("window")).toBe(false);
    expect(p.has("from")).toBe(false);
    expect(p.has("to")).toBe(false);
  });
  it("ignores a malformed or out-of-year window, and normalises a short one", () => {
    for (const bad of ["window=5", "window=a,b", "window=,5", "window=1,2,3", "window=0,99999"])
      expect(fromParams(new URLSearchParams(bad)).timeWindow).toBeUndefined();
    expect(fromParams(new URLSearchParams("window=200,100")).timeWindow).toEqual([100, 200]);
    expect(fromParams(new URLSearchParams("window=100,101")).timeWindow).toEqual([89, 112]);
  });
  it("resets to the whole year on Back or Forward to an address without it", () => {
    expect(fromParamsFull(new URLSearchParams("t=5")).timeWindow).toEqual([0, HOURS - 1]);
  });
  it("opens with the cursor inside the window it names", () => {
    useGrid.getState().hydrate(fromParams(new URLSearchParams("t=50&window=1000,1200")));
    expect(useGrid.getState().timeWindow).toEqual([1000, 1200]);
    expect(useGrid.getState().cursor).toBe(1000);
  });
  it("lets the opening hour seed the cursor only inside the window", () => {
    useGrid.getState().hydrate(fromParams(new URLSearchParams("window=1000,1200")));
    useGrid.getState().seed(5000, "AREA_A/S01");
    expect(useGrid.getState().cursor).toBe(1200);
  });
});

// The copy the build ships (read from this tree's copy files, as the page gets it), not the pinned snapshot the end-to-end specs read, which follows main.
describe("Range mean's copy is retired with it", () => {
  it("ships no range, Range mean, range time-mode or range map-chip row, in either language", () => {
    for (const lang of ["en", "ja"] as const) {
      const keys = Object.keys(PUBLISHED_COPY["workbench-controls"]![lang]!);
      expect(
        keys.filter((k) => /^(Range|Time mode, range|Time mode, slider disabled|Map chip, range)/.test(k)),
      ).toEqual([]);
    }
  });
  it("still ships the window's rows", () => {
    for (const lang of ["en", "ja"] as const)
      for (const k of ["Window, label", "Window, reset", "Window, start", "Window, end", "Time mode, hour"])
        expect(PUBLISHED_COPY["workbench-controls"]![lang]![k], `${lang} ${k}`).toBeTruthy();
  });
});
