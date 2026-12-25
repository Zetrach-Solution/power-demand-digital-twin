import { describe, expect, it } from "vitest";
import { createFixtureData } from "@/data/fixture";
import { NO_OUTLINE } from "@/data/fixture";
import { nextActive, searchMunicipalities, searchOptions, searchUnits } from "./search";

const bundle = await createFixtureData("member").getBundle();
const units = bundle.units;

describe("searching the units", () => {
  it("finds a unit by name, register key and municipality, ignoring case and width", () => {
    const u = units[3]!;
    for (const text of [u.name, u.name.toUpperCase(), u.key, u.key.toLowerCase()])
      expect(searchUnits(units, text)[0]?.unit.key).toBe(u.key);
    if (u.municipality) expect(searchUnits(units, u.municipality).map((h) => h.unit.key)).toContain(u.key);
  });
  it("finds the unit with no outline, and its index is its place in the bundle", () => {
    const hit = searchUnits(units, NO_OUTLINE)[0]!;
    expect(hit.unit.key).toBe(NO_OUTLINE);
    expect(units[hit.index]!.key).toBe(NO_OUTLINE);
  });
  it("orders by match quality, then by name, and never by a value", () => {
    const hits = searchUnits(units, "a", 100);
    const rank = (h: (typeof hits)[number]) => (h.unit.name.toLowerCase().startsWith("a") ? 1 : 3);
    for (let i = 1; i < hits.length; i++) {
      const [x, y] = [hits[i - 1]!, hits[i]!];
      expect(rank(x) <= rank(y) || x.unit.name.localeCompare(y.unit.name) <= 0).toBe(true);
    }
  });
  it("returns nothing for empty text or no match, and caps the list", () => {
    expect(searchUnits(units, "  ")).toEqual([]);
    expect(searchUnits(units, "zzzz-no-such")).toEqual([]);
    expect(searchUnits(units, "e", 5).length).toBeLessThanOrEqual(5);
  });
});

describe("searching the municipalities", () => {
  // A municipality is its code, never its name: Town A2 (area A) and Town C1 (area C) take the name Town A1 and keep their codes.
  const renamed = units.map((u) =>
    u.municipality === "Town A2" || u.municipality === "Town C1" ? { ...u, municipality: "Town A1" } : u,
  );
  const codeOf = (town: string) => units.find((u) => u.municipality === town)!.municipalityCode!;

  it("keeps two towns of one name apart, in two areas and in one, ordered by name, then area, then code", () => {
    const hits = searchMunicipalities(renamed, "Town A1");
    expect(hits.map((h) => [h.name, h.area, h.code])).toEqual([
      ["Town A1", "AREA_A", codeOf("Town A1")],
      ["Town A1", "AREA_A", codeOf("Town A2")],
      ["Town A1", "AREA_C", codeOf("Town C1")],
    ]);
    for (const h of hits) {
      expect(h.units.length).toBeGreaterThan(0);
      expect(h.units.every((u) => u.municipalityCode === h.code && u.area === h.area)).toBe(true);
    }
    expect(new Set(hits.map((h) => h.id)).size).toBe(3);
  });
  it("groups a unit served without a code on its area and name", () => {
    const uncoded = units.map((u) => (u.municipality === "Town B2" ? { ...u, municipalityCode: null } : u));
    const [hit, ...rest] = searchMunicipalities(uncoded, "Town B2");
    expect(rest).toEqual([]);
    expect(hit).toMatchObject({ name: "Town B2", area: "AREA_B", code: null });
    expect(hit!.units.map((u) => u.key)).toEqual(units.filter((u) => u.municipality === "Town B2").map((u) => u.key));
  });
});

describe("the one option list the keyboard moves over", () => {
  const town = units.find((u) => u.municipality)!.municipality!;
  const optionsFor = (text: string) => searchOptions(searchMunicipalities(units, text), searchUnits(units, text));

  it("lists the municipalities first, then the stations, each with its own id", () => {
    const options = optionsFor(town);
    const kinds = options.map((o) => o.kind);
    expect(kinds[0]).toBe("municipality");
    expect(kinds).toContain("station");
    expect(kinds.lastIndexOf("municipality")).toBeLessThan(kinds.indexOf("station"));
    expect(new Set(options.map((o) => o.id)).size).toBe(options.length);
    const first = options[0]!;
    expect(first.kind === "municipality" && first.municipality.name).toBe(town);
  });
  it("is empty for an empty query", () => {
    expect(optionsFor("  ")).toEqual([]);
  });
  it("starts on the first station where no municipality matches", () => {
    const options = optionsFor("AREA_B/S06");
    expect(options[0]).toMatchObject({ kind: "station", id: "s0" });
    expect(options[0]!.kind === "station" && options[0]!.hit.unit.key).toBe("AREA_B/S06");
  });
  it("moves the active index with the arrows, Home and End, clamped to the list", () => {
    expect(nextActive("ArrowDown", 0, 3)).toBe(1);
    expect(nextActive("ArrowDown", 2, 3)).toBe(2);
    expect(nextActive("ArrowUp", 0, 3)).toBe(0);
    expect(nextActive("ArrowUp", 2, 3)).toBe(1);
    expect(nextActive("Home", 2, 3)).toBe(0);
    expect(nextActive("End", 0, 3)).toBe(2);
    expect(nextActive("ArrowDown", 0, 0)).toBe(0);
    expect(nextActive("End", 0, 0)).toBe(0);
    expect(nextActive("Enter", 1, 3)).toBeNull();
  });
});
