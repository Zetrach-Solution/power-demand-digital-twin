import { http, HttpResponse, type HttpHandler } from "msw";
import { ApiError } from "./api";
import { createFixtureData, FIXTURE_RUN_ID } from "./fixture";
import type { components } from "./schema";
import type { Audience, Frame, ScenarioScreenOrder, ScenarioSpec } from "./types";

// A mock of the publication API's contract (dt/api/openapi.yaml), built from the synthetic fixtures. Every response body is typed by the generated
// schema, so a shape the draft does not allow fails to compile. It stands in for the real endpoints until they exist; the real ones then
// replace it by a URL change. Used by the contract test and by the example export.

type S = components["schemas"];
type Var = "net" | "pv" | "demand";
type Kind = "load" | "reverse";

const RUN = { runId: FIXTURE_RUN_ID, asOf: "2024-04-01" };
const r4 = (v: number) => Math.round(v * 1e4) / 1e4;
const round = (a: ArrayLike<number>) => Array.from(a, r4);
const nullable = (a: Float32Array) => Array.from(a, (v) => (Number.isNaN(v) ? null : r4(v)));
const notFound = () =>
  HttpResponse.json({ code: "not_found", message: "Not found" } satisfies S["Error"], { status: 404 });
export function mockHandlers(audience: Audience, base = "http://127.0.0.1:18960"): HttpHandler[] {
  const data = createFixtureData(audience);
  const url = (p: string) => `${base}${p}`;
  const q = (r: Request) => new URL(r.url).searchParams;
  const key = (p: unknown) => decodeURIComponent(String(p));
  // A station the register does not hold is a 404, as the real API answers.
  const known = async (p: unknown) => (await data.getBundle()).units.some((u) => u.key === key(p));
  // A member response carries no run id, estimate version or build id.
  const id = audience === "internal" ? { runId: RUN.runId } : {};
  const run = { ...id, asOf: RUN.asOf };
  const frame = (f: Frame): S["Frame"] => ({ values: nullable(f.values), cap: f.cap });

  // A refusal the fixture throws is answered with its status and body, as the route answers it.
  const refusal = (e: unknown) => {
    if (e instanceof ApiError) return HttpResponse.json(e.body as S["Error"], { status: e.status });
    throw e;
  };

  return [
    // The base case a member's spec names: a model name, its alias and a weather year, never the build's version.
    http.get(url("/v1/scenarios/base-case"), async () =>
      HttpResponse.json((await data.getScenarioBaseCase()) satisfies S["ScenarioBaseCase"]),
    ),
    // The Async Request-Reply routes: 202 with the status route in Location, the status, and the KPIs a page at a time (409 not_ready until the run succeeds).
    http.post(url("/v1/scenarios/runs"), async ({ request }) => {
      const spec = (await request.json().catch(() => null)) as ScenarioSpec | null;
      if (!spec?.base_case)
        return HttpResponse.json({ code: "invalid_spec", message: "not a valid spec" } satisfies S["Error"], {
          status: 422,
        });
      const a = await data.submitScenario(spec);
      return HttpResponse.json(a satisfies S["ScenarioRunAccepted"], {
        status: 202,
        headers: { Location: `/api/v1/scenarios/runs/${a.run_id}` },
      });
    }),
    // The member's own runs, newest first, a page at a time.
    http.get(url("/v1/scenarios/runs"), async ({ request }) =>
      data
        .listScenarioRuns(q(request).get("page_token") ?? undefined)
        .then((p) => HttpResponse.json(p satisfies S["ScenarioRunList"]), refusal),
    ),
    http.get(url("/v1/scenarios/runs/:runId"), async ({ params }) =>
      data.getScenarioRun(String(params.runId)).then((r) => HttpResponse.json(r satisfies S["ScenarioRun"]), refusal),
    ),
    // The rename of a member's own run (#1727): the fixture's rules, its 404 and 422.
    http.patch(url("/v1/scenarios/runs/:runId"), async ({ params, request }) => {
      const body = (await request.json().catch(() => null)) as S["ScenarioRunUpdate"] | null;
      return data
        .renameScenarioRun(String(params.runId), body?.display_name ?? null)
        .then((r) => HttpResponse.json(r satisfies S["ScenarioRun"]), refusal);
    }),
    // The cancel of a member's own run (#2189), an AIP-136 custom method: a `:` ends the run id, so the path is matched as a pattern, not a template.
    http.post(
      new RegExp(`^${base.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}/v1/scenarios/runs/([^/]+):cancel$`),
      async ({ request }) => {
        const runId = decodeURIComponent(/\/runs\/([^/]+):cancel$/.exec(new URL(request.url).pathname)![1]!);
        return data.cancelScenarioRun(runId).then((r) => HttpResponse.json(r satisfies S["ScenarioRunState"]), refusal);
      },
    ),
    http.get(url("/v1/scenarios/runs/:runId/kpis"), async ({ params, request }) =>
      data
        .getScenarioKpis(String(params.runId), q(request).get("cursor") ?? undefined)
        .then((p) => HttpResponse.json(p satisfies S["ScenarioRunKpis"]), refusal),
    ),
    // A multi-site screening's stations in the order the route gives them (#1940, #2022); an order outside the five is the fixed 400.
    http.get(url("/v1/scenarios/runs/:runId/stations"), async ({ params, request }) => {
      const order = (q(request).get("order") ?? "overload_hours") as ScenarioScreenOrder;
      const orders = [
        "overload_hours",
        "overload_energy_kwh",
        "reverse_flow_hours",
        "curtailed_energy_kwh",
        "firm_size_kw",
      ];
      if (!orders.includes(order))
        return HttpResponse.json({ code: "bad-request", message: "invalid request" } satisfies S["Error"], {
          status: 400,
        });
      return data
        .getScenarioStations(String(params.runId), order)
        .then((s) => HttpResponse.json(s satisfies S["ScenarioRunStations"]), refusal);
    }),
    // One station's hourly delta and the fixture's operating margin (409 not_ready until the run succeeds; 404 for a station the run does not name).
    http.get(url("/v1/scenarios/runs/:runId/stations/:key/hourly"), async ({ params }) =>
      data
        .getScenarioHourly(String(params.runId), key(params.key))
        .then((h) => HttpResponse.json(h satisfies S["ScenarioRunHourly"]), refusal),
    ),
    // The result as a file, under the name the route gives it (409 not_ready until the run succeeds); with compare, two runs side by side (#1767);
    // with order, the multi-site screening (#1957).
    http.get(url("/v1/scenarios/runs/:runId/export"), async ({ params, request }) => {
      const format = q(request).get("format") === "geojson" ? "geojson" : "csv";
      const lang = q(request).get("lang") === "ja" ? "ja" : "en";
      const order = (q(request).get("order") ?? undefined) as ScenarioScreenOrder | undefined;
      return data
        .getScenarioExport(String(params.runId), format, lang, q(request).get("compare") ?? undefined, order)
        .then(
          (f) =>
            new HttpResponse(f.text, {
              headers: {
                "content-type": format === "csv" ? "text/csv; charset=utf-8" : "application/geo+json",
                "content-disposition": `attachment; filename="${f.filename}"`,
              },
            }),
          refusal,
        );
    }),
    // Every served station's hours as a file, under the name the route gives it (409 not_ready until the run succeeds).
    http.get(url("/v1/scenarios/runs/:runId/hourly/export"), async ({ params, request }) =>
      data.getScenarioRunHourlyExport(String(params.runId), q(request).get("lang") === "ja" ? "ja" : "en").then(
        (f) =>
          new HttpResponse(f.text, {
            headers: {
              "content-type": "text/csv; charset=utf-8",
              "content-disposition": `attachment; filename="${f.filename}"`,
            },
          }),
        refusal,
      ),
    ),
    http.get(url("/healthz"), () => HttpResponse.json({ status: "ok" as const })),
    http.get(url("/v1/version"), () =>
      HttpResponse.json({
        ...(audience === "internal" ? { buildId: "fixture", mainSha: "0000000", estimateVersion: "fixture" } : {}),
        builtAt: "2024-04-01T00:00:00Z",
        ...(audience === "internal" ? { tierNotesSha256: "0".repeat(64) } : {}),
        contractVersion: "0.1.0-draft",
      } satisfies S["Version"]),
    ),
    // One row per sealed build, newest first; the build id and the estimate version are the internal view's.
    http.get(url("/v1/fiscal-years"), async () =>
      HttpResponse.json({
        fiscalYears: (await data.getFiscalYears()).map((y) => ({
          ...y,
          ...(audience === "internal" ? { buildId: RUN.runId, estimateVersion: "fixture" } : {}),
        })),
      } satisfies S["FiscalYears"]),
    ),
    http.get(url("/v1/copy"), async () => HttpResponse.json((await data.getCopy()) as S["Copy"])),
    http.get(url("/v1/register-sources"), async () =>
      // For signed-in callers only: the mock answers every caller it serves, as the other member routes do.
      HttpResponse.json({
        rows: (await data.getRegisterSources()) as S["RegisterSource"][],
      } satisfies S["RegisterSources"]),
    ),
    http.get(url("/v1/key-numbers"), async () =>
      HttpResponse.json({
        values: (await data.getKeyNumbers()) as Record<string, never>,
        fileSha256: "0".repeat(64),
        ...id,
      } satisfies S["KeyNumbers"]),
    ),
    http.get(url("/v1/bundle"), async () => {
      const b = await data.getBundle();
      return HttpResponse.json({ ...b, ...run } as unknown as S["Bundle"]);
    }),
    // The unversioned address is never cached and sends the client to the hashed one; the hashed one is immutable and is the run's current hash only.
    http.get(url("/v1/service-areas"), async () => {
      const b = await data.getBundle();
      return new HttpResponse(null, {
        status: 307,
        headers: { Location: b.serviceAreasHref, "Cache-Control": "no-store" },
      });
    }),
    http.get(url("/v1/service-areas/:hash"), async ({ params }) => {
      const b = await data.getBundle();
      if (!b.serviceAreasHref.endsWith(`/${String(params.hash)}`)) return notFound();
      const fc = await data.getServiceAreas(b.serviceAreasHref);
      return HttpResponse.json(
        {
          ...fc,
          simplification: {
            method: "topology-preserving (shared edges simplified once)",
            tolerance: 0,
            definition: "fixture",
          },
        } as unknown as S["ServiceAreas"],
        {
          headers: {
            "Cache-Control": "private, max-age=31536000, immutable",
            Vary: "Authorization",
            ETag: '"fixture"',
          },
        },
      );
    }),
    http.get(url("/v1/areas/frame"), async ({ request }) => {
      const p = q(request);
      const f = await data.getAreaFrame(Number(p.get("hour")), p.get("variable") as Var);
      return HttpResponse.json({
        ...f,
        areas: f.areas.map((a) => ({ ...a, value: a.value === null ? null : r4(a.value) })),
      } satisfies S["AreaFrame"]);
    }),
    http.get(url("/v1/frames"), async ({ request }) => {
      const p = q(request);
      // The variable the contract allows: net flow when absent, one of the three otherwise; a value outside them, or a repeat, is a 400.
      const variables = p.getAll("variable");
      if (variables.length > 1 || (variables.length === 1 && !["net", "pv", "demand"].includes(variables[0]!)))
        return HttpResponse.json(
          { code: "bad_request", message: "variable is net, pv or demand" } satisfies S["Error"],
          {
            status: 400,
          },
        );
      const variable = (variables[0] ?? "net") as Var;
      if (p.has("hour")) return HttpResponse.json(frame(await data.getFrame(Number(p.get("hour")), variable)));
      // The page asks a range of net flow only; a range of another variable is refused here rather than answered with net flow.
      if (variable !== "net")
        return HttpResponse.json(
          { code: "bad_request", message: "this mock serves a range of net flow only" } satisfies S["Error"],
          {
            status: 400,
          },
        );
      if (p.has("from") && p.has("to"))
        return HttpResponse.json(frame(await data.getFrameRange(Number(p.get("from")), Number(p.get("to")))));
      return HttpResponse.json({ code: "bad_request", message: "hour, or from and to" } satisfies S["Error"], {
        status: 400,
      });
    }),
    http.get(url("/v1/stations/:key/series"), async ({ params }) => {
      if (!(await known(params.key))) return notFound();
      const y = await data.getYear(key(params.key));
      return HttpResponse.json({
        net: round(y.net),
        gross: round(y.gross),
        pv: round(y.pv),
        ...run,
      } satisfies S["Year"]);
    }),
    http.get(url("/v1/station-statistics"), async ({ request }) => {
      const p = q(request);
      // The route's own refusals, one fixed 400: another parameter or a repeat; an unknown variable or statistic; p without a percentile, or x without the hours above a value, or either
      // missing where it is required; p not a whole number from 1 to 99; x not a plain decimal within 1,000,000.
      const refused = () =>
        HttpResponse.json(
          { code: "bad_request", message: "a parameter is missing or malformed" } satisfies S["Error"],
          {
            status: 400,
          },
        );
      const names = [...p.keys()];
      if (names.some((k) => !["variable", "stat", "p", "x"].includes(k) || p.getAll(k).length > 1)) return refused();
      const variable = p.get("variable") ?? "";
      const stat = p.get("stat") ?? "";
      if (!["net", "pv", "demand"].includes(variable) || !["max", "min", "percentile", "hours_above"].includes(stat))
        return refused();
      if ((stat === "percentile") !== p.has("p") || (stat === "hours_above") !== p.has("x")) return refused();
      const pp = p.get("p");
      const x = p.get("x");
      if (pp !== null && (!/^\d+$/.test(pp) || Number(pp) < 1 || Number(pp) > 99)) return refused();
      if (x !== null && (!/^-?[0-9]{1,7}(\.[0-9]{1,6})?$/.test(x) || Math.abs(Number(x)) > 1e6)) return refused();
      const values = await data.getStationStatistics(
        variable as Var,
        stat as "max" | "min" | "percentile" | "hours_above",
        pp !== null ? Number(pp) : x !== null ? Number(x) : undefined,
      );
      return HttpResponse.json({
        values: Array.from(values, (v) => (Number.isNaN(v) ? null : v)),
        ...id,
      } satisfies S["StationStatistics"]);
    }),
    http.get(url("/v1/aggregate"), async ({ request }) => {
      const p = q(request);
      const areas = (p.get("areas") ?? "").split(",").filter(Boolean);
      const window: [number, number] | undefined =
        p.has("from") && p.has("to") ? [Number(p.get("from")), Number(p.get("to"))] : undefined;
      const values = await data.getAggregate(
        { areas, eligibleOnly: p.get("eligibleOnly") === "true" },
        p.get("variable") as Var,
        window,
      );
      return HttpResponse.json({
        values: round(values ?? []),
        ...(window ? { from: window[0] } : {}),
        ...id,
      } satisfies S["Series"]);
    }),
    // The dataset catalogue and a dataset's file, as the fixture makes them; an unknown dataset or format is a 404.
    http.get(url("/v1/datasets"), async () => HttpResponse.json((await data.getDatasets()) satisfies S["Datasets"])),
    http.get(url("/v1/export/dataset"), async ({ request }) => {
      const p = q(request);
      const format = p.get("format");
      if (format !== "parquet" && format !== "csv") return notFound();
      try {
        const f = await data.getDatasetFile(p.get("dataset") ?? "", format);
        return new HttpResponse(f.blob, {
          headers: { "content-type": f.blob.type, "content-disposition": `attachment; filename="${f.filename}"` },
        });
      } catch {
        return notFound();
      }
    }),
    http.get(url("/v1/headroom/export"), async ({ request }) => {
      const p = q(request);
      const text = await data.getHeadroomExport(p.get("kind") as Kind, p.get("lang") === "ja" ? "ja" : "en");
      return new HttpResponse(text, { headers: { "content-type": "text/csv; charset=utf-8" } });
    }),
    http.get(url("/v1/export/series"), async ({ request }) => {
      const p = q(request);
      const text = await data.getSeriesExport(
        p.get("scope") === "area"
          ? { scope: "area", area: p.get("area") ?? "" }
          : { scope: "station", key: p.get("key") ?? "" },
        p.get("lang") === "ja" ? "ja" : "en",
      );
      return new HttpResponse(text, { headers: { "content-type": "text/csv; charset=utf-8" } });
    }),
    http.get(url("/v1/headroom/map"), async ({ request }) => {
      const m = await data.getHeadroomMap(q(request).get("kind") as Kind);
      if (!m) return notFound();
      return HttpResponse.json({
        kind: m.kind,
        values: nullable(m.values),
        ...(m.reasons ? { reasons: m.reasons } : {}),
        ...(m.memberReasons ? { memberReasons: m.memberReasons } : {}),
        ...(m.longFeederLikely ? { longFeederLikely: m.longFeederLikely } : {}),
        ...(m.counts ? { counts: m.counts } : {}),
        scale: m.scale,
        ...id,
        asOf: RUN.asOf,
      } satisfies S["HeadroomMap"]);
    }),
    http.get(url("/v1/stations/:key/headroom/series"), async ({ params, request }) => {
      if (!(await known(params.key))) return notFound();
      const s = await data.getHeadroomSeries(key(params.key), q(request).get("kind") as Kind);
      return s ? HttpResponse.json({ values: round(s), ...id } satisfies S["Series"]) : notFound();
    }),
    http.get(url("/v1/stations/:key/headroom"), async ({ params, request }) => {
      if (!(await known(params.key))) return notFound();
      const kind = q(request).get("kind") as Kind;
      const h = await data.getHeadroom(key(params.key), kind);
      if (h)
        return HttpResponse.json({
          ...h,
          operatingCapacitySource: "opcap_mva",
          // deprecated, served with the same values until their Sunset (dt/api/openapi.yaml)
          capacity: h.operatingCapacityMw,
          capacitySource: "opcap_mva",
          duration: round(h.duration),
        } satisfies S["Headroom"]);
      // A kind the audience is not offered is one identical 404 for every station. A missing record of an offered kind says why, as far as the audience may be told.
      const m = await data.getHeadroomMap(kind);
      const i = (await data.getBundle()).units.findIndex((u) => u.key === key(params.key));
      const memberReason = m?.memberReasons?.[i] ?? undefined;
      const reason = m?.reasons?.[i] ?? undefined;
      return HttpResponse.json(
        {
          code: "not_found",
          message: "No record",
          ...(memberReason ? { memberReason } : {}),
          ...(reason ? { reason } : {}),
        } satisfies S["Error"],
        { status: 404 },
      );
    }),
    http.get(url("/v1/findings/opening"), async () =>
      HttpResponse.json((await data.getBundle()).opening satisfies S["OpeningFinding"]),
    ),
  ];
}
