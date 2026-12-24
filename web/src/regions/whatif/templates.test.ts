import { describe, expect, it } from "vitest";
import { createFixtureData } from "@/data/fixture";
import { SERVED_COPY } from "@/data/strings.served";
import { NEW_PART, PARTS_MAX, blockers, partOf, sizeKw, type Modification } from "./whatIf";
import { TEMPLATES, kwOf, sizeMissing, templateParts } from "./templates";

// The What-if templates (#2005): six typical projects, each a list of the spec's own modifications made into parts by `partOf`, sized at the fixture's own
// headroom, never at a typed figure.

const data = createFixtureData("member");
async function kwAtBoth() {
  for (const u of (await data.getBundle()).units) {
    const load = await data.getHeadroom(u.key, "load");
    const reverse = await data.getHeadroom(u.key, "reverse");
    if (load && reverse)
      return {
        key: u.key,
        kw: { load: kwOf({ data: load, isError: false }), reverse: kwOf({ data: reverse, isError: false }) },
        max: Math.floor(Math.max(load.reached90, reverse.reached90) * 1000),
      };
  }
  throw new Error("the fixture has no unit with both headroom values");
}

describe("TEMPLATES", () => {
  it("are the issue's ids, each once: six projects, the grid battery at 2 h and at 4 h", () => {
    expect(TEMPLATES.map((t) => t.id)).toEqual([
      "data_centre_firm",
      "data_centre_flexible",
      "commercial",
      "battery_2h",
      "battery_4h",
      "pv",
      "pv_storage",
    ]);
  });

  it("give no more parts than the form takes, nothing that blocks Run, and no size above the headroom", async () => {
    const { key, kw, max } = await kwAtBoth();
    for (const t of TEMPLATES) {
      const parts = templateParts(t, key, kw);
      expect(parts.length, t.id).toBeLessThanOrEqual(PARTS_MAX);
      expect(blockers(parts), t.id).toEqual([]);
      for (const p of parts) expect(sizeKw(p.kind, p.values), t.id).toBeLessThanOrEqual(max);
      // A template carries no efficiency: a store keeps the new part's, the API default.
      for (const p of parts) expect(p.values.round_trip_efficiency).toBe(NEW_PART.values.round_trip_efficiency);
      expect(sizeMissing(t, kw)).toBe(false);
    }
  });

  it("size each part from the side it bears on, and PV plus storage's store at the PV's size", () => {
    const kw = { load: 1200, reverse: 3400 };
    const parts = (id: string) =>
      templateParts(
        TEMPLATES.find((t) => t.id === id)!,
        "S",
        kw,
      );
    expect(parts("battery_4h").map((p) => [p.kind, p.values.power_kw, p.values.duration_h, p.dispatch])).toEqual([
      ["add_storage", "1200", "4", "peak_shave"],
    ]);
    expect(parts("data_centre_flexible")[0]).toMatchObject({ connection: "flexible", profile: "flat" });
    expect(parts("commercial")[0]).toMatchObject({ connection: "firm", profile: "demand" });
    expect(parts("pv_storage").map((p) => [p.kind, sizeKw(p.kind, p.values), p.dispatch])).toEqual([
      ["add_pv", 3400, NEW_PART.dispatch],
      ["add_storage", 3400, "capture"],
    ]);
  });

  it("leave a size empty where its side has no value, and say so", () => {
    const t = TEMPLATES.find((x) => x.id === "data_centre_firm")!;
    expect(templateParts(t, "S", { reverse: 10 })[0]!.values.size_kw).toBe("");
    expect(sizeMissing(t, { reverse: 10 })).toBe(true);
    expect(kwOf({ data: null, isError: false })).toBeUndefined();
    expect(kwOf({ data: undefined, isError: true })).toBeUndefined();
  });

  it("leave partOf's output for a run's own modification as it was", () => {
    const m = {
      type: "add_storage",
      station_id: "S",
      power_kw: 500,
      duration_h: 2,
      round_trip_efficiency: 0.85,
    } as Modification;
    expect(partOf(m).values).toMatchObject({ power_kw: "500", duration_h: "2", round_trip_efficiency: "85" });
  });

  it("have every row served in both languages", () => {
    const rows = [
      "What-if, template",
      "What-if, template, none",
      "What-if, template, applied",
      "What-if, template, applied, type",
      ...TEMPLATES.map((t) => t.row),
    ];
    for (const lang of ["en", "ja"] as const)
      for (const row of rows) expect(SERVED_COPY.headroom![lang]![row], `${lang} ${row}`).toBeTruthy();
  });
});
