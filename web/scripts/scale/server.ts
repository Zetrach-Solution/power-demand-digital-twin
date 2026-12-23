// A production-size stand-in for the publication API, for the scale rehearsal only. It speaks the contract's routes over synthetic data and binds the
// loopback address. Run: SCALE_POLYGONS=raw|snapped SCALE_AUDIENCE=member|internal node scripts/run-ts.mjs scripts/scale/server.ts   (port 18961)
import { createServer } from "node:http";
import { gzipSync } from "node:zlib";
import { createFixtureData } from "../../src/data/fixture";
import { AREAS, generate, HOURS, type PolygonMode } from "./gen";

const PORT = Number(process.env.SCALE_PORT ?? 18961);
const mode = (process.env.SCALE_POLYGONS ?? "raw") as PolygonMode;
const audience = (process.env.SCALE_AUDIENCE ?? "member") as "member" | "internal";
const N = Number(process.env.SCALE_UNITS ?? 5968);
// SCALE_BUNDLE_DELAY_MS: how long the stand-in holds /v1/bundle before answering (the real API's server wait), so what the page does with that wait can be measured.
const BUNDLE_DELAY_MS = Number(process.env.SCALE_BUNDLE_DELAY_MS ?? 0);
// SCALE_AREAS_DELAY_MS: the same for the service-area geometry (its server wait on the real API, cold).
const AREAS_DELAY_MS = Number(process.env.SCALE_AREAS_DELAY_MS ?? 0);

const t0 = Date.now();
const data = generate(N, mode);
const fixture = createFixtureData(audience);
const r3 = (v: number) => Math.round(v * 1e3) / 1e3;
const arr = (a: ArrayLike<number>) => Array.from(a, r3);

const cap95 = (a: number[]) => {
  const s = a.map(Math.abs).sort((x, y) => x - y);
  return s[Math.floor(0.95 * (s.length - 1))] ?? 1;
};

// Headroom per unit, from its own series: reverse = C + net, load = C - net, the level reached in at least 90 percent of hours is the 10th percentile.
const reverseLevel = new Float32Array(N).fill(Number.NaN);
data.units.forEach((u, i) => {
  if (u.capacity === null || !u.reverseHeadroomEligible) return;
  const s = data.series(i).net.map((v) => u.capacity! + v);
  s.sort();
  reverseLevel[i] = Math.max(0, s[Math.floor(0.1 * (HOURS - 1))]!);
});

const vertices = data.vertexCounts.slice().sort((x, y) => x - y);
const at = (p: number) => vertices[Math.min(vertices.length - 1, Math.floor(vertices.length * p))];
const serviceAreas = JSON.stringify({
  type: "FeatureCollection",
  simplification: {
    method: "topology-preserving (shared edges simplified once)",
    tolerance: 0,
    definition: `scale-rehearsal:${mode}`,
    verticesPerPolygon: { p50: at(0.5), p90: at(0.9), p99: at(0.99), max: vertices[vertices.length - 1] },
  },
  features: data.rings.map((coordinates, i) => ({
    type: "Feature",
    id: i,
    properties: { i },
    geometry: { type: "Polygon", coordinates },
  })),
});
const bundle = JSON.stringify({
  audience,
  headroomKinds: audience === "internal" ? ["reverse", "load"] : ["reverse"],
  units: data.units.map((x) => ({
    key: x.key,
    name: x.name,
    area: x.area,
    municipality: x.municipality,
    centre: x.centre,
    hasSeries: x.hasSeries,
    rankingEligible: x.rankingEligible,
    loadHeadroomEligible: x.loadHeadroomEligible,
    reverseHeadroomEligible: x.reverseHeadroomEligible,
    capacity: x.capacity,
    layer: x.layer,
  })),
  areas: [...AREAS],
  areaNames: Object.fromEntries(
    AREAS.map((a, k) => [
      a,
      { en: `Area ${String.fromCharCode(65 + k)}`, ja: `[ja] Area ${String.fromCharCode(65 + k)}` },
    ]),
  ),
  serviceAreasHref: "/v1/service-areas/scale",
  opening: {
    areas: [{ area: "AREA_A", shareBelowZero: 0.4 }],
    marginPp: 2,
    station: { unitKey: data.units.find((u) => u.rankingEligible)!.key, net: -1.2, hour: 4100 },
    hour: { hour: 4100, labelKey: "opening.hourLabel" },
    agreed: false,
    runId: "scale-run",
    asOf: "2024-04-01",
  },
  legendScale: 12,
  runId: "scale-run",
  asOf: "2024-04-01",
  // The synthetic series' year, as the API serves the build's.
  year: { fiscalYear: 2024, start: "2024-04-01", hours: HOURS },
});

const json = (
  res: import("node:http").ServerResponse,
  accept: string,
  body: unknown,
  status = 200,
  extra: Record<string, string> = {},
) => {
  const raw = Buffer.from(typeof body === "string" ? body : JSON.stringify(body));
  const gz = /gzip/.test(accept);
  const out = gz ? gzipSync(raw, { level: 6 }) : raw;
  res.writeHead(status, {
    "content-type": "application/json",
    ...(gz ? { "content-encoding": "gzip" } : {}),
    "content-length": out.length,
    "x-raw-bytes": raw.length,
    "access-control-allow-origin": "*",
    "access-control-expose-headers": "x-raw-bytes",
    "cache-control": "no-store",
    ...extra,
  });
  res.end(out);
};

const server = createServer((req, res) => {
  const accept = String(req.headers["accept-encoding"] ?? "");
  const u = new URL(req.url ?? "/", `http://127.0.0.1:${PORT}`);
  const p = u.pathname;
  const q = u.searchParams;
  const send = (b: unknown, s = 200) => json(res, accept, b, s);
  const station = /^\/v1\/stations\/([^/]+)\/(.+)$/.exec(p);
  const idx = station ? data.units.findIndex((x) => x.key === decodeURIComponent(station[1]!)) : -1;
  void (async () => {
    if (p === "/healthz") return send({ status: "ok" });
    if (p === "/v1/bundle") {
      if (BUNDLE_DELAY_MS > 0) await new Promise((done) => setTimeout(done, BUNDLE_DELAY_MS));
      return json(res, accept, bundle);
    }
    if (p === "/v1/service-areas/scale") {
      if (AREAS_DELAY_MS > 0) await new Promise((done) => setTimeout(done, AREAS_DELAY_MS));
      return json(res, accept, serviceAreas, 200, {
        "cache-control": "private, max-age=31536000, immutable",
        vary: "Authorization",
        etag: '"scale"',
      });
    }
    if (p === "/v1/areas/frame") {
      const h = Number(q.get("hour"));
      const rows = AREAS.map((area) => {
        let sum = 0;
        let n = 0;
        data.units.forEach((x, i) => {
          if (x.area !== area || !x.hasSeries || !x.rankingEligible) return;
          sum += data.net(i, h);
          n++;
        });
        return { area, value: n ? r3(sum) : null, stations: n };
      });
      return send({
        hour: h,
        variable: q.get("variable"),
        areas: rows,
        runId: "scale-run",
      });
    }
    if (p === "/v1/copy") return send(await fixture.getCopy());
    if (p === "/v1/key-numbers")
      return send({ values: await fixture.getKeyNumbers(), fileSha256: "0".repeat(64), runId: "scale-run" });
    if (p === "/v1/frames") {
      const a = q.has("hour") ? Number(q.get("hour")) : Number(q.get("from"));
      const b = q.has("hour") ? a : Number(q.get("to"));
      const values = data.units.map((x, i) => {
        if (!x.hasSeries) return null;
        let s = 0;
        for (let h = a; h <= b; h++) s += data.net(i, h);
        return r3(s / (b - a + 1));
      });
      return send({ values, cap: cap95(values.filter((v): v is number => v !== null)) });
    }
    if (p === "/v1/aggregate") {
      const v = q.get("variable") as "net" | "pv" | "demand";
      const areas = (q.get("areas") ?? "").split(",").filter(Boolean);
      const out = new Float64Array(HOURS);
      for (const a of areas.length ? areas : AREAS) for (let h = 0; h < HOURS; h++) out[h]! += data.areaSum[v][a]![h]!;
      if (q.has("from") && q.has("to")) {
        const a = Number(q.get("from"));
        return send({ values: arr(out.slice(a, Number(q.get("to")) + 1)), from: a, runId: "scale-run" });
      }
      return send({ values: arr(out), runId: "scale-run" });
    }
    if (p === "/v1/headroom/map") {
      if (q.get("kind") === "load" && audience !== "internal")
        return send({ code: "not_found", message: "Not found" }, 404);
      return send({
        kind: q.get("kind"),
        values: Array.from(reverseLevel, (v) => (Number.isNaN(v) ? null : r3(v))),
        memberReasons: Array.from(reverseLevel, (v) => (Number.isNaN(v) ? "noOwnSeries" : null)),
        scale: 40,
        runId: "scale-run",
        asOf: "2024-04-01",
      });
    }
    if (station && idx >= 0) {
      const rest = station[2]!;
      const s = data.series(idx);
      const c = data.units[idx]!.capacity;
      if (rest === "series") return send({ net: arr(s.net), gross: arr(s.gross), pv: arr(s.pv), runId: "scale-run" });
      if (rest === "typical") return send({ values: arr(new Float32Array(576).fill(1)), runId: "scale-run" });
      if (rest === "duration")
        return send({ values: arr(Float32Array.from(s.net).sort().reverse()), runId: "scale-run" });
      if (rest === "headroom/series" && c !== null)
        return send({ values: arr(s.net.map((v) => Math.max(0, c + v))), runId: "scale-run" });
      if (rest === "headroom" && c !== null) {
        const lvl = Float32Array.from(s.net, (v) => Math.max(0, c + v))
          .sort()
          .reverse();
        return send({
          unitKey: data.units[idx]!.key,
          kind: "reverse",
          layer: data.units[idx]!.layer,
          capacity: c,
          reached90: lvl[Math.floor(0.9 * (HOURS - 1))],
          aboveCapacity: false,
          exceedsCapacity: false,
          median: lvl[HOURS / 2],
          hoursAbove: 0,
          lowest: { hour: 100, value: lvl[HOURS - 1] },
          duration: arr(lvl),
          gridlines: [10, 20, 30, 40],
          runId: "scale-run",
          asOf: "2024-04-01",
          claimId: "scale-claim",
        });
      }
    }
    return send({ code: "not_found", message: "Not found" }, 404);
  })();
});
server.listen(PORT, "127.0.0.1", () =>
  console.log(
    `scale server ready on 127.0.0.1:${PORT} (${N} units, polygons ${mode}, ${audience}); built in ${Date.now() - t0} ms`,
  ),
);
