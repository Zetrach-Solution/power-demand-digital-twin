import { describe, expect, it } from "vitest";
import { curveInset, curveOption, sampleCurve, type CurveInput } from "@/lib/curveOption";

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
const input = (over: Partial<CurveInput> = {}): CurveInput => ({
  lines: [{ values: [3, 2, 1, 0], colour: "accent", width: 2 }],
  range: [0, 3],
  yTicks: [0, 3],
  yFormat: (v) => String(v),
  xLabels: new Map([[0, "a"]]),
  unit: "MW",
  colours,
  ...over,
});

describe("curveOption", () => {
  it("draws the zero line below the lines and a gridline below that, each over every position", () => {
    const o = curveOption(input({ gridlines: [1, 2, 9] })) as { series: { id: string; data: number[]; z: number }[] };
    expect(o.series.map((s) => s.id)).toEqual(["grid-1", "grid-2", "zero", "line-0"]);
    expect(o.series.every((s) => s.data.length === 4)).toBe(true);
    expect(o.series.map((s) => s.z)).toEqual([0, 0, 1, 2]);
  });

  it("keeps the plot exactly at the inset, and leaves room below for a line that names the axis", () => {
    const plain = curveOption(input()) as { grid: { bottom: number } };
    const named = curveOption(input({ xUnit: "hours" })) as { grid: { bottom: number } };
    expect(named.grid.bottom).toBeGreaterThan(plain.grid.bottom);
  });

  it("labels only the chosen positions", () => {
    const o = curveOption(input()) as {
      xAxis: { axisLabel: { interval: (i: number) => boolean; formatter: (v: string) => string } };
    };
    expect([0, 1, 2, 3].map(o.xAxis.axisLabel.interval)).toEqual([true, false, false, false]);
    expect(o.xAxis.axisLabel.formatter("0")).toBe("a");
  });

  it("breaks a line where it has no value, draws a station's own colour dimmed, and stacks a band under the lines", () => {
    const o = curveOption(
      input({
        lines: [{ values: [3, Number.NaN, 1, 0], colour: "accent", token: "--series-5", opacity: 0.55, width: 1 }],
        band: { lo: [1, 1, Number.NaN, 0], hi: [4, 3, 2, 1], token: "--series-5" },
        resolve: (token, alpha = 1) => `${token}@${alpha}`,
      }),
    ) as {
      series: {
        id: string;
        data: (number | null)[];
        stack?: string;
        lineStyle: { color?: string; opacity?: number };
        areaStyle?: { color: string };
      }[];
    };
    expect(o.series.map((s) => s.id)).toEqual(["zero", "band-base", "band", "line-0"]);
    const line = o.series.find((s) => s.id === "line-0")!;
    expect(line.data).toEqual([3, null, 1, 0]);
    expect(line.lineStyle).toMatchObject({ color: "--series-5@1", opacity: 0.55 });
    expect(o.series.find((s) => s.id === "band")!.areaStyle).toEqual({ color: "--series-5@0.25" });
    expect(o.series.find((s) => s.id === "band")!.data).toEqual([3, 2, null, 1]);
    expect(o.series.filter((s) => s.stack === "band")).toHaveLength(2);
  });
});

describe("curveOption bare", () => {
  type Option = {
    title: { show: boolean };
    grid: { left: number; right: number; top: number; bottom: number };
    xAxis: { boundaryGap: boolean; axisLabel: { show: boolean } };
    yAxis: { axisLabel: { show: boolean } };
    series: { id: string; data: (number | null)[] }[];
  };

  it("fills its box with the line alone: no unit, no labels, no zero line, each value at the middle of its position", () => {
    const o = curveOption(input({ bare: true })) as Option;
    expect(o.title.show).toBe(false);
    expect(o.grid).toMatchObject({ left: 0, right: 0, top: 0, bottom: 0 });
    expect(curveInset({ bare: true, xUnit: "hours" })).toEqual({ left: 0, right: 0, top: 0, bottom: 0 });
    expect(o.xAxis.boundaryGap).toBe(true);
    expect(o.xAxis.axisLabel.show).toBe(false);
    expect(o.yAxis.axisLabel.show).toBe(false);
    expect(o.series.map((s) => s.id)).toEqual(["line-0"]);
    expect(o.series[0]!.data).toEqual([3, 2, 1, 0]);
  });

  it("keeps the frame of a chart that is not bare", () => {
    const o = curveOption(input()) as Option;
    expect(o.title.show).toBe(true);
    expect(o.grid).toMatchObject(curveInset({}));
    expect(o.xAxis.boundaryGap).toBe(false);
    expect(o.series.map((s) => s.id)).toContain("zero");
  });
});

describe("curveOption marks", () => {
  type Mark = {
    value: [number, number];
    symbolSize: number;
    itemStyle: { color: string; borderColor: string; opacity: number };
  };
  type Option = { series: { id: string; type: string; z: number; clip?: boolean; data: Mark[] }[] };

  it("draws no point series when there are no marks", () => {
    const o = curveOption(input()) as Option;
    expect(o.series.some((s) => s.id === "marks")).toBe(false);
  });

  it("draws each mark as a point over the lines, at the position nearest its place along the axis, filled or ringed on the surface", () => {
    const o = curveOption(
      input({
        lines: [{ values: [5, 4, 3, 2, 1], colour: "accent", width: 2 }],
        marks: [
          { at: 0.9, value: 2.2, filled: true, size: 5 },
          { at: 0.5, value: 3, filled: false, size: 5 },
        ],
        resolve: (token) => `${token}!`,
      }),
    ) as Option;
    const marks = o.series.find((s) => s.id === "marks")!;
    expect(marks.type).toBe("scatter");
    expect(marks.z).toBeGreaterThan(o.series.find((s) => s.id === "line-0")!.z);
    expect(marks.clip).toBe(false);
    expect(marks.data.map((d) => d.value)).toEqual([
      [4, 2.2],
      [2, 3],
    ]);
    expect(marks.data.map((d) => d.itemStyle.color)).toEqual(["i", "--surface!"]);
    expect(marks.data.every((d) => d.itemStyle.borderColor === "i" && d.itemStyle.opacity === 1)).toBe(true);
    // The ring is part of the size: the outer diameter is the size asked for.
    expect(marks.data[0]!.symbolSize).toBe(3.5);
  });
});

describe("sampleCurve", () => {
  it("takes the first and the last value and the count asked for", () => {
    const n = 24 * 365; // a year of hours, FY2024's
    const v = Array.from({ length: n }, (_, i) => n - i);
    const s = sampleCurve(v, 201);
    expect(s).toHaveLength(201);
    expect(s[0]).toBe(n);
    expect(s[200]).toBe(1);
  });
});
