import {
  InfiniteQueryObserver,
  QueryClient,
  type FetchQueryOptions,
  type InfiniteData,
  type Query,
} from "@tanstack/react-query";
import { setupServer } from "msw/node";
import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";
import { ApiError, createApiData } from "./api";
import { createFixtureData, FIXTURE_COLLEAGUE_RUN_ID, FIXTURE_YEAR } from "./fixture";
import { mockHandlers } from "./mockApi";
import {
  allKpis,
  anyInFlight,
  isCancellable,
  isTerminal,
  notServed,
  pollDelay,
  scenarioKpisQuery,
  scenarioRunQuery,
  scenarioRunsQuery,
} from "./scenario";
import type { GridData, ScenarioKpiRow, ScenarioRun, ScenarioRunPage, ScenarioSpec } from "./types";

// A test spec on the synthetic fixture: the base case names are the test's own, not the served build's.
const spec = (size_kw: number): ScenarioSpec => ({
  base_case: { model_name: "fixture-model", alias: "champion", weather_year: 2000 },
  modifications: [
    { type: "add_pv", station_id: "AREA_A/S02", size_kw },
    { type: "add_load", station_id: "AREA_A/S01", size_kw, profile: "flat", connection: "firm" },
  ],
});

describe("the scenario routes over the contract mock", () => {
  const BASE = "http://127.0.0.1:18960";
  const server = setupServer(...mockHandlers("member", BASE));
  let api: GridData;
  beforeAll(() => {
    server.listen({ onUnhandledFrame: "error" });
    api = createApiData(BASE);
  });
  afterAll(() => server.close());

  it("cancels a member's own run at its :cancel path, and the status route then answers it cancelled (#2189)", async () => {
    const a = await api.submitScenario(spec(4321));
    const cancelled = await api.cancelScenarioRun(a.run_id);
    expect([cancelled.run_id, cancelled.status]).toEqual([a.run_id, "cancelled"]);
    expect((await api.getScenarioRun(a.run_id)).status).toBe("cancelled");
    await expect(api.cancelScenarioRun(FIXTURE_COLLEAGUE_RUN_ID)).rejects.toMatchObject({ status: 403 });
  });

  it("serves the base case a spec names, which the write route accepts as it stands", async () => {
    const base_case = await api.getScenarioBaseCase();
    expect(base_case).toEqual(await createFixtureData("member").getScenarioBaseCase());
    expect(Object.keys(base_case).sort()).toEqual(["alias", "model_name", "weather_year"]);
    expect(base_case.alias).toBe("champion");
    const a = await api.submitScenario({
      base_case,
      modifications: [{ type: "add_load", station_id: "AREA_A/S01", size_kw: 9, profile: "flat", connection: "firm" }],
    });
    expect(a.status).toBe("queued");
  });

  it("accepts a spec, answers the same run for the same spec, and refuses a body that is not a spec with 422", async () => {
    const a = await api.submitScenario(spec(500));
    expect(a.status).toBe("queued");
    expect((await api.submitScenario(spec(500))).run_id).toBe(a.run_id);
    expect((await api.submitScenario(spec(600))).run_id).not.toBe(a.run_id);
    const refused = await api.submitScenario({} as ScenarioSpec).catch((e: unknown) => e);
    expect(refused).toBeInstanceOf(ApiError);
    expect((refused as ApiError).status).toBe(422);
  });

  it("moves a run from queued through running to succeeded, and answers its KPIs with 409 not_ready until then", async () => {
    const { run_id } = await api.submitScenario(spec(700));
    const statuses = [];
    for (let i = 0; i < 3; i++) {
      const kpis = await api.getScenarioKpis(run_id).catch((e: unknown) => e);
      if (statuses.at(-1) !== "succeeded")
        expect([(kpis as ApiError).status, (kpis as ApiError).body]).toMatchObject([409, { code: "not_ready" }]);
      statuses.push((await api.getScenarioRun(run_id)).status);
    }
    expect(statuses).toEqual(["queued", "running", "succeeded"]);
    const rows = await allKpis(api, run_id);
    expect(rows?.map((r) => r.kpi)).toContain("reverse_flow_hours_base");
  });

  it("gives a run's result as a file under the route's name once it has succeeded, and 409 not_ready before", async () => {
    const { run_id, spec_hash } = await api.submitScenario(spec(800));
    expect(await api.getScenarioExport(run_id, "csv", "en").catch((e: unknown) => (e as ApiError).status)).toBe(409);
    for (let i = 0; i < 3; i++) await api.getScenarioRun(run_id);
    const csv = await api.getScenarioExport(run_id, "csv", "ja");
    expect(csv.filename).toBe(`pddt_whatif_AREA_A_S02_2024-04-01_${spec_hash.slice(0, 8)}.csv`);
    expect(csv.text.split("\r\n")[1]).toBe(
      "station_key,station_name,area,kpi,kpi_label,without_project,with_project,change",
    );
    const geo = await api.getScenarioExport(run_id, "geojson", "en");
    expect(
      JSON.parse(geo.text).features.map((f: { properties: { station_key: string } }) => f.properties.station_key),
    ).toEqual(["AREA_A/S01", "AREA_A/S02"]);
  });

  it("gives a multi-site screening as one file in the stations route's order for every order, as CSV or GeoJSON", async () => {
    const { run_id, spec_hash } = await api.submitScenario(spec(800)); // the run above, succeeded: the list below still reads it newest
    const orders = ["overload_hours", "overload_energy_kwh", "reverse_flow_hours", "curtailed_energy_kwh"] as const;
    for (const order of orders) {
      const file = await api.getScenarioExport(run_id, "csv", "en", undefined, order);
      expect(file.filename).toMatch(
        new RegExp(`^pddt_whatif_screening_[a-z_]+_AREA_A_S02_2024-04-01_${spec_hash.slice(0, 8)}\\.csv$`),
      );
      const body = file.text.split("\r\n").filter((l) => l && !l.startsWith("# "));
      expect(body[0]!.split(",").slice(0, 6)).toEqual([
        "position",
        "station_key",
        "station_name",
        "area",
        "counted",
        "note",
      ]);
      // the first two cells, position and key, hold no comma
      const cells = body.slice(1).map((l) =>
        l
          .split(",")
          .slice(0, 2)
          .map((c) => (c === "" ? "" : (JSON.parse(c) as string))),
      );
      const served = (await api.getScenarioStations(run_id, order)).stations;
      expect(cells.map((c) => c[1])).toEqual(served.map((s) => s.station_id));
      let n = 0;
      expect(cells.map((c) => c[0])).toEqual(served.map((s) => (s.counted ? String(++n) : "")));
    }
    // As GeoJSON (#2034): one feature per station in the same order, the firm size a null where the route's is
    const geo = await api.getScenarioExport(run_id, "geojson", "en", undefined, "firm_size_kw");
    expect(geo.filename).toMatch(/^pddt_whatif_screening_firm_kw_.*\.geojson$/);
    const features = (
      JSON.parse(geo.text) as { features: { properties: { station_key: string; firm_size_kw: number | null } }[] }
    ).features;
    const served = (await api.getScenarioStations(run_id, "firm_size_kw")).stations;
    expect(features.map((f) => [f.properties.station_key, f.properties.firm_size_kw])).toEqual(
      served.map((s) => [s.station_id, s.firm_size_kw]),
    );
    const refused = await api.getScenarioExport(run_id, "csv", "en", run_id, "overload_hours").catch((e: unknown) => e);
    expect((refused as ApiError).status).toBe(400);
  });

  it("lists the member's runs newest first, each once across pages, with the project and base case as entered", async () => {
    const seen: string[] = [];
    let token: string | undefined;
    let pages = 0;
    do {
      const page = await api.listScenarioRuns(token);
      seen.push(...page.runs.map((r) => r.run_id));
      token = page.next_page_token ?? undefined;
      pages++;
    } while (token !== undefined);
    expect(pages).toBeGreaterThan(1);
    expect(new Set(seen).size).toBe(seen.length);
    const first = (await api.listScenarioRuns()).runs[0]!;
    expect(first.run_id).toBe(seen[0]);
    expect(seen).toEqual([...seen].sort().reverse()); // the fixture's ids rise with its times: newest first
    expect(first.modifications).toEqual(spec(800).modifications);
    expect(first.base_case).toEqual(spec(800).base_case);
    expect(Object.keys(first).sort()).toEqual([
      "base_built_on",
      "base_case",
      "base_case_current",
      "created_at",
      "display_name",
      "modifications",
      "own",
      "run_id",
      "spec_hash",
      "status",
      "updated_at",
    ]);
  });

  it("gives every station's hours as a file under the route's name, without and with only on the served base case, and 409 before", async () => {
    const lines = (text: string) => text.split("\r\n");
    const other = await api.submitScenario(spec(900));
    expect(await api.getScenarioRunHourlyExport(other.run_id, "en").catch((e: unknown) => (e as ApiError).status)).toBe(
      409,
    );
    for (let i = 0; i < 3; i++) await api.getScenarioRun(other.run_id);
    const file = await api.getScenarioRunHourlyExport(other.run_id, "ja");
    expect(file.filename).toBe(`pddt_whatif_hourly_AREA_A_S02_2024-04-01_${other.spec_hash.slice(0, 8)}.csv`);
    expect(lines(file.text)[1]).toBe(
      "station_key,hour_jst,net_flow_without_project_kw,net_flow_with_project_kw,net_flow_change_kw,demand_change_kw,pv_change_kw,pv_curtailed_kw,load_curtailed_kw,storage_kw,storage_soc_kwh",
    );
    const first = lines(file.text)[2]!.split(",");
    expect(first.slice(0, 4)).toEqual(["AREA_A/S01", "2024-04-01T00:00:00+09:00", "", ""]); // another base case: no year is added to
    expect(first[4]).toBe("900");
    const base_case = await api.getScenarioBaseCase();
    const served = await api.submitScenario({ ...spec(900), base_case });
    for (let i = 0; i < 3; i++) await api.getScenarioRun(served.run_id);
    const row = lines((await api.getScenarioRunHourlyExport(served.run_id, "en")).text)[2]!.split(",");
    expect(Number(row[3])).toBeCloseTo(Number(row[2]) + Number(row[4]), 6);
    expect(notServed(new ApiError(404, { code: "not_served", message: "x" }))).toBe(true);
    expect(notServed(new ApiError(404, { code: "not_found", message: "x" }))).toBe(false);
  });

  it("gives a flexible load's curtailment profile in the hourly file, summing to the run's curtailed energy (#1704)", async () => {
    const flexible: ScenarioSpec = {
      base_case: spec(0).base_case,
      modifications: [
        { type: "add_load", station_id: "AREA_A/S01", size_kw: 3000, profile: "flat", connection: "flexible" },
      ],
    };
    const { run_id } = await api.submitScenario(flexible);
    for (let i = 0; i < 3; i++) await api.getScenarioRun(run_id);
    const rows = (await api.getScenarioRunHourlyExport(run_id, "en")).text
      .split("\r\n")
      .slice(2)
      .filter(Boolean)
      .map((l) => l.split(","));
    const kpi = (await allKpis(api, run_id))!.find((r) => r.kpi === "load_curtailed_energy_kwh")!.value;
    const load = rows.reduce((s, r) => s + Number(r[8]), 0);
    expect(kpi).toBeGreaterThan(0);
    expect(load).toBeCloseTo(kpi, 3);
    expect(rows.every((r) => r[7] === "0" && Number(r[8]) >= 0 && Number(r[8]) <= 3000)).toBe(true);
  });

  it("gives the storage operating profile in the hourly file, its charge summing to the run's charged energy, within the capacity (#1832)", async () => {
    const storage: ScenarioSpec = {
      base_case: spec(0).base_case,
      modifications: [
        {
          type: "add_storage",
          station_id: "AREA_A/S01",
          power_kw: 2000,
          duration_h: 4,
          round_trip_efficiency: 0.9,
          dispatch: "reverse_flow",
        },
      ],
    };
    const { run_id } = await api.submitScenario(storage);
    for (let i = 0; i < 3; i++) await api.getScenarioRun(run_id);
    const rows = (await api.getScenarioRunHourlyExport(run_id, "en")).text
      .split("\r\n")
      .slice(2)
      .filter(Boolean)
      .map((l) => l.split(","));
    const kpis = (await allKpis(api, run_id))!;
    const kpi = (name: string) => kpis.find((r) => r.kpi === name)!.value;
    const flow = rows.map((r) => Number(r[9]));
    expect(rows.length).toBe(FIXTURE_YEAR.hours);
    expect(flow.reduce((s, v) => s + Math.max(v, 0), 0)).toBeCloseTo(kpi("charged_energy_kwh"), 3);
    expect(flow.reduce((s, v) => s + Math.max(-v, 0), 0)).toBeCloseTo(kpi("discharged_energy_kwh"), 3);
    expect(rows.every((r) => Number(r[10]) >= 0 && Number(r[10]) <= 2000 * 4)).toBe(true);
    const flexible = await api.submitScenario({
      base_case: spec(0).base_case,
      modifications: [
        { type: "add_load", station_id: "AREA_A/S01", size_kw: 3000, profile: "flat", connection: "flexible" },
      ],
    });
    for (let i = 0; i < 3; i++) await api.getScenarioRun(flexible.run_id);
    const none = (await api.getScenarioRunHourlyExport(flexible.run_id, "en")).text
      .split("\r\n")
      .slice(2)
      .filter(Boolean);
    expect(none.every((l) => l.split(",").slice(9).join(",") === "0,0")).toBe(true); // no storage part: zeros
  });

  it("gives two runs on one base case side by side as one CSV under the route's name, and 409 on different base cases (#1767)", async () => {
    const a = await api.submitScenario(spec(810));
    const b = await api.submitScenario(spec(820));
    const c = await api.submitScenario({ ...spec(830), base_case: { ...spec(830).base_case!, alias: "challenger" } });
    for (const r of [a, b, c]) for (let i = 0; i < 3; i++) await api.getScenarioRun(r.run_id);
    const csv = await api.getScenarioExport(a.run_id, "csv", "en", b.run_id);
    expect(csv.filename).toBe(
      `pddt_whatif_compare_AREA_A_S02_2024-04-01_${a.spec_hash.slice(0, 8)}_${b.spec_hash.slice(0, 8)}.csv`,
    );
    expect(csv.text.split("\r\n")[3]).toBe(
      "station_key,station_name,area,kpi,kpi_label,without_project,first_run,second_run,difference",
    );
    const refused = await api.getScenarioExport(a.run_id, "csv", "en", c.run_id).catch((e: unknown) => e);
    expect([(refused as ApiError).status, (refused as ApiError).body]).toMatchObject([
      409,
      { code: "different_base_case" },
    ]);
  });
});

describe("the fixture's runs", () => {
  it("are kept across a reload in the store it is given, and start empty without one", async () => {
    const store = new Map<string, string>();
    const kept = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
    };
    const { run_id } = await createFixtureData("member", false, kept).submitScenario(spec(500));
    const again = createFixtureData("member", false, kept);
    expect((await again.listScenarioRuns()).runs.map((r) => r.run_id)).toEqual([run_id]);
    expect((await again.getScenarioRun(run_id)).run_id).toBe(run_id);
    expect((await createFixtureData("member").listScenarioRuns()).runs).toEqual([]);
  });
  it("take a name as the rename route does: kept across a reload, stripped, cleared when empty, refused past 80 characters (#1727)", async () => {
    const store = new Map<string, string>();
    const kept = {
      getItem: (k: string) => store.get(k) ?? null,
      setItem: (k: string, v: string) => void store.set(k, v),
    };
    const data = createFixtureData("member", false, kept);
    const { run_id } = await data.submitScenario(spec(500));
    expect((await data.renameScenarioRun(run_id, "  Storage 2 h ")).display_name).toBe("Storage 2 h");
    const again = createFixtureData("member", false, kept);
    expect((await again.listScenarioRuns()).runs[0]!.display_name).toBe("Storage 2 h");
    for (const bad of ["x".repeat(81), "a\nb"])
      await expect(again.renameScenarioRun(run_id, bad)).rejects.toMatchObject({ status: 422 });
    expect((await again.renameScenarioRun(run_id, "x".repeat(80))).display_name).toHaveLength(80);
    expect((await again.renameScenarioRun(run_id, " ")).display_name).toBeNull();
    await expect(again.renameScenarioRun("no-such-run", "x")).rejects.toMatchObject({ status: 404 });
  });
  it("serve one colleague's run by its id alone: own false, not in the list, renamed by its member only (#2091)", async () => {
    const data = createFixtureData("member");
    const { run_id } = await data.submitScenario(spec(500));
    expect((await data.getScenarioRun(run_id)).own).toBe(true);
    const colleague = await data.getScenarioRun(FIXTURE_COLLEAGUE_RUN_ID);
    expect([colleague.status, colleague.own]).toEqual(["succeeded", false]);
    expect((await data.listScenarioRuns()).runs.map((r) => [r.run_id, r.own])).toEqual([[run_id, true]]);
    await expect(data.renameScenarioRun(FIXTURE_COLLEAGUE_RUN_ID, "x")).rejects.toMatchObject({ status: 404 });
    expect(Object.keys(colleague)).not.toContain("subject");
  });
  it("are cancelled as the cancel route does: a queued or running run once and again alike, never moved on, never reused; an ended one 409, a colleague's 403 (#2189)", async () => {
    const data = createFixtureData("member");
    const { run_id } = await data.submitScenario(spec(500));
    await data.getScenarioRun(run_id);
    expect((await data.getScenarioRun(run_id)).status).toBe("running");
    const cancelled = await data.cancelScenarioRun(run_id);
    expect(Object.keys(cancelled).sort()).toEqual(["created_at", "run_id", "spec_hash", "status", "updated_at"]);
    expect(cancelled.status).toBe("cancelled");
    expect(await data.cancelScenarioRun(run_id)).toEqual(cancelled);
    expect((await data.getScenarioRun(run_id)).status).toBe("cancelled"); // a poll never moves it on
    expect((await data.listScenarioRuns()).runs[0]!.status).toBe("cancelled");
    expect((await data.submitScenario(spec(500))).run_id).not.toBe(run_id); // the same project again: a new run
    await expect(data.cancelScenarioRun(FIXTURE_COLLEAGUE_RUN_ID)).rejects.toMatchObject({ status: 403 });
    const done = (await data.submitScenario(spec(700))).run_id;
    for (let i = 0; i < 3; i++) await data.getScenarioRun(done);
    await expect(data.cancelScenarioRun(done)).rejects.toMatchObject({
      status: 409,
      body: { code: "not_cancellable" },
    });
    await expect(data.cancelScenarioRun("no-such-run")).rejects.toMatchObject({ status: 404 });
  });
});

/**
 * What the query observer does in a page: fetch, ask the options' `refetchInterval`, and fetch again until it answers false. The observer itself never
 * polls under node (TanStack Query switches intervals off where there is no window), so the loop is driven here; the delays it would wait are returned.
 */
async function poll<T>(options: {
  queryKey: readonly unknown[];
  queryFn?: unknown;
  retry?: unknown;
  refetchInterval?: unknown;
}): Promise<{ data: T; delays: number[] }> {
  const client = new QueryClient();
  const interval = options.refetchInterval as (q: Query) => number | false;
  const delays: number[] = [];
  for (;;) {
    await client.fetchQuery({ ...(options as FetchQueryOptions), staleTime: 0 });
    const q = client.getQueryCache().find({ queryKey: options.queryKey })!;
    const d = interval(q);
    if (d === false) return { data: q.state.data as T, delays };
    delays.push(d);
    if (delays.length > 20) throw new Error("still polling after 20 answers");
  }
}

describe("useScenarioRun's queries", () => {
  it("backs off from 2 s to 15 s", () => {
    expect([1, 2, 3, 4, 9].map(pollDelay)).toEqual([2000, 4000, 8000, 15000, 15000]);
  });

  it("polls the status route until the run succeeds, then stops", async () => {
    const data = createFixtureData();
    const { run_id } = await data.submitScenario(spec(500));
    const read = vi.spyOn(data, "getScenarioRun");
    const { data: run, delays } = await poll<ScenarioRun>(scenarioRunQuery(data, run_id));
    expect(run.status).toBe("succeeded");
    expect(read.mock.results.length).toBe(3);
    expect(delays).toEqual([2000, 4000]);
  });

  it("reads the member's list again when a polled run reaches a terminal status, so the list shows it succeeded (#1537)", async () => {
    const data = createFixtureData();
    const { run_id } = await data.submitScenario(spec(500));
    const client = new QueryClient();
    const listed = () =>
      client.getQueryData<InfiniteData<ScenarioRunPage>>(scenarioRunsQuery(data).queryKey)?.pages[0]?.runs[0]?.status;
    const list = vi.spyOn(data, "listScenarioRuns");
    // The list as the page holds it after the submit, with an observer, as the tab's My scenarios is.
    const observer = new InfiniteQueryObserver(client, scenarioRunsQuery(data));
    const off = observer.subscribe(() => undefined);
    await vi.waitFor(() => expect(listed()).toBe("queued"));
    const read = (await client.fetchQuery({ ...scenarioRunQuery(data, run_id), staleTime: 0 })).status;
    expect([read, list.mock.calls.length]).toEqual(["queued", 1]);
    for (const status of ["running", "succeeded"])
      expect((await client.fetchQuery({ ...scenarioRunQuery(data, run_id), staleTime: 0 })).status).toBe(status);
    await vi.waitFor(() => expect(listed()).toBe("succeeded"));
    expect(list.mock.calls.length).toBe(2);
    // A further read of a run already terminal leaves the list alone.
    await client.fetchQuery({ ...scenarioRunQuery(data, run_id), staleTime: 0 });
    expect(list.mock.calls.length).toBe(2);
    off();
  });

  it("stops at failed as at succeeded", async () => {
    const data = createFixtureData();
    vi.spyOn(data, "getScenarioRun").mockResolvedValue({
      run_id: "r",
      status: "failed",
      spec_hash: "h",
      created_at: "2026-12-21T00:00:00Z",
      updated_at: "2026-12-21T00:00:00Z",
      modifications: [],
      base_case: null,
      display_name: null,
      base_case_current: null,
      base_built_on: null,
      own: true,
    });
    expect((await poll<ScenarioRun>(scenarioRunQuery(data, "r"))).delays).toEqual([]);
  });

  it("delivers every KPI row exactly once across pages", async () => {
    const data = createFixtureData();
    const { run_id } = await data.submitScenario(spec(500));
    for (let i = 0; i < 3; i++) await data.getScenarioRun(run_id);
    const pages = vi.spyOn(data, "getScenarioKpis");
    const rows = (await allKpis(data, run_id))!;
    expect(pages.mock.calls.length).toBeGreaterThan(1);
    const keys = rows.map((r) => `${r.station_id} ${r.kpi}`);
    expect(new Set(keys).size).toBe(keys.length);
    // Each station's rows, all of them: those of its own one-station run, as the engine runs each station of a spec alone (#1940).
    for (const m of spec(500).modifications!) {
      const own = await data.submitScenario({ ...spec(500), modifications: [m] });
      for (let i = 0; i < 3; i++) await data.getScenarioRun(own.run_id);
      const alone = (await allKpis(data, own.run_id))!;
      expect(rows.filter((r) => r.station_id === m.station_id)).toEqual(alone);
    }
  });

  it("keeps polling the KPIs while the route answers 409 not_ready", async () => {
    const data = createFixtureData();
    let refusals = 2;
    const page = vi.spyOn(data, "getScenarioKpis").mockImplementation(async () => {
      if (refusals-- > 0) throw new ApiError(409, { code: "not_ready", message: "x", status: "running" });
      const rows = [{ station_id: "AREA_A/S01", kpi: "k", value: 1 }];
      return { run_id: "r", spec_hash: "h", rows, limit: 1, truncated: false, next: null };
    });
    const { data: rows, delays } = await poll<ScenarioKpiRow[]>(scenarioKpisQuery(data, "r", true));
    expect(rows).toEqual([{ station_id: "AREA_A/S01", kpi: "k", value: 1 }]);
    expect(page).toHaveBeenCalledTimes(3);
    expect(delays).toEqual([2000, 4000]);
  });
});

describe("the member's list of runs (scenarioRunsQuery)", () => {
  const run = (run_id: string, status: ScenarioRun["status"]): ScenarioRun => ({
    run_id,
    status,
    spec_hash: "h",
    created_at: "2026-12-21T00:00:00Z",
    updated_at: "2026-12-21T00:00:00Z",
    modifications: [],
    base_case: null,
    display_name: null,
    base_case_current: null,
    base_built_on: null,
    own: true,
  });
  // Read the list as the page holds it, every loaded page, and answer what its refetchInterval asks for next.
  const reader = (data: GridData, pages = 1) => {
    const client = new QueryClient();
    const options = scenarioRunsQuery(data);
    const interval = options.refetchInterval as unknown as (q: Query) => number | false;
    return async () => {
      await client.fetchInfiniteQuery({ ...options, pages, staleTime: 0 });
      return interval(client.getQueryCache().find({ queryKey: options.queryKey })!);
    };
  };

  it("polls every 15 s while a listed run is queued, and stops once the next read shows it succeeded", async () => {
    const data = createFixtureData();
    vi.spyOn(data, "listScenarioRuns")
      .mockResolvedValueOnce({ runs: [run("b", "queued"), run("a", "succeeded")], next_page_token: null })
      .mockResolvedValueOnce({ runs: [run("b", "succeeded"), run("a", "succeeded")], next_page_token: null });
    const read = reader(data);
    expect(await read()).toBe(15_000);
    expect(await read()).toBe(false);
  });

  it("does not poll a list whose runs have all succeeded, failed or been cancelled", async () => {
    const data = createFixtureData();
    vi.spyOn(data, "listScenarioRuns").mockResolvedValue({
      runs: [run("c", "cancelled"), run("b", "failed"), run("a", "succeeded")],
      next_page_token: null,
    });
    expect(await reader(data)()).toBe(false);
    expect(anyInFlight(undefined)).toBe(false);
  });

  it("stops polling a run once it is cancelled, and only a queued or running run is cancellable (#2189)", async () => {
    expect(
      ["queued", "running", "succeeded", "failed", "cancelled"].map((s) => isTerminal(s as ScenarioRun["status"])),
    ).toEqual([false, false, true, true, true]);
    expect(
      ["queued", "running", "succeeded", "failed", "cancelled"].map((s) => isCancellable(s as ScenarioRun["status"])),
    ).toEqual([true, true, false, false, false]);
    const data = createFixtureData();
    vi.spyOn(data, "getScenarioRun")
      .mockResolvedValueOnce(run("r", "running"))
      .mockResolvedValueOnce(run("r", "cancelled"));
    const { data: last, delays } = await poll<ScenarioRun>(scenarioRunQuery(data, "r"));
    expect(last.status).toBe("cancelled");
    expect(delays).toEqual([2000]);
  });

  it("polls while the only running run is on the second loaded page", async () => {
    const data = createFixtureData();
    const list = vi
      .spyOn(data, "listScenarioRuns")
      .mockImplementation(async (token) =>
        token === undefined
          ? { runs: [run("c", "succeeded")], next_page_token: "p2" }
          : { runs: [run("a", "running")], next_page_token: null },
      );
    expect(await reader(data, 2)()).toBe(15_000);
    expect(list.mock.calls.map((c) => c[0])).toEqual([undefined, "p2"]);
  });
});
