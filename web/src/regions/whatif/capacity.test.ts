import { describe, expect, it } from "vitest";
import { SERVED_COPY } from "@/data/strings.served";
import { CAPACITY_ROW, NEW_PART, beyondCapacity, partOf, type Kind, type Modification, type Part } from "./whatIf";

// The capacity notice's rule (#1886): each side's summed size against the substation's operating capacity itself, a store on both sides, never a blocker.

const part = (kind: Kind, kw: string): Part => ({
  ...NEW_PART,
  kind,
  values: {
    ...NEW_PART.values,
    size_kw: kind === "add_storage" ? "" : kw,
    power_kw: kind === "add_storage" ? kw : "",
    duration_h: "2",
  },
});

describe("beyondCapacity", () => {
  it("names the load side for one load above the capacity, and the reverse side for one PV", () => {
    expect(beyondCapacity([part("add_load", "15001")], 15)).toEqual([{ side: "load", totalKw: 15001, capacityMw: 15 }]);
    expect(beyondCapacity([part("add_pv", "20000")], 15)).toEqual([
      { side: "reverse", totalKw: 20000, capacityMw: 15 },
    ]);
  });

  it("adds up the parts of a side, each only on the sides its kind bears on", () => {
    const parts = [part("add_load", "9000"), part("add_pv", "9000"), part("add_storage", "7000")];
    expect(beyondCapacity(parts, 15)).toEqual([
      { side: "load", totalKw: 16000, capacityMw: 15 },
      { side: "reverse", totalKw: 16000, capacityMw: 15 },
    ]);
    expect(beyondCapacity(parts.slice(0, 2), 15)).toEqual([]);
  });

  it("counts a store's power on both sides", () => {
    expect(beyondCapacity([part("add_storage", "300000")], 15).map((s) => s.side)).toEqual(["load", "reverse"]);
  });

  it("does not call a total exactly equal to the capacity above it", () => {
    expect(beyondCapacity([part("add_load", "15000")], 15)).toEqual([]);
    expect(beyondCapacity([part("add_storage", "8000")], 8)).toEqual([]);
  });

  it("gives no line for a null capacity, an empty size or an unreadable one", () => {
    expect(beyondCapacity([part("add_load", "300000")], null)).toEqual([]);
    expect(beyondCapacity([part("add_load", "300000"), part("add_pv", "")], 15)).toEqual([]);
    expect(beyondCapacity([{ ...part("add_load", ""), unreadable: { size_kw: true } }], 15)).toEqual([]);
  });

  it("reads a run's modifications as the form reads its parts", () => {
    const mods: Modification[] = [
      { type: "add_load", station_id: "S", size_kw: 20000, profile: "flat" } as Modification,
      {
        type: "add_storage",
        station_id: "S",
        power_kw: 1000,
        duration_h: 2,
        round_trip_efficiency: 0.9,
      } as Modification,
    ];
    expect(beyondCapacity(mods, 15)).toEqual([{ side: "load", totalKw: 21000, capacityMw: 15 }]);
    expect(beyondCapacity(mods.map(partOf), 15)).toEqual(beyondCapacity(mods, 15));
  });

  it("has a copy row for each side in both languages", () => {
    for (const row of Object.values(CAPACITY_ROW))
      for (const lang of ["en", "ja"] as const)
        expect(SERVED_COPY.headroom![lang][row]).toMatch(/\{total\}.*\{capacity\}/);
  });
});
