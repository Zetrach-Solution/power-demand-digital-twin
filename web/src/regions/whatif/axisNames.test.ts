import { describe, expect, it, vi } from "vitest";
import { durationOption } from "./ScenarioHourly";

// The option builders are pure; the data hooks their files import reach for the browser, so they are stood in for.
vi.mock("@/data/hooks", () => ({}));
vi.mock("@/data", () => ({}));
import { lineOption } from "./SensitivityCurve";
import { tornadoOption } from "./Tornado";

// Every value axis of a What-if chart names its unit (#2035, IA rule 3): the option builders set the axis `name` they are given, never a bare axis.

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
type Axis = { type: string; name?: string };
const names = (o: unknown) => {
  const { xAxis, yAxis } = o as { xAxis: Axis; yAxis: Axis };
  return [xAxis, yAxis].filter((a) => a.type === "value").map((a) => a.name);
};

describe("What-if chart axis names", () => {
  it("the sensitivity curve names the size's axis and the value's", () => {
    expect(
      names(
        lineOption(
          [
            [0, 1],
            [5, 2],
          ],
          "MW",
          "h",
          "en",
          colours,
        ),
      ),
    ).toEqual(["MW", "h"]);
  });

  it("the tornado names its one value axis by the measure's unit", () => {
    const tornado = {
      measure: "overload_hours" as const,
      bars: [{ input: "size" as const, low: 1, high: 3, entered: 2, swing: 2 }],
    };
    expect(names(tornadoOption(tornado, ["Size"], "h", "en", colours))).toEqual(["h"]);
  });

  it("the duration curve names the hours axis and the value axis", () => {
    const o = durationOption(
      [{ values: [3, 1, 2], color: "c" }],
      null,
      "kW",
      "Hours of the year, sorted",
      "en",
      colours,
    );
    expect(names(o)).toEqual(["Hours of the year, sorted", "kW"]);
    expect(names(o).every((n) => typeof n === "string" && n.length > 0)).toBe(true);
  });
});
