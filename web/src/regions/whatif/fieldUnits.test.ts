import { describe, expect, it } from "vitest";
import { SERVED_COPY } from "@/data/strings.served";
import type { ScenarioBaseCase } from "@/data/types";
import { type Modification, NEW_PART, type Part, boundOf, partOf, specOf } from "./whatIf";

// The efficiency field in percent (#1868): typed as every result reports it, sent as the fraction the spec carries, and given back as the same text.

const base = { kind: "served" } as unknown as ScenarioBaseCase;
const store = (efficiency: string): Part => ({
  ...NEW_PART,
  kind: "add_storage",
  values: { ...NEW_PART.values, power_kw: "2000", duration_h: "4", round_trip_efficiency: efficiency },
});
const sent = (p: Part) => {
  const m = specOf(base, ["A/1"], [p]).modifications![0]!;
  return m.type === "add_storage" ? m.round_trip_efficiency : undefined;
};

describe("the round-trip efficiency in percent (#1868)", () => {
  it("is bounded above 0 and up to 100, and a new store holds 100", () => {
    const b = boundOf("add_storage", "round_trip_efficiency");
    expect([b.exclusiveMinimum, b.maximum, b.default]).toEqual([0, 100, 100]);
    expect(NEW_PART.values.round_trip_efficiency).toBe("100");
  });
  it("sends 0.9 for a typed 90, and gives 90 back from the run", () => {
    expect(sent(store("90"))).toBe(0.9);
    const m = specOf(base, ["A/1"], [store("90")]).modifications![0]!;
    expect(partOf(m).values.round_trip_efficiency).toBe("90");
  });
  it("round-trips a stored fraction to the same JSON number, so a re-opened run keeps its spec hash", () => {
    for (const fraction of [0.07, 0.57, 0.875, 1]) {
      // A listed run, which carries no dispatch at its default.
      const m = {
        type: "add_storage",
        station_id: "A/1",
        power_kw: 2000,
        duration_h: 4,
        round_trip_efficiency: fraction,
      } as Modification;
      const back = sent(partOf(m));
      expect(JSON.stringify(back), String(fraction)).toBe(JSON.stringify(fraction));
    }
  });
  it("has its field label and the accepted-range rows in en and ja", () => {
    for (const lang of ["en", "ja"] as const)
      for (const row of ["What-if, efficiency, field", "What-if, accepts", "What-if, accepts, above"])
        expect(SERVED_COPY.headroom![lang]![row], `${lang}: ${row}`).toBeTruthy();
  });
});
