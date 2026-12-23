import { beforeEach, describe, expect, it } from "vitest";
import { FIXTURE_YEAR } from "@/data/fixture";
import type { ChartColours } from "@/lib/chartTheme";
import { STATION_SERIES, stationToken } from "@/lib/stationColours";
import { dockMode, dockRange, HOURLY_UP_TO, timeDockOption, type DockRow } from "@/lib/timeDockOption";
import { dailyBand } from "@/lib/yearBand";
import { hourAtX, sparkRange } from "@/regions/TimeWindow";
import { MIN_WINDOW_HOURS, useGrid } from "@/state/store";

const HOURS = FIXTURE_YEAR.hours;
beforeEach(() => useGrid.getState().setYear(FIXTURE_YEAR));

const colours: ChartColours = {
  ink: "i",
  mute: "m",
  line: "l",
  accent: "a",
  accentWash: "w",
  muteSoft: "s",
  net: "n",
  pv: "p",
  demand: "d",
};

// A synthetic year: each day runs from -2 at midnight to +4 at noon, plus the station's offset.
const year = (offset: number) =>
  Float32Array.from({ length: HOURS }, (_, h) => offset - 2 + 6 * Math.sin((Math.PI * (h % 24)) / 24));
const row = (key: string, offset: number, strong: boolean): DockRow => {
  const values = year(offset);
  return { key, values, band: dailyBand(values), colour: `c-${key}`, wash: `w-${key}`, strong };
};

type Opt = {
  series: { id: string; data: [number, number | null][]; stack?: string; lineStyle: { opacity?: number } }[];
};
type Axis = { xAxis: { min: number; max: number } };

describe("the time dock's chart", () => {
  it("draws hours up to 8 days and each day's band over that", () => {
    expect(dockMode([0, HOURLY_UP_TO - 1])).toBe("hour");
    expect(dockMode([0, HOURLY_UP_TO])).toBe("band");
    expect(dockMode([0, HOURS - 1])).toBe("band");
  });

  it("is x-locked to the window and draws the band of the highlighted station only", () => {
    const rows = [row("A", 0, true), row("B", 10, false)];
    const o = timeDockOption({ rows, window: [0, HOURS - 1], lang: "en", colours }) as unknown as Opt & Axis;
    expect(o.xAxis.min).toBe(0);
    expect(o.xAxis.max).toBe(HOURS - 1);
    const ids = o.series.map((s) => s.id);
    expect(ids).toEqual(["zero", "B|median", "A|band-base", "A|band", "A|median"]);
    // One point a day, every one inside the window.
    const median = o.series.find((s) => s.id === "A|median")!;
    expect(median.data).toHaveLength(HOURS / 24);
    expect(median.data.every(([x]) => x >= 0 && x <= HOURS - 1)).toBe(true);
    // The other station is dimmed.
    expect(o.series.find((s) => s.id === "B|median")!.lineStyle.opacity).toBeLessThan(1);
  });

  it("over a short window draws each hour of it, and nothing outside it", () => {
    const o = timeDockOption({
      rows: [row("A", 0, true)],
      window: [240, 263],
      lang: "en",
      colours,
    }) as unknown as Opt & Axis;
    const line = o.series.find((s) => s.id === "A|hour")!;
    expect(line.data.map(([h]) => h)).toEqual(Array.from({ length: 24 }, (_, i) => 240 + i));
    expect(o.xAxis.min).toBe(240);
    expect(o.xAxis.max).toBe(263);
  });

  it("keeps zero and every drawn value in its range", () => {
    const [min, max] = dockRange([row("A", 0, true), row("B", 10, false)], [0, HOURS - 1]);
    expect(min).toBeLessThanOrEqual(-2);
    expect(max).toBeGreaterThanOrEqual(10);
  });
});

describe("the station colours", () => {
  it("start with series-5, series-4 and series-3, use each of the ten tokens once, and repeat from the eleventh", () => {
    expect([0, 1, 2].map(stationToken)).toEqual(["--series-5", "--series-4", "--series-3"]);
    expect(new Set(STATION_SERIES).size).toBe(10);
    expect(stationToken(10)).toBe(stationToken(0));
  });
});

describe("the year track's line", () => {
  it("keeps a tenth of the track free above and below the line, lays a flat year a tenth above the bottom, and is not drawn for a year without a value", () => {
    const [lo, hi] = sparkRange([1, 2, Number.NaN, 3])!;
    const fromBottom = (v: number) => (v - lo) / (hi - lo);
    expect(fromBottom(1)).toBeCloseTo(0.1);
    expect(fromBottom(3)).toBeCloseTo(0.9);
    const [flo, fhi] = sparkRange([4, 4])!;
    expect((4 - flo) / (fhi - flo)).toBeCloseTo(0.1);
    expect(sparkRange([Number.NaN, Number.NaN])).toBeNull();
  });
});

describe("the year track's pixel-to-hour mapping (#1409)", () => {
  // A phone's track at the whole year, 79 px from x = 10, and the same track once a window narrowed it to 27 px.
  const wide = { left: 10, width: 79 };
  const narrow = { left: 10, width: 27 };
  it("maps the track's ends to the year's first and last hour, rounds, and holds a pointer past either end inside the year", () => {
    expect(hourAtX(10, wide)).toBe(0);
    expect(hourAtX(89, wide)).toBe(HOURS - 1);
    expect(hourAtX(10 + 0.6 * 79, wide)).toBe(Math.round(0.6 * (HOURS - 1)));
    expect(hourAtX(-40, wide)).toBe(0);
    expect(hourAtX(400, wide)).toBe(HOURS - 1);
  });
  it("needs the box the gesture began on: read on the narrowed track, the same pointer is past the year's end", () => {
    const x = 10 + 0.6 * 79;
    expect(hourAtX(x, narrow)).toBe(HOURS - 1);
    expect(hourAtX(x, wide)).toBeLessThan(HOURS - 1 - MIN_WINDOW_HOURS);
  });
});
