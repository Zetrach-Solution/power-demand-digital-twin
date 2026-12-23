import { http, HttpResponse } from "msw";
import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it } from "vitest";
import { ApiError, createApiData, nameOf } from "./api";
import { createFixtureData } from "./fixture";
import { resolveYear, servesDefaultYear, setRequestedYear, withFiscalYear } from "./fiscalYear";
import { leakedIdentifier } from "./identifierGuard";
import { mockHandlers } from "./mockApi";
import type { Audience, GridData } from "./types";

// The API client, run against a mock of the contract, must return what the fixture returns: that is what makes the swap a change of URL.
const BASE = "http://127.0.0.1:18960";
const rounded = (a: Float32Array) => Array.from(a, (v) => (Number.isNaN(v) ? null : Math.round(v * 1e4) / 1e4));

describe("the download name", () => {
  const named = (value: string) =>
    nameOf(new Response("", { headers: { "content-disposition": value } }), "fallback.csv");
  it("keeps a name that passes the API's rule", () => {
    expect(named('attachment; filename="pddt_whatif_A_1_2026-10-22_h3.csv"')).toBe("pddt_whatif_A_1_2026-10-22_h3.csv");
  });
  it("takes the fallback for a path, an encoded slash, a malformed escape or no header", () => {
    expect(named('attachment; filename="../x.csv"')).toBe("fallback.csv");
    expect(named('attachment; filename="a%2Fb.csv"')).toBe("fallback.csv");
    expect(named('attachment; filename="%E0%A4%A.csv"')).toBe("fallback.csv");
    expect(named("attachment; filename*=UTF-8''x.html")).toBe("fallback.csv");
    expect(nameOf(new Response(""), "fallback.csv")).toBe("fallback.csv");
  });
});

describe("the pinned fiscal year on the wire", () => {
  // A fake fetch that records every address asked; the bodies are empty, so a call that maps one may reject, and only the address is read.
  const asked: URL[] = [];
  const fake = (async (input: RequestInfo | URL) => {
    asked.push(new URL(input instanceof Request ? input.url : String(input)));
    return new Response("{}", { status: 200, headers: { "content-type": "application/json" } });
  }) as typeof fetch;
  const api = createApiData(BASE, fake);
  const fyOf = async (call: () => Promise<unknown>) => {
    asked.length = 0;
    await call().catch(() => undefined);
    return asked.map((u) => u.searchParams.getAll("fy"));
  };
  const run = "00000000-0000-4000-8000-000000000000";
  afterEach(() => setRequestedYear(null));

  it("goes once on every run-scoped route, the station's own included", async () => {
    setRequestedYear(2022);
    for (const call of [
      () => api.getBundle(),
      () => api.getFrame(5, "pv"),
      () => api.getFrameRange(0, 23),
      () => api.getYear("AREA_A/S01"),
      () => api.getAggregate({ areas: ["AREA_A"] }, "net"),
      () => api.getAreaFrame(5, "net"),
      () => api.getHeadroomMap("reverse"),
      () => api.getHeadroom("AREA_A/S01", "reverse"),
      () => api.getHeadroomSeries("AREA_A/S01", "reverse"),
      () => api.getHeadroomExport("reverse", "en"),
      () => api.getServiceAreas("/v1/service-areas/abc"),
      () => api.getCopy(),
    ])
      expect(await fyOf(call), String(call)).toEqual([["2022"]]);
  });
  it("never goes on a scenario route, /v1/version, /v1/fiscal-years, /v1/key-numbers or a route that takes none", async () => {
    setRequestedYear(2022);
    for (const call of [
      () => api.getScenarioBaseCase(),
      () => api.getScenarioRun(run),
      () => api.listScenarioRuns(),
      () => api.getScenarioKpis(run),
      () => api.getScenarioExport(run, "csv", "en"),
      () => api.getScenarioRunHourlyExport(run, "en"),
      () => api.getBuild(),
      () => api.getFiscalYears(),
      // The key numbers are the published year's whatever year is selected (CLAUDE.md discipline 2), and `useKeyNumbers`'s key carries no year.
      () => api.getKeyNumbers(),
      () => api.getStationStatistics("net", "max"),
      () => api.getStationExportCount({ scope: "area", area: "AREA_A" }),
      // Their query keys (`useDatasets`, `useRegisterSources`) carry no year: these pins keep that right.
      () => api.getDatasets(),
      () => api.getRegisterSources(),
    ])
      expect(await fyOf(call), String(call)).toEqual([[]]);
  });
  it("is never doubled on an address that already carries one, and an omitted year sends none", async () => {
    const href = new URL(`${BASE}/v1/files?fy=2023`);
    expect(withFiscalYear(href, "/v1/files", 2022).searchParams.getAll("fy")).toEqual(["2023"]);
    expect(withFiscalYear(new URL(`${BASE}/v1/bundle`), "/v1/bundle", 2022).searchParams.getAll("fy")).toEqual([
      "2022",
    ]);
    expect(await fyOf(() => api.getBundle())).toEqual([[]]);
    expect(await fyOf(() => api.getYear("AREA_A/S01"))).toEqual([[]]);
  });
  it("a route without fy serves only the default year: a reader of one is on only while that year, or no list, is served", () => {
    const rows = [
      { fiscalYear: 2024, builtAt: "2026-12-01T00:00:00Z", default: true },
      { fiscalYear: 2022, builtAt: "2026-06-01T00:00:00Z", default: false },
    ];
    expect(servesDefaultYear(resolveYear(rows, null))).toBe(true);
    expect(servesDefaultYear(resolveYear(rows, 2024))).toBe(true);
    expect(servesDefaultYear(resolveYear(rows, 2031))).toBe(true);
    expect(servesDefaultYear(resolveYear(rows, 2022))).toBe(false);
    expect(servesDefaultYear(resolveYear([], 2022))).toBe(true);
  });
  it("lists one row per year, newest first, the default marked, with no build id or estimate version", async () => {
    const rows = [
      { fiscalYear: 2024, buildId: "b3", builtAt: "2026-12-01T00:00:00Z", estimateVersion: "v3", default: true },
      { fiscalYear: 2024, buildId: "b2", builtAt: "2026-11-01T00:00:00Z", estimateVersion: "v2", default: false },
      { fiscalYear: 2022, buildId: "b1", builtAt: "2026-06-01T00:00:00Z", estimateVersion: "v1", default: false },
    ];
    const listing = createApiData(BASE, (async () => Response.json({ fiscalYears: rows })) as typeof fetch);
    expect(await listing.getFiscalYears()).toEqual([
      { fiscalYear: 2024, builtAt: "2026-12-01T00:00:00Z", default: true },
      { fiscalYear: 2022, builtAt: "2026-06-01T00:00:00Z", default: false },
    ]);
  });
});

for (const audience of ["member", "internal"] as Audience[]) {
  describe(`the API client over the contract mock, ${audience} audience`, () => {
    const server = setupServer(...mockHandlers(audience, BASE));
    let api: GridData;
    beforeAll(() => {
      server.listen({ onUnhandledFrame: "error" });
      // The client takes fetch when it is made, so it is made after the mock is listening.
      api = createApiData(BASE);
    });
    afterAll(() => server.close());
    const fix = createFixtureData(audience);
    const key = "AREA_A/S01";

    it("serves the bundle, the copy and the key numbers as the fixture does", async () => {
      const [a, f] = [await api.getBundle(), await fix.getBundle()];
      expect(a.units).toEqual(f.units);
      expect({ ...a.opening }).toEqual({ ...f.opening });
      expect([a.audience, a.headroomKinds, a.areas, a.legendScale]).toEqual([
        f.audience,
        f.headroomKinds,
        f.areas,
        f.legendScale,
      ]);
      expect(await api.getCopy()).toEqual(await fix.getCopy());
      expect(await api.getKeyNumbers()).toEqual(await fix.getKeyNumbers());
      expect(await api.getRegisterSources()).toEqual(await fix.getRegisterSources());
    });
    it("lists the fiscal years as the fixture does, and a member's raw list carries no identifier", async () => {
      expect(await api.getFiscalYears()).toEqual(await fix.getFiscalYears());
      const raw = await (await fetch(`${BASE}/v1/fiscal-years`)).text();
      if (audience === "member") expect(leakedIdentifier(raw)).toBeNull();
      else expect(raw).toMatch(/buildId/);
    });
    it("serves the flag designation, the reason and the tier to a member as to an internal caller, and nothing from the answer key", async () => {
      const h = await api.getHeadroom("AREA_A/S01", "reverse");
      const text = JSON.stringify([await api.getBundle(), h]);
      expect(text).toMatch(/flagReason/);
      expect(text).toMatch(/"layer"/);
      expect(text).not.toMatch(/truth|flow_lt|membership|answer.?key|zenrin|smart.?meter|\bnda\b/i);
    });
    it("serves a member no run id, estimate version or build id, and an internal caller the run id", async () => {
      const h = await api.getHeadroom("AREA_A/S01", "reverse");
      const build = await api.getBuild();
      const text = JSON.stringify([await api.getBundle(), h, await api.getHeadroomMap("reverse"), build]);
      if (audience === "member") expect(leakedIdentifier(text)).toBeNull();
      else expect(text).toMatch(/runId/);
    });
    it("a member's raw /v1/version and /v1/headroom bodies carry no identifier either, whatever the client maps", async () => {
      // The client maps the build to the fields a page reads; the guard also reads the wire, so a field the client drops (mainSha) still fails.
      const raw = await Promise.all(
        [
          "/v1/version",
          `/v1/stations/${encodeURIComponent("AREA_A/S01")}/headroom?kind=reverse`,
          "/v1/headroom/map?kind=reverse",
          "/v1/areas/frame?hour=500&variable=net",
        ].map(async (path) => (await fetch(`${BASE}${path}`)).text()),
      );
      if (audience === "member") expect(leakedIdentifier(raw.join(" "))).toBeNull();
      else expect(raw[0]).toMatch(/mainSha/);
    });
    it("serves frames and a station's year", async () => {
      expect(rounded((await api.getFrame(500)).values)).toEqual(rounded((await fix.getFrame(500)).values));
      // PV and total demand at the hour are the route's other two frames, the same units in the same order.
      for (const variable of ["pv", "demand"] as const) {
        const served = rounded((await api.getFrame(500, variable)).values);
        expect(served, variable).toEqual(rounded((await fix.getFrame(500, variable)).values));
        expect(served, variable).not.toEqual(rounded((await fix.getFrame(500)).values));
      }
      // The year statistics: one value per unit in unit order, null (NaN) where the unit has no stored series, as the fixture holds them; a percentile and the hours above carry their number.
      const units = (await fix.getBundle()).units;
      for (const [stat, arg] of [["max"], ["min"], ["percentile", 90], ["hours_above", 2.5]] as const) {
        const served = Array.from(await api.getStationStatistics("net", stat, arg));
        expect(served, stat).toEqual(Array.from(await fix.getStationStatistics("net", stat, arg)));
        expect(served.length, stat).toBe(units.length);
        expect(
          served.map((v) => Number.isNaN(v)),
          stat,
        ).toEqual(units.map((u) => !u.hasSeries));
      }
      expect(rounded((await api.getFrameRange(10, 400)).values)).toEqual(
        rounded((await fix.getFrameRange(10, 400)).values),
      );
      expect(rounded((await api.getYear(key)).net)).toEqual(rounded((await fix.getYear(key)).net));
    });
    it("an empty scope (404 no-data) gives null, not an error and not zeros", async () => {
      server.use(
        http.get(`${BASE}/v1/aggregate`, () =>
          HttpResponse.json({ code: "no-data", message: "No data" }, { status: 404 }),
        ),
      );
      expect(await api.getAggregate({ areas: ["AREA_A"], eligibleOnly: true }, "net")).toBeNull();
      server.resetHandlers();
    });
    it("sends the area list and eligibility, and the sum matches", async () => {
      const scope = { areas: ["AREA_A", "AREA_B"], eligibleOnly: true };
      expect(rounded((await api.getAggregate(scope, "net"))!)).toEqual(
        rounded((await fix.getAggregate(scope, "net"))!),
      );
      const all = { areas: [], eligibleOnly: false };
      expect(rounded((await api.getAggregate(all, "demand"))!)).toEqual(
        rounded((await fix.getAggregate(all, "demand"))!),
      );
    });
    it("serves headroom maps, records and series, and answers null where a kind does not exist for the audience", async () => {
      for (const kind of ["reverse", "load"] as const) {
        const [a, f] = [await api.getHeadroomMap(kind), await fix.getHeadroomMap(kind)];
        expect(a === null).toBe(f === null);
        if (a && f) {
          expect(rounded(a.values)).toEqual(rounded(f.values));
          expect(a.reasons).toEqual(f.reasons);
          expect(a.memberReasons).toEqual(f.memberReasons);
          expect(a.scale).toBe(f.scale);
        }
        for (const k of ["AREA_A/S01", "AREA_B/S02", "AREA_C/S03"]) {
          const [ah, fh] = [await api.getHeadroom(k, kind), await fix.getHeadroom(k, kind)];
          expect(ah === null).toBe(fh === null);
          if (ah && fh) {
            expect(ah.reached90).toBe(fh.reached90);
            expect(rounded(ah.duration)).toEqual(rounded(fh.duration));
            expect(ah.claimId).toBe(fh.claimId);
          }
          const [as, fs] = [await api.getHeadroomSeries(k, kind), await fix.getHeadroomSeries(k, kind)];
          expect(as === null).toBe(fs === null);
        }
      }
    });
    it("serves a member the reasons and the load kind, as an internal caller", async () => {
      const reverse = await api.getHeadroomMap("reverse");
      expect(reverse?.reasons).toBeDefined();
      expect(await api.getHeadroomMap("load")).not.toBeNull();
      expect((await api.getBundle()).headroomKinds).toEqual(["reverse", "load"]);
      const res = await fetch(`${BASE}/v1/stations/${encodeURIComponent("AREA_A/S01")}/headroom?kind=load`);
      expect(res.status).toBe(200);
    });
    it("says why a reverse record is missing, as far as the audience may be told", async () => {
      const bundle = await api.getBundle();
      let told = 0;
      for (const u of bundle.units) {
        const res = await fetch(`${BASE}/v1/stations/${encodeURIComponent(u.key)}/headroom?kind=reverse`);
        if (res.status !== 404) continue;
        const body = (await res.json()) as { memberReason?: string; reason?: string };
        if (body.memberReason || body.reason) told++;
      }
      expect(told).toBeGreaterThan(0);
    });
    it("serves the service areas as their own resource, and the area frame and a windowed aggregate", async () => {
      const bundle = await api.getBundle();
      expect(bundle.serviceAreasHref).toMatch(/^\/v1\/service-areas\/[0-9a-z]+$/);
      expect(JSON.stringify(bundle)).not.toContain("coordinates");
      const [a, f] = [
        await api.getServiceAreas(bundle.serviceAreasHref),
        await fix.getServiceAreas(bundle.serviceAreasHref),
      ];
      expect(a.features.map((x) => [x.id, x.geometry])).toEqual(f.features.map((x) => [x.id, x.geometry]));
      // The unversioned address is never cached and redirects to the hashed one; an old hash is a 404, never the new body under an old address.
      const redirect = await fetch(`${BASE}/v1/service-areas`, { redirect: "manual" });
      expect([redirect.status, redirect.headers.get("Location"), redirect.headers.get("Cache-Control")]).toEqual([
        307,
        bundle.serviceAreasHref,
        "no-store",
      ]);
      expect((await fetch(`${BASE}/v1/service-areas/stale`)).status).toBe(404);
      const frame = await api.getAreaFrame(500, "net");
      expect(frame.areas.find((r) => r.area === "AREA_C")!.value).not.toBeNull();
      expect(frame.areas).toEqual(
        (await fix.getAreaFrame(500, "net")).areas.map((r) => ({
          ...r,
          value: r.value === null ? null : Math.round(r.value * 1e4) / 1e4,
        })),
      );
      const window: [number, number] = [100, 123];
      const w = await api.getAggregate({ areas: ["AREA_A"], eligibleOnly: true }, "net", window);
      expect(w!.length).toBe(24);
      expect(rounded(w!)).toEqual(
        rounded((await fix.getAggregate({ areas: ["AREA_A"], eligibleOnly: true }, "net", window))!),
      );
    });
    it("serves one opening shape, the same in the bundle and at the findings endpoint", async () => {
      const res = await fetch(`${BASE}/v1/findings/opening`);
      expect(await res.json()).toEqual((await api.getBundle()).opening);
    });
    it("serves the dataset catalogue as the fixture lists it, and a dataset's file byte for byte under the name the data side gave", async () => {
      const fixture = createFixtureData(audience);
      const catalogue = await api.getDatasets();
      expect(catalogue).toEqual(await fixture.getDatasets());
      const row = catalogue.datasets.find((d) => d.id === "station_register")!;
      const file = await api.getDatasetFile("station_register", "csv");
      const csv = row.files.find((f) => f.format === "csv")!;
      expect(file.filename).toBe("pgdt_station_register_2026-10-20.csv");
      expect(file.blob.size).toBe(csv.bytes);
      const text = new TextDecoder().decode(await file.blob.arrayBuffer());
      const lines = text
        .split(String.fromCharCode(10))
        .filter((l) => l && !(l.charCodeAt(0) === 0xfeff ? l.slice(1) : l).startsWith("#"));
      expect(lines.length - 1).toBe(csv.rows);
      // No run id or estimate version in the catalogue, whatever the audience.
      expect(leakedIdentifier(JSON.stringify(catalogue))).toBeNull();
      await expect(api.getDatasetFile("no_such_dataset", "csv")).rejects.toBeInstanceOf(ApiError);
    });
    it("refuses a missing station with an error that carries its status", async () => {
      await expect(api.getYear("NOWHERE/S99")).rejects.toBeInstanceOf(ApiError);
    });
    it("refuses a year statistic the route refuses: a run id, a repeat, p or x out of place or out of range", async () => {
      for (const query of [
        "variable=net&stat=max&run_id=x",
        "variable=net&stat=max&stat=min",
        "variable=net&stat=max&p=50",
        "variable=net&stat=percentile",
        "variable=net&stat=percentile&p=0",
        "variable=net&stat=percentile&p=100",
        "variable=net&stat=hours_above&x=1e3",
        "variable=net&stat=hours_above&x=1000001",
        "variable=gross&stat=max",
        "variable=net&stat=mean",
      ]) {
        const res = await fetch(`${BASE}/v1/station-statistics?${query}`);
        expect(res.status, query).toBe(400);
      }
      await expect(api.getStationStatistics("net", "percentile")).rejects.toBeInstanceOf(ApiError);
    });
  });
}
