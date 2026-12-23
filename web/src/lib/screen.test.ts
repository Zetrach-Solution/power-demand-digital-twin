import { PUBLISHED_COPY } from "virtual:published-copy";
import { describe, expect, it } from "vitest";
import {
  combineMarks,
  complete,
  decodeScreen,
  encodeScreen,
  meets,
  parseArg,
  parseValue,
  screen,
  yearStatistic,
  type Condition,
} from "./screen";

const c = (
  op: Condition["op"],
  value: number | null,
  high: number | null = null,
  quantity: Condition["quantity"] = "net",
  statistic: Condition["statistic"] = "hour",
  arg: number | null = null,
): Condition => ({
  quantity,
  op,
  value,
  high,
  statistic,
  arg,
});
const all = () => true;
const N = Number.NaN;

describe("one condition", () => {
  it("compares the station's own value with the member's, each operator as named", () => {
    expect([meets(c("above", 3), 3), meets(c("above", 3), 3.1)]).toEqual([false, true]);
    expect([meets(c("below", 3), 3), meets(c("below", 3), 2.9)]).toEqual([false, true]);
    expect([meets(c("at least", 3), 3), meets(c("at least", 3), 2.9)]).toEqual([true, false]);
    expect([meets(c("at most", 3), 3), meets(c("at most", 3), 3.1)]).toEqual([true, false]);
    // Between includes both ends, whichever value was typed first.
    expect([meets(c("between", 5, 1), 1), meets(c("between", 5, 1), 5), meets(c("between", 5, 1), 5.1)]).toEqual([
      true,
      true,
      false,
    ]);
  });
  it("takes a typed number, negative, zero or positive, and nothing else", () => {
    expect(["-2.5", "0", "1,200", "−3"].map(parseValue)).toEqual([-2.5, 0, 1200, -3]);
    expect(["", " ", "3 MW", "abc", "1e3"].map(parseValue)).toEqual([null, null, null, null, null]);
  });
  it("takes a statistic's own number only as the API accepts it", () => {
    // p: a whole number from 1 to 99.
    expect(["1", "50", "99"].map((s) => parseArg("percentile", s))).toEqual([1, 50, 99]);
    expect(["0", "100", "50.5", "-5", "", "5x"].map((s) => parseArg("percentile", s))).toEqual(Array(6).fill(null));
    // x: a plain decimal in MW, at most seven whole and six decimal digits and 1,000,000 either way.
    expect(["-2.5", "0", "1,000,000", "0.000001"].map((s) => parseArg("hours above", s))).toEqual([-2.5, 0, 1e6, 1e-6]);
    expect(["1e3", "1000001", "0.0000001", "12345678", ""].map((s) => parseArg("hours above", s))).toEqual(
      Array(5).fill(null),
    );
    // Any other statistic takes none.
    expect(parseArg("largest", "3")).toBeNull();
  });
  it("reads full-width digits, commas and minus signs typed with a Japanese IME as numbers, and adds no other rule", () => {
    expect(["１２０", "－５", "１，２００"].map(parseValue)).toEqual([120, -5, 1200]);
    expect(parseArg("percentile", "５０")).toBe(50);
    expect(parseArg("hours above", "－２．５")).toBe(-2.5);
    expect(["１e３", "３ MW", "ａｂｃ"].map(parseValue)).toEqual([null, null, null]);
    expect(parseArg("hours above", "１e３")).toBeNull();
  });
  it("is complete with a year statistic only when the statistic's own number is typed, and headroom has no year statistic", () => {
    expect(complete(c("above", 3, null, "net", "percentile"))).toBe(false);
    expect(complete(c("above", 3, null, "net", "percentile", 90))).toBe(true);
    expect(complete(c("above", 3, null, "net", "largest"))).toBe(true);
    expect(complete(c("above", 3, null, "headroom", "percentile"))).toBe(true);
    expect(yearStatistic(c("above", 3, null, "headroom", "largest"))).toBe(false);
    expect(yearStatistic(c("above", 3, null, "pv", "smallest"))).toBe(true);
    expect(yearStatistic(c("above", 3))).toBe(false);
  });
});

describe("the screen over the stations", () => {
  it("screens nothing until a value is typed: no default", () => {
    expect(screen([c("above", null)], "all", [Float32Array.from([1, 2])], 2, all)).toBeNull();
    expect(screen([c("between", 1, null)], "all", [Float32Array.from([1, 2])], 2, all)).toBeNull();
    expect(screen([], "all", [], 2, all)).toBeNull();
  });
  it("counts n and w on the decided stations, and puts a station with no value in neither", () => {
    const r = screen([c("above", 0)], "all", [Float32Array.from([-1, 2, N, 5, 0])], 5, all)!;
    expect(r.flags).toEqual([false, true, false, true, false]);
    expect({ n: r.n, w: r.w, k: r.k, total: r.total }).toEqual({ n: 2, w: 4, k: 1, total: 5 });
  });
  it("counts in the breadcrumb's scope only, and flags the whole map", () => {
    const r = screen([c("above", 0)], "all", [Float32Array.from([1, 2, 3, 4])], 4, (i) => i < 2)!;
    expect(r.flags).toEqual([true, true, true, true]);
    expect({ n: r.n, w: r.w, k: r.k, total: r.total }).toEqual({ n: 2, w: 2, k: 0, total: 2 });
  });
  it("under All conditions, decides a station only with a value for every condition", () => {
    const a = Float32Array.from([5, 5, N, 1]);
    const b = Float32Array.from([5, N, 5, 5]);
    const r = screen([c("above", 3), c("above", 3, null, "headroom")], "all", [a, b], 4, all)!;
    expect(r.flags).toEqual([true, false, false, false]);
    expect({ n: r.n, w: r.w, k: r.k }).toEqual({ n: 1, w: 2, k: 2 });
  });
  it("under Any condition, follows the Validator's decided-stations rule (the spec's second fixture)", () => {
    // 0: meets the first on a value, no value for the second: decided, within.
    // 1: a value for both, meets neither: decided, not within.
    // 2: no value for the first, does not meet the second: not decided, in the not-decided count.
    // 3: meets both.
    const a = Float32Array.from([5, 1, N, 5]);
    const b = Float32Array.from([N, 1, 1, 5]);
    const r = screen([c("above", 3), c("above", 3, null, "headroom")], "any", [a, b], 4, all)!;
    expect(r.flags).toEqual([true, false, false, true]);
    expect({ n: r.n, w: r.w, k: r.k, total: r.total }).toEqual({ n: 2, w: 3, k: 1, total: 4 });
  });
  it("waits while a served value has not arrived", () => {
    expect(screen([c("above", 3)], "all", [undefined], 2, all)).toBeNull();
  });
  it("says there are no values when a condition has no value at any station, whatever the cause, and flags no station", () => {
    // A refusal or a run with no frame of the variable reaches the screen as no value at every station; an empty answer as no values at all.
    for (const v of [Float32Array.from([N, N, N]), new Float32Array(0)]) {
      const r = screen([c("above", 0)], "all", [v], 3, all)!;
      expect(r.noValues).toBe(true);
      expect(r.flags).toEqual([false, false, false]);
    }
    // Under Any condition too: the other condition's values do not stand in for the missing one.
    const r = screen(
      [c("above", 0), c("above", 0, null, "pv")],
      "any",
      [Float32Array.from([1, 2, 3]), Float32Array.from([N, N, N])],
      3,
      all,
    )!;
    expect(r.noValues).toBe(true);
    expect(r.flags).toEqual([false, false, false]);
    // One station with a value is enough for a count.
    const one = screen([c("above", 0)], "all", [Float32Array.from([N, 2, N])], 3, all)!;
    expect(one.noValues).toBe(false);
    expect({ n: one.n, w: one.w, k: one.k }).toEqual({ n: 1, w: 1, k: 2 });
  });
  it("marks a station only where a mark and a screen both hold, when both are set", () => {
    expect(combineMarks([true, true, false], [true, false, false])).toEqual([true, false, false]);
    expect(combineMarks(undefined, [true])).toEqual([true]);
    expect(combineMarks([false], undefined)).toEqual([false]);
    expect(combineMarks(undefined, undefined)).toBeUndefined();
  });
});

describe("the screen in the address", () => {
  it("reopens the same conditions and mode, with an untyped value kept empty", () => {
    const conditions = [c("between", -2, 4.5), c("at least", 1, null, "headroom"), c("below", null)];
    const text = encodeScreen(conditions, "any");
    expect(decodeScreen(text)).toEqual({ conditions, mode: "any" });
    expect(encodeScreen([], "all")).toBe("");
    // PV and total demand at the hour travel the same way.
    const atHour = [c("above", 3, null, "pv"), c("at most", 120, null, "demand")];
    expect(decodeScreen(encodeScreen(atHour, "all"))).toEqual({ conditions: atHour, mode: "all" });
  });
  it("carries a year statistic and its number, and reopens a link with none at the selected hour", () => {
    const year = [
      c("above", 3, null, "net", "largest"),
      c("between", 2, 5, "pv", "percentile", 90),
      c("at least", 100, null, "demand", "hours above", -2.5),
    ];
    const text = encodeScreen(year, "all");
    expect(text).toBe("all!net~gt~3~~max~!pv~bt~2~5~pct~90!demand~ge~100~~hrs~-2.5");
    expect(decodeScreen(text)).toEqual({ conditions: year, mode: "all" });
    // A link from before the year statistics: the statistic is the selected hour.
    expect(decodeScreen("all!net~gt~3").conditions).toEqual([c("above", 3)]);
    // A headroom condition takes no statistic, and an unknown one is dropped.
    expect(decodeScreen("all!headroom~gt~3~~max~").conditions).toEqual([]);
    expect(decodeScreen("all!net~gt~3~~toString~").conditions).toEqual([]);
  });
  it("drops what it does not know, and keeps at most three conditions", () => {
    expect(decodeScreen("all!gross~gt~3!net~zz~1").conditions).toEqual([]);
    expect(decodeScreen("all!net~gt~1!net~gt~2!net~gt~3!net~gt~4").conditions).toHaveLength(3);
    expect(decodeScreen(null)).toEqual({ conditions: [], mode: "all" });
  });
});

describe("the screen's words", () => {
  // The Validator's ruling and the spec: none of these in the control, its tag, its tooltips or its export: no verdict word and (decision 0044) no best, worst, No. 1 or top-N wording.
  const FORBIDDEN =
    /\b(unusual|anomal\w*|outliers?|alerts?|violating|overloaded|at risk|critical|peaks?|best|worst|no\.\s?1|top\s?(n|\d+))\b/i;
  const rows = Object.entries(PUBLISHED_COPY["workbench"]!).flatMap(([lang, r]) =>
    Object.entries(r)
      .filter(([k]) => k.startsWith("Screen, "))
      .map(([k, text]) => ({ k, lang, text })),
  );
  it("are served in both languages", () => {
    expect(rows.filter((r) => r.lang === "en").length).toBeGreaterThan(30);
    expect(rows.filter((r) => r.lang === "ja").length).toBeGreaterThan(30);
  });
  it("carry no verdict word and no best, worst, No. 1 or top-N wording", () => {
    for (const { k, lang, text } of rows.filter((r) => r.lang === "en"))
      expect(text, `${k} (${lang})`).not.toMatch(FORBIDDEN);
  });
});
