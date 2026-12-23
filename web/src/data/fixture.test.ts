import { describe, expect, it } from "vitest";
import { createFixtureData, FIXTURE_RUN_ID, FIXTURE_YEAR, headroomOf, yearStatisticOf } from "./fixture";
import { leakedIdentifier } from "./identifierGuard";
import type { Unit } from "./types";

const HOURS = FIXTURE_YEAR.hours;

const unit = (over: Partial<Unit>): Unit => ({
  key: "X/1",
  name: "X",
  area: "X",
  municipality: null,
  centre: [0, 0],
  hasSeries: true,
  rankingEligible: true,
  loadHeadroomEligible: true,
  reverseHeadroomEligible: true,
  operatingCapacityMw: 10,
  layer: "z1",
  ...over,
});
const flat = (v: number) => new Float32Array(HOURS).fill(v);

describe("headroom rules", () => {
  it("load headroom is C minus net and reverse headroom is C plus net, with no factor", () => {
    expect(headroomOf(unit({}), flat(3), "load")?.median).toBe(7);
    expect(headroomOf(unit({ layer: "z2" }), flat(-3), "reverse")?.median).toBe(7);
  });
  it("load headroom exists on z1 only; reverse-flow headroom on every layer", () => {
    expect(headroomOf(unit({ layer: "z1s" }), flat(1), "load")).toBeNull();
    expect(headroomOf(unit({ layer: "z2" }), flat(1), "load")).toBeNull();
    for (const layer of ["z1", "z1s", "z2"] as const)
      expect(headroomOf(unit({ layer }), flat(1), "reverse")).not.toBeNull();
  });
  it("a value below zero is shown as zero and flagged as exceeding capacity", () => {
    const h = headroomOf(unit({ operatingCapacityMw: 5 }), flat(9), "load")!;
    expect(h.reached90).toBe(0);
    expect(h.lowest.value).toBe(0);
    expect(h.exceedsCapacity).toBe(true);
    expect(h.hoursAbove).toBe(HOURS);
    expect(Math.min(...h.duration)).toBe(0);
  });
  it("the map value is the level reached in at least 90 percent of hours", () => {
    const net = Float32Array.from({ length: HOURS }, (_, h) => (h < HOURS * 0.05 ? 9 : 1)); // 5% of hours are tight
    const h = headroomOf(unit({ operatingCapacityMw: 10 }), net, "load")!;
    expect(h.reached90).toBe(9); // 90% of hours have at least 9 MW; the tight 5% do not lower it
    const tight = Float32Array.from({ length: HOURS }, (_, k) => (k < HOURS * 0.2 ? 9.5 : 1));
    expect(headroomOf(unit({ operatingCapacityMw: 10 }), tight, "load")!.reached90).toBe(0.5);
  });
  it("a unit without capacity has no headroom, and the card never carries a maximum", async () => {
    expect(headroomOf(unit({ operatingCapacityMw: null }), flat(1), "load")).toBeNull();
    const h = headroomOf(unit({}), flat(1), "load")!;
    expect(Object.keys(h)).not.toContain("max");
    expect(h.asOf && h.claimId).toBeTruthy();
  });
  it("the fixture serves headroom through the interface", async () => {
    const data = createFixtureData("internal");
    const b = await data.getBundle();
    const z1 = b.units.find((u) => u.layer === "z1" && u.operatingCapacityMw !== null)!;
    expect((await data.getHeadroom(z1.key, "load"))?.operatingCapacityMw).toBe(z1.operatingCapacityMw);
    const z1s = b.units.find((u) => u.layer === "z1s")!;
    expect(await data.getHeadroom(z1s.key, "load")).toBeNull();
  });
});

describe("above capacity", () => {
  it("is set when the level reached in 90 percent of hours is above the capacity", () => {
    const u = unit({ operatingCapacityMw: 5, layer: "z2" });
    expect(headroomOf(u, flat(3), "reverse")!.aboveCapacity).toBe(true); // C + net = 8 > 5
    expect(headroomOf(u, flat(-2), "reverse")!.aboveCapacity).toBe(false); // 3 <= 5
  });
});

// What a signed-in member is served (decision 0038): all of the product's content, so the same designation, reasons, tier and both headroom
// directions as an internal build. What stays out of every response, whoever asks: the measured values, the answer-key mapping, the NDA and Zenrin
// data. What stays out of a member's: the run id, the estimate version and the build id (the rulings of 2026-10-23).
const ANSWER_KEY = /truth|flow_lt|membership|answer.?key|zenrin|smart.?meter|\bnda\b/i;

describe("flag reasons", () => {
  it("a member build carries the designation and the reason on a unit, as an internal build does", async () => {
    const member = await createFixtureData("member").getBundle();
    const internal = await createFixtureData("internal").getBundle();
    expect(member.audience).toBe("member");
    expect(member.units.some((u) => u.flagReason !== undefined)).toBe(true);
    expect(member.units.map((u) => u.flagReason)).toEqual(internal.units.map((u) => u.flagReason));
    expect(member.units.map((u) => u.layer)).toEqual(internal.units.map((u) => u.layer)); // the tier, too
    expect(member.units.find((u) => u.key === "AREA_A/S08")?.flagReason).toBe("series-shared");
    // Only codes the data serves, and never one for a station compared with its own measurement.
    const codes = new Set(member.units.map((u) => u.flagReason).filter(Boolean));
    expect([...codes].sort()).toEqual(["negative-demand", "series-shared"]);
  });
  it("a station compared with its own measurement is counted and has headroom, like any other", async () => {
    const data = createFixtureData("internal");
    const b = await data.getBundle();
    const compared = b.units.find((u) => u.key === "AREA_A/S04")!;
    expect(compared.rankingEligible).toBe(true);
    expect(compared.flagReason).toBeUndefined();
    expect(compared.loadHeadroomEligible).toBe(true);
    expect(await data.getHeadroom(compared.key, "load")).not.toBeNull();
  });
});

describe("the answer key and the identifiers", () => {
  it("no response of either audience carries the answer key, the NDA data or Zenrin data", async () => {
    for (const audience of ["member", "internal"] as const) {
      const data = createFixtureData(audience);
      const b = await data.getBundle();
      const u = b.units.find((x) => x.area === "AREA_A" && x.operatingCapacityMw !== null)!;
      const text = JSON.stringify([
        b,
        await data.getHeadroom(u.key, "reverse"),
        await data.getHeadroomMap("reverse"),
        await data.getHeadroomMap("load"),
        await data.getAreaFrame(100, "net"),
        await data.getBuild(),
      ]);
      expect(text, audience).not.toMatch(ANSWER_KEY);
    }
  });
  it("a member response carries no run id, estimate version or build id; an internal one carries them", async () => {
    const member = createFixtureData("member");
    const internal = createFixtureData("internal");
    const u = (await member.getBundle()).units.find((x) => x.area === "AREA_A" && x.operatingCapacityMw !== null)!;
    const all = async (d: typeof member) =>
      JSON.stringify([
        await d.getBundle(),
        await d.getHeadroom(u.key, "reverse"),
        await d.getHeadroomMap("reverse"),
        await d.getAreaFrame(100, "net"),
        await d.getBuild(),
      ]);
    expect(leakedIdentifier(await all(member))).toBeNull();
    expect(await all(internal)).toMatch(/runId/);
    expect(await all(internal)).toMatch(/estimateVersion/);
  });
});

describe("the identifier guard", () => {
  it("bites on a build identifier under its own name, under a renamed key, and as a bare value", () => {
    expect(leakedIdentifier('{"mainSha":"abc"}')).toBe("mainSha");
    expect(leakedIdentifier('{"tierNotesSha256":"abc"}')).toBe("tierNotesSha256");
    expect(leakedIdentifier(`{"estimateBuilt":"${FIXTURE_RUN_ID}"}`)).toBe(FIXTURE_RUN_ID);
    expect(leakedIdentifier('{"asOf":"2024-04-01","builtAt":"2024-04-01T00:00:00Z"}')).toBeNull();
  });
});

describe("audiences", () => {
  it("a member build is served both headroom directions, the load side included", async () => {
    const data = createFixtureData("member");
    const b = await data.getBundle();
    expect(b.headroomKinds).toEqual(["reverse", "load"]);
    expect(await data.getHeadroomMap("load")).not.toBeNull();
    const u = b.units.find((x) => x.layer === "z1" && x.operatingCapacityMw !== null)!;
    expect(await data.getHeadroom(u.key, "load")).not.toBeNull();
    expect(await data.getHeadroomSeries(u.key, "load")).not.toBeNull();
    expect(await data.getHeadroomMap("reverse")).not.toBeNull();
    expect((await data.getHeadroomMap("load"))?.reasons).toBeDefined(); // and the reason a unit has no value
  });
  it("an internal build is served both directions", async () => {
    const data = createFixtureData("internal");
    expect((await data.getBundle()).headroomKinds).toEqual(["reverse", "load"]);
    expect(await data.getHeadroomMap("load")).not.toBeNull();
  });
});

describe("the flagged set is the data's", () => {
  const flagged = async (audience: "member" | "internal") =>
    (await createFixtureData(audience).getBundle()).units.filter((u) => !u.rankingEligible).map((u) => u.key);

  it("a member build flags the same units as an internal build, and not the ones compared with measurements", async () => {
    const member = await flagged("member");
    expect(member).toEqual(await flagged("internal"));
    expect(member).not.toContain("AREA_A/S04"); // compared with its own measurement, and counted
    expect(member).toEqual(expect.arrayContaining(["AREA_A/S08", "AREA_B/S06", "AREA_C/S16"])); // no own series (two units), negative total demand
  });
});

describe("the fixture's year statistics, taken as the route takes them", () => {
  it("reads the extremes, a percentile by linear interpolation and the hours strictly above a value", () => {
    const year = [4, 1, 3, 2];
    expect(yearStatisticOf(year, "max")).toBe(4);
    expect(yearStatisticOf(year, "min")).toBe(1);
    // numpy's default ("linear"): p/100 of the way along the sorted values 1, 2, 3, 4.
    expect(yearStatisticOf(year, "percentile", 50)).toBe(2.5);
    expect(yearStatisticOf(year, "percentile", 90)).toBe(3.7);
    expect(yearStatisticOf(year, "hours_above", 2)).toBe(2);
    expect(yearStatisticOf([1.234567], "max")).toBe(1.2346);
  });
  it("serves a value for a station with a stored series only, one per unit in unit order", async () => {
    const data = createFixtureData("member");
    const units = (await data.getBundle()).units;
    const max = await data.getStationStatistics("pv", "max");
    expect(max).toHaveLength(units.length);
    expect(Array.from(max, Number.isNaN)).toEqual(units.map((u) => !u.hasSeries));
  });
});
