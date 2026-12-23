import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { ApiError } from "@/data/api";
import { createFixtureData } from "@/data/fixture";
import BOUNDS from "@/data/scenarioBounds.json" with { type: "json" };
import {
  PROBLEMS_MAX,
  SHAPE_BOUNDS,
  fileBytesMax,
  fiscalYearHours,
  parseLoadProfile,
  profileRefusal,
  tooLarge,
} from "./customProfile";
import { NEW_PART, blockers, specOf, type Part } from "./whatIf";

// A custom load profile from the member's own CSV (#1930): the form's checks before Run, and the API's refused hours mapped back to the file's rows.

const H = 24; // a short year keeps each case readable; the rules take the hours as given
const lines = (values: (string | number)[]) => values.join("\n");
const problemsOf = (text: string, hours = H) => {
  const got = parseLoadProfile(text, hours);
  return "problems" in got ? got.problems : [];
};

describe("parseLoadProfile", () => {
  it("reads one value per line into shape_kw, with its peak hour", () => {
    const values = Array.from({ length: H }, (_, h) => (h === 17 ? 9.5 : 1));
    expect(parseLoadProfile(lines(values), H)).toEqual({ shape_kw: values, header: false, peakHour: 17 });
  });
  it("takes a first line that is not a number as a header, strips a BOM, reads CRLF and drops trailing empty lines", () => {
    const text = `load_kw\r\n${Array.from({ length: H }, () => "2.5").join("\r\n")}\r\n\r\n\n`;
    expect(parseLoadProfile(text, H)).toMatchObject({ header: true, shape_kw: new Array(H).fill(2.5) });
    // A BOM before a first value is stripped, so that line is a value, not a header.
    const bom = String.fromCharCode(0xfeff);
    expect(parseLoadProfile(bom + lines(new Array(H).fill(3)), H)).toMatchObject({ header: false });
    expect(parseLoadProfile(`${bom}kW\r\n${lines(new Array(H).fill(3))}`, H)).toMatchObject({ header: true });
  });
  it("names each rule by the file's own line, the header counted", () => {
    const values: (string | number)[] = ["kW", ...new Array<number>(H).fill(1)];
    values[2] = "x";
    values[3] = "1,5";
    values[4] = -1;
    values[5] = SHAPE_BOUNDS.maximum * 2;
    values[6] = "";
    expect(problemsOf(lines(values))).toEqual([
      { row: 3, rule: "number" },
      { row: 4, rule: "columns" },
      { row: 5, rule: "below" },
      { row: 6, rule: "above" },
      { row: 7, rule: "number" },
    ]);
  });
  it("lists a count off the year's hours and a profile never above zero as the whole file's, first", () => {
    expect(problemsOf(lines(new Array(H - 1).fill(1)))).toEqual([{ row: null, rule: "count", count: H - 1 }]);
    expect(problemsOf(lines(new Array(H).fill(0)))).toEqual([{ row: null, rule: "zero" }]);
    expect(problemsOf("")).toEqual([{ row: null, rule: "count", count: 0 }]);
  });
  it("stops at 20 rows, as the API's ERRORS_MAX does, then one row with the rest", () => {
    const got = problemsOf(lines(new Array(H).fill("x")));
    expect(PROBLEMS_MAX).toBe(20);
    expect(got).toHaveLength(PROBLEMS_MAX + 1);
    expect(got.at(-1)).toEqual({ row: null, rule: "more", count: H - PROBLEMS_MAX });
  });
});

describe("the bounds and the hours", () => {
  it("come from scenarioBounds.json, the API's own bounds on shape_kw", () => {
    expect(SHAPE_BOUNDS).toEqual(BOUNDS.add_load.shape_kw);
    const spec = readFileSync(join(__dirname, "../../../../dt/api/openapi.yaml"), "utf8");
    expect(spec).toContain(`"maxItems": ${SHAPE_BOUNDS.maxItems}`);
    expect(fileBytesMax()).toBe(SHAPE_BOUNDS.maxItems * 32);
    expect(tooLarge(fileBytesMax())).toBeNull();
    expect(tooLarge(fileBytesMax() + 1)).toEqual([{ row: null, rule: "size" }]);
  });
  it("are 24 times the days from 1 April to the next, as the engine counts them: FY2024 8,760, FY2023 8,784", () => {
    expect(fiscalYearHours(2024)).toBe(8760);
    expect(fiscalYearHours(2023)).toBe(8784);
    expect(fiscalYearHours(2023)).toBe(SHAPE_BOUNDS.maxItems);
  });
});

describe("profileRefusal", () => {
  const custom = [null, { header: true }, { header: false }];
  const refused = (errors: { pointer: string }[]) => new ApiError(422, { code: "invalid", errors });
  it("maps an hour's pointer to its part and to the file's row, plus one for a header", () => {
    const got = profileRefusal(
      refused([{ pointer: "/modifications/1/shape_kw/17" }, { pointer: "/modifications/2/shape_kw/0" }]),
      custom,
    );
    expect(got?.rest).toBe(false);
    expect(got?.parts.get(1)).toEqual([{ row: 19, rule: "refused" }]);
    expect(got?.parts.get(2)).toEqual([{ row: 1, rule: "refused" }]);
  });
  it("gives the whole profile's row for its list's pointer and for the body's, and keeps any other error as the generic refusal", () => {
    const got = profileRefusal(
      refused([{ pointer: "/modifications/1/shape_kw" }, { pointer: "" }, { pointer: "/modifications/0/size_kw" }]),
      custom,
    );
    expect(got?.parts.get(1)).toEqual([
      { row: null, rule: "refused" },
      { row: null, rule: "refused" },
    ]);
    expect(got?.parts.get(2)).toEqual([{ row: null, rule: "refused" }]);
    expect(got?.rest).toBe(true);
  });
  it("is null for any other refusal", () => {
    expect(profileRefusal(refused([{ pointer: "/modifications/0/size_kw" }]), custom)).toBeNull();
    expect(profileRefusal(new ApiError(422, { code: "invalid" }), custom)).toBeNull();
    expect(profileRefusal(new ApiError(429, { errors: [{ pointer: "" }] }), custom)).toBeNull();
    expect(profileRefusal(refused([{ pointer: "/modifications/0/shape_kw/1" }]), custom)).toBeNull();
  });
  it("reads the fixture's refusal, which answers in the API's problem shape", async () => {
    const data = createFixtureData("member");
    const base = await data.getScenarioBaseCase();
    const hours = fiscalYearHours(base.weather_year);
    const part = (shape_kw: number[]): Part => ({
      ...NEW_PART,
      values: { ...NEW_PART.values, size_kw: "1000" },
      profile: "custom",
      shape_kw,
    });
    const bad = new Array<number>(hours).fill(1);
    bad[5] = -1;
    const e = await data.submitScenario(specOf(base, ["AREA_A/S01"], [part(bad)])).catch((x: unknown) => x);
    expect(profileRefusal(e, [{ header: true }])?.parts.get(0)).toEqual([{ row: 7, rule: "refused" }]);
    const short = await data.submitScenario(specOf(base, ["AREA_A/S01"], [part([1, 2])])).catch((x: unknown) => x);
    expect(profileRefusal(short, [{ header: false }])?.parts.get(0)).toEqual([{ row: null, rule: "refused" }]);
    const accepted = await data.submitScenario(specOf(base, ["AREA_A/S01"], [part(new Array<number>(hours).fill(1))]));
    expect(accepted.run_id).toBeTruthy();
  });
});

describe("a custom profile blocks Run", () => {
  const load: Part = { ...NEW_PART, values: { ...NEW_PART.values, size_kw: "1000" }, profile: "custom" };
  it("with no file and none carried, or with a file that has problems; a file read, or a re-opened run's shape, lets it run", () => {
    expect(blockers([load])).toEqual([{ position: 0, file: "shape_kw" }]);
    const upload = {
      name: "a.csv",
      header: false,
      rows: 0,
      problems: [{ row: null, rule: "count" as const }],
      peakHour: null,
    };
    expect(blockers([{ ...load, upload }])).toEqual([{ position: 0, file: "shape_kw" }]);
    expect(blockers([{ ...load, shape_kw: [1, 2] }])).toEqual([]);
    expect(blockers([{ ...load, kind: "add_pv" }])).toEqual([]);
  });
});
