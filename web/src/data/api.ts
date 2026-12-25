import createClient, { type Middleware } from "openapi-fetch";
import { distinctYears, withFiscalYear } from "./fiscalYear";
import { scopeQuery } from "./stationScope";
import type { components, paths } from "./schema";
import type {
  AreaFrame,
  Bundle,
  Copy,
  Frame,
  GridData,
  Headroom,
  HeadroomMap,
  RegisterSource,
  Scope,
  ServiceAreas,
  StationExportCount,
  Variable,
  Year,
} from "./types";

// The GridData implementation over the publication API. The types come from the contract (dt/api/openapi.yaml, generated into api.d.ts); this file only
// maps the wire shapes onto the interface the screens already use. It computes no value: it renames, converts to typed arrays, and turns a
// "does not exist for this audience" (404) into null.

type Schemas = components["schemas"];

/** A function that returns the current access token, or null before login. Set once by the login flow. */
let tokenProvider: () => string | null = () => null;
export const setTokenProvider = (f: () => string | null) => {
  tokenProvider = f;
};

const auth: Middleware = {
  onRequest({ request }) {
    const token = tokenProvider();
    if (token) request.headers.set("Authorization", `Bearer ${token}`);
    return request;
  },
};

// The pinned fiscal year, on the routes that take it (`withFiscalYear`): the screens never pass it, as they never pass the token.
const fiscalYear: Middleware = {
  onRequest({ request, schemaPath }) {
    const url = withFiscalYear(new URL(request.url), schemaPath);
    return url.href === request.url ? request : new Request(url, request);
  },
};

const nan = (v: number | null) => v ?? Number.NaN;

export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly body: unknown,
  ) {
    super(`API answered ${status}`);
  }
}

/** A GET the typed client does not know yet (the station export's routes): the same address, token and refusals. */
async function raw(baseUrl: string, fetchImpl: typeof fetch | undefined, path: string, query: Record<string, string>) {
  // An empty base is the page's own origin; outside a page (the client's own tests) the base is a full address.
  const asked = new URL(`${baseUrl}${path}`, typeof window === "undefined" ? undefined : window.location.origin);
  for (const [k, v] of Object.entries(query)) asked.searchParams.set(k, v);
  const url = withFiscalYear(asked, path);
  const token = tokenProvider();
  const r = await (fetchImpl ?? fetch)(url, { headers: token ? { Authorization: `Bearer ${token}` } : {} });
  if (!r.ok) throw new ApiError(r.status, await r.json().catch(() => undefined));
  return r;
}

/** The API's one download-name rule (dt/api/app.py DOWNLOAD_NAME): a name outside it is never handed to `a.download`. */
const DOWNLOAD_NAME = /^[A-Za-z0-9][A-Za-z0-9._-]{0,119}\.(csv|geojson|parquet|zip)$/;

/** The name the data side gave a file (Content-Disposition) when it passes DOWNLOAD_NAME, or the fallback. */
export const nameOf = (r: Response, fallback: string) => {
  const named = /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(r.headers.get("content-disposition") ?? "")?.[1];
  try {
    const name = named ? decodeURIComponent(named) : "";
    return DOWNLOAD_NAME.test(name) ? name : fallback;
  } catch {
    return fallback; // a malformed escape (URIError)
  }
};

export function createApiData(baseUrl: string, fetchImpl?: typeof fetch): GridData {
  const client = createClient<paths>({
    baseUrl,
    fetch: fetchImpl,
    // The contract's `areas` is a comma-separated list.
    querySerializer: { array: { style: "form", explode: false } },
  });
  client.use(auth, fiscalYear);

  /** The body of a successful call; a refusal or a missing resource throws, unless it is the 404 that means "not for this audience". */
  async function need<T>(r: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T> {
    const { data, error, response } = await r;
    if (data === undefined) throw new ApiError(response.status, error);
    return data;
  }
  async function maybe<T>(r: Promise<{ data?: T; error?: unknown; response: Response }>): Promise<T | null> {
    const { data, error, response } = await r;
    if (response.status === 404) return null;
    if (data === undefined) throw new ApiError(response.status, error);
    return data;
  }
  const frame = (f: Schemas["Frame"]): Frame => ({ values: Float32Array.from(f.values, nan), cap: f.cap });

  return {
    getScenarioBaseCase: async () => await need(client.GET("/v1/scenarios/base-case", {})),
    // The generated body type requires the schema's `$defs`, a generator artifact (see ScenarioSpec); the spec is sent as it is.
    submitScenario: async (spec) =>
      await need(client.POST("/v1/scenarios/runs", { body: spec as Schemas["ScenarioSpec"] })),
    getScenarioRun: async (run_id) =>
      await need(client.GET("/v1/scenarios/runs/{run_id}", { params: { path: { run_id } } })),
    listScenarioRuns: async (page_token) =>
      await need(
        client.GET("/v1/scenarios/runs", { params: { query: page_token === undefined ? {} : { page_token } } }),
      ),
    renameScenarioRun: async (run_id, display_name) =>
      await need(client.PATCH("/v1/scenarios/runs/{run_id}", { params: { path: { run_id } }, body: { display_name } })),
    cancelScenarioRun: async (run_id) =>
      await need(client.POST("/v1/scenarios/runs/{run_id}:cancel", { params: { path: { run_id } } })),
    getScenarioKpis: async (run_id, cursor) =>
      await need(
        client.GET("/v1/scenarios/runs/{run_id}/kpis", {
          params: { path: { run_id }, query: cursor === undefined ? {} : { cursor } },
        }),
      ),
    getScenarioHourly: async (run_id, key) =>
      await need(
        client.GET("/v1/scenarios/runs/{run_id}/stations/{key}/hourly", { params: { path: { run_id, key } } }),
      ),
    getScenarioStations: async (run_id, order) =>
      await need(
        client.GET("/v1/scenarios/runs/{run_id}/stations", { params: { path: { run_id }, query: { order } } }),
      ),
    getCopy: async () => (await need(client.GET("/v1/copy", {}))) as Copy,
    getKeyNumbers: async () => (await need(client.GET("/v1/key-numbers", {}))).values,
    getRegisterSources: async () => {
      const r = await maybe(client.GET("/v1/register-sources", {}));
      return r ? (r.rows as RegisterSource[]) : null;
    },
    getHeadroomExport: async (kind, lang) =>
      await need(client.GET("/v1/headroom/export", { params: { query: { kind, lang } }, parseAs: "text" })),
    getSeriesExport: async (s, lang) =>
      await need(
        client.GET("/v1/export/series", {
          params: {
            query:
              s.scope === "station" ? { scope: "station", key: s.key, lang } : { scope: "area", area: s.area, lang },
          },
          parseAs: "text",
        }),
      ),
    getDatasets: async () => await need(client.GET("/v1/datasets", {})),
    getDatasetFile: async (id, format) => {
      const r = await raw(baseUrl, fetchImpl, "/v1/export/dataset", { dataset: id, format });
      return { blob: await r.blob(), filename: nameOf(r, `pgdt_${id}.${format}`) };
    },
    getStationExportCount: async (s) => {
      const r = await raw(baseUrl, fetchImpl, "/v1/export/stations/count", scopeQuery(s));
      return (await r.json()) as StationExportCount;
    },
    getStationExport: async (s, format, lang) => {
      const r = await raw(baseUrl, fetchImpl, "/v1/export/stations", { ...scopeQuery(s), format, lang });
      return { text: await r.text(), filename: nameOf(r, `pgdt_${s.scope}.${format}`) };
    },
    getScenarioExport: async (run_id, format, lang, compare, order) => {
      const r = await raw(baseUrl, fetchImpl, `/v1/scenarios/runs/${encodeURIComponent(run_id)}/export`, {
        format,
        lang,
        ...(compare === undefined ? {} : { compare }),
        ...(order === undefined ? {} : { order }),
      });
      const stem =
        compare !== undefined ? "pddt_whatif_compare" : order !== undefined ? "pddt_whatif_screening" : "pddt_whatif";
      return { text: await r.text(), filename: nameOf(r, `${stem}.${format}`) };
    },
    getScenarioRunHourlyExport: async (run_id, lang) => {
      const r = await raw(baseUrl, fetchImpl, `/v1/scenarios/runs/${encodeURIComponent(run_id)}/hourly/export`, {
        lang,
      });
      return { text: await r.text(), filename: nameOf(r, "pddt_whatif_hourly.csv") };
    },
    getBuild: async () => {
      const v = await need(client.GET("/v1/version", {}));
      return { estimateVersion: v.estimateVersion, builtAt: v.builtAt };
    },
    // One row per year: the newest build of each, its date, and the default. The build id and the estimate version are dropped, as a member is never shown them.
    getFiscalYears: async () => distinctYears((await need(client.GET("/v1/fiscal-years", {}))).fiscalYears),
    getBundle: async () => (await need(client.GET("/v1/bundle", {}))) as unknown as Bundle,
    // Net flow is the route's default, so the net-flow request is the one it has always been (same address, same cache entry); the other two name their variable.
    getFrame: async (hour, variable = "net") =>
      frame(
        await need(client.GET("/v1/frames", { params: { query: variable === "net" ? { hour } : { hour, variable } } })),
      ),
    getFrameRange: async (from, to) => frame(await need(client.GET("/v1/frames", { params: { query: { from, to } } }))),
    getYear: async (key): Promise<Year> => {
      const y = await need(client.GET("/v1/stations/{key}/series", { params: { path: { key } } }));
      return { net: Float32Array.from(y.net), gross: Float32Array.from(y.gross), pv: Float32Array.from(y.pv) };
    },
    getAggregate: async (scope: Scope, variable: Variable, window?: [number, number]) => {
      // A scope that holds no station answers 404 no-data. It is no series, never a zero one.
      const s = await maybe(
        client.GET("/v1/aggregate", {
          params: {
            query: {
              variable,
              areas: scope.areas,
              eligibleOnly: scope.eligibleOnly ?? false,
              ...(window ? { from: window[0], to: window[1] } : {}),
            },
          },
        }),
      );
      return s ? Float32Array.from(s.values) : null;
    },
    getServiceAreas: async (href) => {
      // The address is /v1/service-areas/{buildHash}: the hash is in the path, so a cached copy is valid for exactly the geometry it names.
      const buildHash = new URL(href, "http://x").pathname.split("/").pop() ?? "";
      const fc = await need(client.GET("/v1/service-areas/{buildHash}", { params: { path: { buildHash } } }));
      return fc as unknown as ServiceAreas;
    },
    getAreaFrame: async (hour, variable): Promise<AreaFrame> =>
      await need(client.GET("/v1/areas/frame", { params: { query: { hour, variable } } })),
    getStationStatistics: async (variable, stat, arg) => {
      // p goes with a percentile and x with the hours above a value, and the route refuses either one anywhere else.
      const extra = stat === "percentile" ? { p: arg } : stat === "hours_above" ? { x: arg } : {};
      const s = await need(client.GET("/v1/station-statistics", { params: { query: { variable, stat, ...extra } } }));
      return Float64Array.from(s.values, nan);
    },
    getHeadroomMap: async (kind): Promise<HeadroomMap | null> => {
      const m = await maybe(client.GET("/v1/headroom/map", { params: { query: { kind } } }));
      if (!m) return null;
      return {
        kind: m.kind,
        values: Float32Array.from(m.values, nan),
        // The full reasons are internal only; a member map carries the two member-safe ones.
        reasons: m.reasons,
        memberReasons: m.memberReasons,
        ...(m.longFeederLikely ? { longFeederLikely: m.longFeederLikely } : {}),
        ...(m.counts ? { counts: m.counts } : {}),
        scale: m.scale,
        runId: m.runId,
        asOf: m.asOf,
      };
    },
    getHeadroomSeries: async (key, kind) => {
      const s = await maybe(
        client.GET("/v1/stations/{key}/headroom/series", { params: { path: { key }, query: { kind } } }),
      );
      return s ? Float32Array.from(s.values) : null;
    },
    getHeadroom: async (key, kind): Promise<Headroom | null> => {
      const h = await maybe(client.GET("/v1/stations/{key}/headroom", { params: { path: { key }, query: { kind } } }));
      return h ? { ...h, duration: Float32Array.from(h.duration) } : null;
    },
  };
}
