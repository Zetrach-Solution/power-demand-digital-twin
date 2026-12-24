import { describe, expect, it } from "vitest";
import { createFixtureData, NO_OUTLINE, NOT_DRAWN } from "@/data/fixture";
import type { ServiceAreas, Unit } from "@/data/types";
import {
  areaUnits,
  centreExtent,
  centresView,
  dotOf,
  extentOf,
  inNationalBox,
  isMainIsland,
  largestCluster,
  NATIONAL_EXTENT,
  outlineOf,
  placement,
  planFit,
  unitOfPick,
} from "./geo";

const sq: GeoJSON.Polygon = {
  type: "Polygon",
  coordinates: [
    [
      [0, 0],
      [1, 0],
      [1, 1],
      [0, 0],
    ],
  ],
};
const feature = (i: number, geometry: GeoJSON.Geometry | null = sq): GeoJSON.Feature<GeoJSON.Geometry | null> => ({
  type: "Feature",
  id: i,
  properties: { i },
  geometry,
});
const unit = (k: number): Unit => ({ key: `U${k}`, name: `U${k}`, centre: [135 + k, 35] }) as Unit;
const collection = (features: GeoJSON.Feature<GeoJSON.Geometry | null>[]): ServiceAreas => ({
  type: "FeatureCollection",
  features,
});

describe("placement", () => {
  it("finds a unit's feature by its index, not by its position in the collection", () => {
    const units = [0, 1, 2, 3, 4].map(unit);
    // Features are fewer than units here, so their positions are not the unit indices.
    const p = placement(units, collection([feature(0), feature(2), feature(4)]));
    expect([...p.polygons.keys()]).toEqual([0, 2, 4]);
    expect(p.polygons.get(2)?.id).toBe(2);
  });
  it("a Point feature is placed at its own coordinates; null geometry draws nothing; no feature falls back to the unit's centre", () => {
    const units = [0, 1, 2, 3].map(unit);
    const p = placement(
      units,
      collection([feature(0), feature(1, { type: "Point", coordinates: [139.7, 35.6] }), feature(2, null)]),
    );
    expect(outlineOf(0, p)).toBe("polygon");
    expect(outlineOf(1, p)).toBe("point");
    expect(p.points.get(1)).toEqual([139.7, 35.6]);
    expect(outlineOf(2, p)).toBe("none");
    expect(p.undrawn.has(2)).toBe(true);
    expect(outlineOf(3, p)).toBe("point");
    expect(p.points.get(3)).toEqual(units[3]!.centre);
  });
});

describe("dotOf", () => {
  // Unit 0 has a polygon, unit 1 a Point feature, unit 2 null geometry, unit 3 no feature (its centre).
  const units = [0, 1, 2, 3].map(unit);
  const p = placement(
    units,
    collection([feature(0), feature(1, { type: "Point", coordinates: [139.7, 35.6] }), feature(2, null)]),
  );
  const all = (mode: { dots: boolean; provisional: boolean }) => units.map((_, i) => dotOf(i, units, p, mode));
  it("in dot mode only a unit with a service area is a dot, at its label point: one with none draws nothing (#305)", () => {
    expect(all({ dots: true, provisional: false })).toEqual([units[0]!.centre, undefined, undefined, undefined]);
  });
  it("in area mode no unit is a dot, so a unit with no service area has no standing mark", () => {
    expect(all({ dots: false, provisional: false })).toEqual([undefined, undefined, undefined, undefined]);
  });
  it("until the geometry arrives every unit with a position is a dot", () => {
    const empty = placement(units, collection([]));
    for (const dots of [true, false])
      expect(units.map((_, i) => dotOf(i, units, empty, { dots, provisional: true }))).toEqual(
        units.map((u) => u.centre),
      );
  });
  it("the fixture's station with no outline is not a dot in dot mode once the geometry is in", async () => {
    const data = createFixtureData("member");
    const bundle = await data.getBundle();
    const q = placement(bundle.units, await data.getServiceAreas(bundle.serviceAreasHref));
    const drawn = bundle.units.filter((_, i) => dotOf(i, bundle.units, q, { dots: true, provisional: false }));
    expect(drawn.map((u) => u.key)).not.toContain(NO_OUTLINE);
    expect(drawn.map((u) => u.key)).not.toContain(NOT_DRAWN);
    expect(drawn).toHaveLength(bundle.units.length - 2);
  });
});

describe("every unit can be reached", () => {
  for (const audience of ["member", "internal"] as const)
    it(`${audience}: each unit is a polygon, a point the map can place, or (null geometry and no point) found by search`, async () => {
      const data = createFixtureData(audience);
      const bundle = await data.getBundle();
      const areas = await data.getServiceAreas(bundle.serviceAreasHref);
      expect(areas.features).toHaveLength(bundle.units.length); // one feature per unit, as the spec says
      const p = placement(bundle.units, areas);
      const by = (o: string) => bundle.units.flatMap((u, i) => (outlineOf(i, p) === o ? [u.key] : []));
      expect(by("point")).toEqual([NO_OUTLINE]);
      expect(by("none")).toEqual([NOT_DRAWN]);
      expect(by("polygon")).toHaveLength(bundle.units.length - 2);
      // A unit with no geometry has no label point either (dt/publish/service_areas.py), so nothing on the map stands for it; every other unit has one in Japan.
      expect(bundle.units.filter((u) => u.centre === null).map((u) => u.key)).toEqual([NOT_DRAWN]);
      bundle.units.forEach((u) => {
        if (u.centre === null) return;
        const [lon, lat] = u.centre;
        expect(lon).toBeGreaterThan(120);
        expect(lon).toBeLessThan(150);
        expect(lat).toBeGreaterThan(20);
        expect(lat).toBeLessThan(50);
      });
    });
  it("a unit with no centre and no feature is not placed, and the extent still computes", async () => {
    const data = createFixtureData("member");
    const bundle = await data.getBundle();
    const areas = await data.getServiceAreas(bundle.serviceAreasHref);
    const units = bundle.units.map((u, i) => (i === 0 ? { ...u, centre: null } : u));
    const none = { ...areas, features: areas.features.filter((f) => (f.properties as { i?: number }).i !== 0) };
    const p = placement(units, none);
    expect(outlineOf(0, p)).toBe("none");
    expect(extentOf(units, none)).toBeDefined();
  });
  it("reads the unit from a polygon pick and from a point pick", () => {
    expect(unitOfPick({ properties: { i: 7 } })).toBe(7);
    expect(unitOfPick({ i: 9 })).toBe(9);
    expect(unitOfPick(undefined)).toBeUndefined();
  });
});

describe("the opening fit", () => {
  const at = (key: string, centre: [number, number] | null) => ({ key, centre }) as Unit;
  it("is the extent of every unit's label point, Okinawa's among them: no area is left off the opening view", () => {
    const units = [at("H", [141.3, 43.1]), at("K", [130.6, 31.6]), at("O", [127.7, 26.2]), at("N", null)];
    expect(centreExtent(units)).toEqual([127.7, 26.2, 141.3, 43.1]);
    expect(centreExtent([units[2]!])).toEqual([127.7, 26.2, 127.7, 26.2]);
    expect(centreExtent([units[3]!])).toBeUndefined();
  });
  it("does not stretch to a service area that reaches far past its station", () => {
    // A Tokyo island unit: the label point is on the mainland, the outline runs to 24 N and 154 E. The outline-based extent is stretched, the label-point one is not.
    const units = [at("T", [140.86, 35.73]), at("K", [130.6, 31.6])];
    const areas = {
      type: "FeatureCollection",
      features: [
        {
          type: "Feature",
          properties: { i: 0 },
          geometry: {
            type: "Polygon",
            coordinates: [
              [
                [140.8, 35.7],
                [153.99, 24.28],
                [140.9, 35.8],
                [140.8, 35.7],
              ],
            ],
          },
        },
      ],
    } as ServiceAreas;
    expect(extentOf(units, areas)?.[3 - 2]).toBeLessThan(25);
    expect(centreExtent(units)).toEqual([130.6, 31.6, 140.86, 35.73]);
  });
  it("fits an area to its main body, leaving its outlying islands one pan away, and to all of an area that has only outlying units", () => {
    const k = (key: string, centre: [number, number], area: string) => ({ key, area, centre }) as Unit;
    // Kyushu with its Amami islands (about 28 N), and an Okinawa area with nothing north of 30 N.
    const units = [
      k("K1", [130.4, 33.6], "KYUSHU"),
      k("K2", [131.6, 31.9], "KYUSHU"),
      k("K3", [129.5, 28.4], "KYUSHU"),
      k("O1", [127.7, 26.2], "OKINAWA"),
      k("O2", [127.9, 26.4], "OKINAWA"),
    ];
    expect(centreExtent(units, areaUnits(units, ["KYUSHU"]))).toEqual([130.4, 31.9, 131.6, 33.6]);
    expect(centreExtent(units, areaUnits(units, ["OKINAWA"]))).toEqual([127.7, 26.2, 127.9, 26.4]);
    // Two areas: the main body of the pair.
    expect(centreExtent(units, areaUnits(units, ["KYUSHU", "OKINAWA"]))).toEqual([130.4, 31.9, 131.6, 33.6]);
  });
  it("frames Okinawa on its main-island cluster, and leaves the far islands one pan away", () => {
    const k = (key: string, centre: [number, number]) => ({ key, area: "OKINAWA", centre }) as Unit;
    const units = [
      // The main island and its near neighbours chain together (127.65 to 128.0 E, 26.1 to 26.8 N).
      k("N1", [127.65, 26.2]),
      k("N2", [127.75, 26.35]),
      k("N3", [127.95, 26.6]),
      k("N4", [128.0, 26.8]),
      k("N5", [127.7, 26.1]),
      // Miyako (125.3 E, 24.8 N) and Yaeyama (124.2 E, 24.4 N): 2 to 3.5 degrees away, in clusters of their own.
      k("M1", [125.3, 24.8]),
      k("Y1", [124.2, 24.4]),
      k("Y2", [124.15, 24.35]),
    ];
    const box = centreExtent(units, areaUnits(units, ["OKINAWA"]))!;
    expect(box).toEqual([127.65, 26.1, 128, 26.8]);
    // With the far islands the frame would run 124.15 to 128 E.
    expect(centreExtent(units)![0]).toBeCloseTo(124.15);
    // The cluster is the five chained units.
    expect(largestCluster(units)!.size).toBe(5);
  });
  it("counts a unit's own outline in the fit, up to a limit from its label point, and not an outline that runs far past it", () => {
    const k = (key: string, centre: [number, number]) => ({ key, area: "A", centre }) as Unit;
    const units = [k("U1", [135, 35]), k("U2", [136, 36])];
    const box = (i: number, w: number, s: number, e: number, n: number) => ({
      type: "Feature" as const,
      properties: { i },
      geometry: {
        type: "Polygon" as const,
        coordinates: [
          [
            [w, s],
            [e, s],
            [e, n],
            [w, n],
            [w, s],
          ],
        ],
      },
    });
    const areas = {
      type: "FeatureCollection",
      // U1's body reaches 0.1 degree past its station; U2's outline runs a long way south and east.
      features: [box(0, 134.9, 34.9, 135.1, 35.1), box(1, 135.9, 24, 154, 36.1)],
    } as ServiceAreas;
    const [w, s, e, n] = centreExtent(units, undefined, areas)!;
    expect(w).toBeCloseTo(134.9);
    expect(n).toBeCloseTo(36.1);
    expect(s).toBeCloseTo(34.9);
    expect(e).toBeCloseTo(136.3);
  });
  it("does not count a unit with no position", () => {
    expect(isMainIsland(at("N", null))).toBe(false);
  });
});

describe("planning a fit", () => {
  const size = { w: 580, h: 645 };
  const margin = { top: 64, right: 40, bottom: 40, left: 40 };
  // A diagonal chain of points from the lower left to the upper right, as an archipelago lies on a tall map.
  const chain: [number, number][] = Array.from({ length: 60 }, (_, i) => [0.5 + i * 0.0004, 0.5 - i * 0.0006]);
  const flip = chain.map(([x, y]) => [x, 1 - y] as [number, number]);
  it("costs nothing in zoom where the box lies on empty ground in a corner the points do not reach", () => {
    // The chain climbs to the upper right: the lower right is empty, and the box lies there.
    const plan = planFit(chain, size, margin, [{ x: 320, y: 470, w: 260, h: 175 }])!;
    const none = planFit(chain, size, margin, [])!;
    expect(plan.base).toBeCloseTo(none.base);
    expect(none.base - plan.zoom).toBeLessThan(0.1);
  });
  it("gives up zoom, in fractions of a level, where a point would lie under the box, and then clears it", () => {
    const box = { x: 320, y: 470, w: 260, h: 175 };
    const plan = planFit(flip, size, margin, [box])!;
    expect(plan.zoom).toBeLessThan(plan.base);
    expect(plan.base - plan.zoom).toBeLessThan(1);
    const scale = 512 * 2 ** plan.zoom;
    // Every point sits outside the box at the planned camera.
    const [clng, clat] = plan.center;
    const cx = (clng + 180) / 360;
    const cy = (1 - Math.log(Math.tan(Math.PI / 4 + (clat * Math.PI) / 360)) / Math.PI) / 2;
    for (const [x, y] of flip) {
      const px = size.w / 2 + (x - cx) * scale;
      const py = size.h / 2 + (y - cy) * scale;
      expect(px >= box.x && px <= box.x + box.w && py >= box.y && py <= box.y + box.h).toBe(false);
    }
  });
  it("plans nothing for no points", () => {
    expect(planFit([], size, margin, [])).toBeUndefined();
  });
});

describe("the national opening (the Designer's ruling, 2026-11-18)", () => {
  const at = (x: number, y: number) => ({ centre: [x, y] }) as unknown as Unit;
  it("is the four main islands, stations 30.9 to 45.6 N and 129 to 146 E, with 3% on each side", () => {
    const [w, s, e, n] = NATIONAL_EXTENT;
    expect(w).toBeCloseTo(129 - 0.03 * 17, 6);
    expect(e).toBeCloseTo(146 + 0.03 * 17, 6);
    expect(s).toBeCloseTo(30.9 - 0.03 * 14.7, 6);
    expect(n).toBeCloseTo(45.6 + 0.03 * 14.7, 6);
  });
  it("leaves Okinawa and the remote islands out of the points the fit is planned for, and keeps the main islands in", () => {
    expect(inNationalBox(at(139.7, 35.7))).toBe(true); // Tokyo
    expect(inNationalBox(at(141.3, 43.1))).toBe(true); // Sapporo
    expect(inNationalBox(at(127.7, 26.2))).toBe(false); // Naha
    expect(inNationalBox(at(139.8, 27.1))).toBe(false); // Ogasawara
  });
});

describe("showing a set of substations (the grid's Show on map and a screening's, #1989)", () => {
  const at = (key: string, centre: [number, number] | null) => ({ key, centre }) as Unit;
  const units = [at("A", [135, 35]), at("B", [137, 36.5]), at("C", [136, 34]), at("D", null), at("E", [135, 35])];
  const of =
    (...keys: string[]) =>
    (u: Unit) =>
      keys.includes(u.key);
  it("fits the box of the chosen stations' centres, west, south, east, north, leaving the rest and any without a centre out", () => {
    expect(centresView(units, of("A", "B", "D"))).toEqual({ kind: "fit", box: [135, 35, 137, 36.5] });
    expect(centresView(units, of("A", "B", "C"))).toEqual({ kind: "fit", box: [135, 34, 137, 36.5] });
  });
  it("flies to one station, or to several on one spot: there is no extent to fit", () => {
    expect(centresView(units, of("C"))).toEqual({ kind: "fly", to: [136, 34] });
    expect(centresView(units, of("A", "E", "D"))).toEqual({ kind: "fly", to: [135, 35] });
  });
  it("gives nothing where no chosen station has a centre", () => {
    expect(centresView(units, of("D"))).toBeUndefined();
    expect(centresView(units, of())).toBeUndefined();
  });
});
