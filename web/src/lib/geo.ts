import type { ServiceAreas, Unit } from "@/data/types";

/**
 * How the map holds a unit: as an area, as a position with no area (nothing is drawn for it; a ring marks the position only while it is selected, #305), or not at all (the
 * build had neither a polygon nor coordinates).
 */
export type Outline = "polygon" | "point" | "none";

export interface Placement {
  /** Polygon and MultiPolygon features, by unit index. */
  polygons: Map<number, GeoJSON.Feature>;
  /** Units with a position but no polygon, by unit index, at the coordinates the geometry resource gives (else the bundle's own centre). No standing mark is drawn for them. */
  points: Map<number, [number, number]>;
  /** Units with a feature whose geometry is null: nothing is drawn for them. They stay selectable by search. */
  undrawn: Set<number>;
}

/**
 * Reads the geometry resource by the unit index each feature carries in `properties.i`. A feature's position in the collection is never the unit
 * index. A unit with no feature at all is treated as a point at its centre, so the selection ring and the camera can still find it.
 */
export function placement(units: Unit[], areas: ServiceAreas): Placement {
  const polygons = new Map<number, GeoJSON.Feature>();
  const points = new Map<number, [number, number]>();
  const undrawn = new Set<number>();
  const seen = new Set<number>();
  for (const f of areas.features) {
    const i = (f.properties as { i?: number } | null)?.i;
    if (typeof i !== "number") continue;
    seen.add(i);
    const g = f.geometry;
    if (g === null) undrawn.add(i);
    else if (g.type === "Point") points.set(i, g.coordinates as [number, number]);
    else if (g.type === "Polygon" || g.type === "MultiPolygon") polygons.set(i, f as GeoJSON.Feature);
  }
  units.forEach((u, i) => {
    if (!seen.has(i) && u.centre) points.set(i, u.centre);
  });
  return { polygons, points, undrawn };
}

export function outlineOf(i: number, p: Placement): Outline {
  return p.polygons.has(i) ? "polygon" : p.points.has(i) ? "point" : "none";
}

/**
 * Where a unit's standing dot is drawn, or undefined where it has none. A substation with no estimated service area draws nothing on either map (#305): in dot mode only a unit
 * with a polygon is a dot, at its label point, and in area mode the polygons carry the units and no unit is a dot. Until the geometry arrives (`provisional`, with `p` read from
 * an empty geometry) every unit with a position is a dot, since which have an area is not known yet. A selection ring is not a standing mark and is placed from `p.points`.
 */
export function dotOf(
  i: number,
  units: Unit[],
  p: Placement,
  mode: { dots: boolean; provisional: boolean },
): [number, number] | undefined {
  if (mode.provisional) return p.points.get(i);
  return mode.dots && p.polygons.has(i) ? (units[i]?.centre ?? undefined) : undefined;
}

/** The unit index of whatever the map picked: a polygon's feature (`properties.i`) or a point (`i`). */
export function unitOfPick(object: unknown): number | undefined {
  const o = object as { properties?: { i?: number }; i?: number } | undefined;
  return o?.properties?.i ?? o?.i;
}

/**
 * The extent the map opens on: every outline it draws (polygon corners) and every dot, as [west, south, east, north]. A fit on the centres alone would leave the
 * outer half of the outermost areas under whatever lies over the map's edge.
 */
export function extentOf(
  units: Unit[],
  areas: ServiceAreas,
  /** Only the units this accepts count. The geometry is read by unit index, so `units` stays the whole list and the choice is made here, never by passing a shorter list. */
  keep?: (unit: Unit) => boolean,
): [number, number, number, number] | undefined {
  const p = placement(units, areas);
  const wanted = (i: number) => !keep || (units[i] !== undefined && keep(units[i]!));
  let w = Infinity;
  let s = Infinity;
  let e = -Infinity;
  let n = -Infinity;
  const take = (c: number[]) => {
    const [x, y] = c;
    if (x === undefined || y === undefined) return;
    w = Math.min(w, x);
    e = Math.max(e, x);
    s = Math.min(s, y);
    n = Math.max(n, y);
  };
  const walk = (c: unknown): void => {
    if (Array.isArray(c) && typeof c[0] === "number") take(c as number[]);
    else if (Array.isArray(c)) c.forEach(walk);
  };
  for (const [i, f] of p.polygons)
    if (wanted(i)) walk((f.geometry as GeoJSON.Polygon | GeoJSON.MultiPolygon).coordinates);
  for (const [i, c] of p.points) if (wanted(i)) take(c);
  return Number.isFinite(w) ? [w, s, e, n] : undefined;
}

/** How far a service area's outline counts from its label point (degrees): a unit's own body is in the fit, an outline that runs far past its station is not. */
export const BODY_REACH = 0.3;

/**
 * The extent of the units' label points, as [west, south, east, north], for the units `keep` accepts (all by default). The opening and the area fits use this and not the
 * whole outlines: a service area can reach far past its station (a Tokyo island unit's outline runs south to 24 N and east to 154 E), and the outline of one such unit would
 * stretch the whole fit. With `areas` given, each unit's own outline counts too up to `BODY_REACH` from its label point, so what lies over the map's edge never lies over a
 * unit's body.
 */
export function centreExtent(
  units: Unit[],
  keep?: (unit: Unit) => boolean,
  areas?: ServiceAreas,
): [number, number, number, number] | undefined {
  let w = Infinity;
  let s = Infinity;
  let e = -Infinity;
  let n = -Infinity;
  const polygons = areas ? placement(units, areas).polygons : undefined;
  units.forEach((u, i) => {
    if (!u.centre || (keep && !keep(u))) return;
    const [cx, cy] = u.centre;
    w = Math.min(w, cx);
    e = Math.max(e, cx);
    s = Math.min(s, cy);
    n = Math.max(n, cy);
    const f = polygons?.get(i);
    if (!f) return;
    const walk = (c: unknown): void => {
      if (Array.isArray(c) && typeof c[0] === "number") {
        const x = Math.min(cx + BODY_REACH, Math.max(cx - BODY_REACH, c[0] as number));
        const y = Math.min(cy + BODY_REACH, Math.max(cy - BODY_REACH, c[1] as number));
        w = Math.min(w, x);
        e = Math.max(e, x);
        s = Math.min(s, y);
        n = Math.max(n, y);
      } else if (Array.isArray(c)) c.forEach(walk);
    };
    walk((f.geometry as GeoJSON.Polygon | GeoJSON.MultiPolygon).coordinates);
  });
  return Number.isFinite(w) ? [w, s, e, n] : undefined;
}

/**
 * The national opening: the four main islands, by the stations' extent (30.9 to 45.6 N, 129 to 146 E) and 3% of it on each side (the Designer's ruling, 2026-11-18). Okinawa and the
 * remote islands are one pan away, or one `?area=` away; the fit is the same on every layer and every width.
 */
export const NATIONAL_BOX = { west: 129, south: 30.9, east: 146, north: 45.6 } as const;
export const NATIONAL_PAD = 0.03;
export const NATIONAL_EXTENT: [number, number, number, number] = (() => {
  const dx = (NATIONAL_BOX.east - NATIONAL_BOX.west) * NATIONAL_PAD;
  const dy = (NATIONAL_BOX.north - NATIONAL_BOX.south) * NATIONAL_PAD;
  return [NATIONAL_BOX.west - dx, NATIONAL_BOX.south - dy, NATIONAL_BOX.east + dx, NATIONAL_BOX.north + dy];
})();

/**
 * The one rule for showing a set of substations on the map (the grid's Show on map, a screening's): the box of their centres, or, for one station or several on one spot (no
 * extent to fit), that spot to fly to. Undefined when none of them has a centre.
 */
export function centresView(
  units: Unit[],
  keep: (u: Unit) => boolean,
): { kind: "fly"; to: [number, number] } | { kind: "fit"; box: [number, number, number, number] } | undefined {
  const at = units.flatMap((u) => (keep(u) && u.centre ? [u.centre] : []));
  if (at.length === 0) return undefined;
  const lon = at.map((c) => c[0]);
  const lat = at.map((c) => c[1]);
  const [w, e, s, n] = [Math.min(...lon), Math.max(...lon), Math.min(...lat), Math.max(...lat)];
  return w === e && s === n ? { kind: "fly", to: [w, s] } : { kind: "fit", box: [w, s, e, n] };
}

/** Whether a substation lies in the national opening's box: the points its fit is planned clear of the overlays for. */
export const inNationalBox = (u: Unit): boolean =>
  u.centre !== null &&
  u.centre[0] >= NATIONAL_BOX.west &&
  u.centre[0] <= NATIONAL_BOX.east &&
  u.centre[1] >= NATIONAL_BOX.south &&
  u.centre[1] <= NATIONAL_BOX.north;

/** The latitude south of which a substation is on an outlying island (Okinawa and the south-western chain), not one of the four main islands. */
export const MAIN_ISLANDS_SOUTH = 30;

/** Whether a substation is on one of the four main islands. */
export const isMainIsland = (u: Unit) => u.centre !== null && u.centre[1] >= MAIN_ISLANDS_SOUTH;

/**
 * The units a fit to the chosen areas is made to: the units of those areas, and of them the main body (north of the line) where there is one, so an area that owns outlying
 * islands (Kyushu's Amami islands) is fitted to its main body and the islands are one pan away. An area that has nothing north of the line (Okinawa) is fitted to its largest
 * cluster of units, so its far islands (Miyako, Yaeyama, 300 to 400 km from the main island) do not shrink the frame; they stay one pan or one search away.
 */
export const areaUnits = (units: Unit[], areas: string[]): ((u: Unit) => boolean) => {
  const inAreas = (u: Unit) => areas.includes(u.area);
  if (units.some((u) => inAreas(u) && isMainIsland(u))) return (u) => inAreas(u) && isMainIsland(u);
  const core = largestCluster(units.filter(inAreas));
  return core ? (u) => core.has(u) : inAreas;
};

/** Units this far apart (degrees, label point to label point) or less are one cluster: a main island's substations chain together, an island 1.5 degrees off does not join. */
export const CLUSTER_LINK = 0.5;

/** The largest group of units that chain together within `CLUSTER_LINK`; undefined for no units, and for a set too large to compare pairwise (a fit then takes them all). */
export function largestCluster(units: Unit[]): Set<Unit> | undefined {
  const pts = units.filter((u) => u.centre !== null);
  if (pts.length === 0 || pts.length > 2000) return undefined;
  const seen = new Set<Unit>();
  let best: Unit[] = [];
  for (const start of pts) {
    if (seen.has(start)) continue;
    const group: Unit[] = [];
    const stack = [start];
    seen.add(start);
    while (stack.length > 0) {
      const u = stack.pop()!;
      group.push(u);
      for (const v of pts) {
        if (seen.has(v)) continue;
        if (Math.hypot(u.centre![0] - v.centre![0], u.centre![1] - v.centre![1]) <= CLUSTER_LINK) {
          seen.add(v);
          stack.push(v);
        }
      }
    }
    if (group.length > best.length) best = group;
  }
  return new Set(best);
}

/** A position on the world map as MapLibre lays it out: x and y in 0..1 (Web Mercator, the map's own projection). */
export type WorldPoint = [number, number];

const toWorld = (lng: number, lat: number): WorldPoint => [
  (lng + 180) / 360,
  (1 - Math.log(Math.tan(Math.PI / 4 + (lat * Math.PI) / 360)) / Math.PI) / 2,
];
const fromWorld = (x: number, y: number): [number, number] => [
  x * 360 - 180,
  (Math.atan(Math.sinh(Math.PI * (1 - 2 * y))) * 180) / Math.PI,
];

/**
 * The points a fit must keep in view and clear of what lies over the map: every unit `keep` accepts at its label point, and the corners of its own outline up to `BODY_REACH`
 * from the label point (the same bodies `centreExtent` counts). Thinned to one point per 0.05 degree cell, so that planning a fit stays quick for six thousand units.
 */
export function fitPoints(units: Unit[], areas: ServiceAreas, keep?: (unit: Unit) => boolean): WorldPoint[] {
  const polygons = placement(units, areas).polygons;
  const cells = new Map<string, WorldPoint>();
  const take = (lng: number, lat: number) => {
    const k = `${Math.round(lng * 20)}:${Math.round(lat * 20)}`;
    if (!cells.has(k)) cells.set(k, toWorld(lng, lat));
  };
  units.forEach((u, i) => {
    if (!u.centre || (keep && !keep(u))) return;
    const [cx, cy] = u.centre;
    take(cx, cy);
    const f = polygons.get(i);
    if (!f) return;
    const walk = (c: unknown): void => {
      if (Array.isArray(c) && typeof c[0] === "number")
        take(
          Math.min(cx + BODY_REACH, Math.max(cx - BODY_REACH, c[0] as number)),
          Math.min(cy + BODY_REACH, Math.max(cy - BODY_REACH, c[1] as number)),
        );
      else if (Array.isArray(c)) c.forEach(walk);
    };
    walk((f.geometry as GeoJSON.Polygon | GeoJSON.MultiPolygon).coordinates);
  });
  return [...cells.values()];
}

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

/**
 * The camera that shows every point inside the margins and clear of the boxes laid over the map (pixels in the map's own pane), at the largest zoom that allows it.
 * `base` is the zoom the margins alone allow (what a fit without the boxes would give), so the cost of the boxes is `base - zoom`. A box takes room only where a point is
 * under it: the view slides inside its slack before the zoom gives anything up. The zoom is fractional (steps of 0.01), the centre as longitude and latitude.
 */
export function planFit(
  points: WorldPoint[],
  size: { w: number; h: number },
  margin: { top: number; right: number; bottom: number; left: number },
  boxes: Box[],
): { zoom: number; base: number; center: [number, number] } | undefined {
  if (points.length === 0 || size.w <= 0 || size.h <= 0) return undefined;
  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const [x, y] of points) {
    minX = Math.min(minX, x);
    maxX = Math.max(maxX, x);
    minY = Math.min(minY, y);
    maxY = Math.max(maxY, y);
  }
  const availW = size.w - margin.left - margin.right;
  const availH = size.h - margin.top - margin.bottom;
  if (availW <= 0 || availH <= 0) return undefined;
  const spanX = Math.max(maxX - minX, 1e-9);
  const spanY = Math.max(maxY - minY, 1e-9);
  const baseScale = Math.min(availW / spanX, availH / spanY);
  const zoomOf = (scale: number) => Math.log2(scale / 512);
  const base = zoomOf(baseScale);
  const STEPS = 8;
  for (let z = base; z > base - 3; z -= 0.01) {
    const scale = 512 * 2 ** z;
    // The centre may sit anywhere that keeps every point inside the margins.
    const loX = maxX - (size.w / 2 - margin.right) / scale;
    const hiX = minX + (size.w / 2 - margin.left) / scale;
    const loY = maxY - (size.h / 2 - margin.bottom) / scale;
    const hiY = minY + (size.h / 2 - margin.top) / scale;
    if (loX > hiX + 1e-12 || loY > hiY + 1e-12) continue;
    const mx = (loX + hiX) / 2;
    const my = (loY + hiY) / 2;
    // Candidates from the middle of the slack outwards.
    const cands: [number, number][] = [];
    for (let i = 0; i <= STEPS; i++)
      for (let j = 0; j <= STEPS; j++) cands.push([loX + ((hiX - loX) * i) / STEPS, loY + ((hiY - loY) * j) / STEPS]);
    cands.sort((a, b) => Math.hypot(a[0] - mx, a[1] - my) - Math.hypot(b[0] - mx, b[1] - my));
    for (const [cx, cy] of cands) {
      let clear = true;
      for (const [x, y] of points) {
        const px = size.w / 2 + (x - cx) * scale;
        const py = size.h / 2 + (y - cy) * scale;
        if (boxes.some((b) => px >= b.x && px <= b.x + b.w && py >= b.y && py <= b.y + b.h)) {
          clear = false;
          break;
        }
      }
      if (clear) return { zoom: z, base, center: fromWorld(cx, cy) };
    }
  }
  return undefined;
}
