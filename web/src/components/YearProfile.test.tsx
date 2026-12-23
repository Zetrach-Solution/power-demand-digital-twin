import { describe, expect, it } from "vitest";
import { dailyBand } from "@/lib/yearBand";
import { profileTop, yearProfileOption } from "@/lib/yearProfileOption";

// A year of hours, FY2024's 365 days.
const year = Float32Array.from({ length: 24 * 365 }, (_, h) =>
  Math.max(0, 10 + 6 * Math.sin(h / 24) - (h % 24 < 3 ? 12 : 0)),
);
const colours = {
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
type Opt = {
  series: { id: string; type: string; data: unknown[]; stack?: string }[];
  yAxis: { max: number; min: number };
  title: { text: string };
};
const build = (values: Float32Array) =>
  yearProfileOption({ band: dailyBand(values), lowestHour: 5000, lowValue: values[5000]!, lang: "en", colours }) as Opt;
const option = build(year);

describe("the year profile", () => {
  it("is a tinted daily band, the median line and one ring at the lowest hour, and nothing else", () => {
    // A transparent base and the stacked range make the band; the median is the line; the scatter is the ring. No peak mark, no maximum label, no project-size line.
    expect(option.series.map((s) => s.id)).toEqual(["band-base", "band", "median", "lowest"]);
    expect(option.series.map((s) => s.type)).toEqual(["line", "line", "line", "scatter"]);
    expect(option.series[0]!.stack).toBe("band");
    expect(option.series[1]!.stack).toBe("band");
    expect(option.series[3]!.data).toEqual([[Math.floor(5000 / 24), Math.min(year[5000]!, option.yAxis.max)]]);
    expect(option.series[2]!.data).toHaveLength(365);
  });
  it("has a value axis in MW floored at zero, topped at the last round tick within the largest daily maximum", () => {
    expect(option.title.text).toBe("MW");
    expect(option.yAxis.min).toBe(0);
    expect(option.yAxis.max).toBe(profileTop(dailyBand(year)));
    expect(option.yAxis.max).toBeGreaterThan(0);
    expect(option.yAxis.max).toBeLessThanOrEqual(Math.max(...dailyBand(year).max));
  });
  it("leaves a gap, not a zero, for a day with no finite hour", () => {
    const gap = Float32Array.from(year);
    for (let h = 48; h < 72; h++) gap[h] = Number.NaN;
    const o = build(gap);
    expect(o.series[2]!.data[2]).toBeNull();
    expect(o.series[2]!.data[1]).not.toBeNull();
  });
});
