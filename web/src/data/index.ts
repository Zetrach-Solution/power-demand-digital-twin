import { ApiError, createApiData } from "./api";
import { createFixtureData, FIXTURE_EARLIER_BUILD } from "./fixture";
import { requestedYear } from "./fiscalYear";
import type { Audience, Copy, GridData } from "./types";

/**
 * The one place that chooses the data implementation. Today: synthetic fixtures. After decision 0033: the client generated from the API's
 * OpenAPI document (openapi-typescript and openapi-fetch). Nothing else in the application changes.
 *
 * The audience is a property of the data the API serves, never a switch in the UI. The fixture needs a way to play both audiences, so a development
 * build (never a production build) reads ?audience= from the address.
 */
const audience: Audience =
  import.meta.env.DEV && new URLSearchParams(window.location.search).get("audience") === "internal"
    ? "internal"
    : "member";

// VITE_API_URL names the publication API (the gateway on 127.0.0.1; empty means the page's own origin). Unset, the synthetic fixtures are served.
const apiUrl = import.meta.env.VITE_API_URL as string | undefined;

const openingAgreed = import.meta.env.DEV && new URLSearchParams(window.location.search).get("opening") === "agreed";

// A development build can play a newer build sealed since the runs kept were screened: ?scenarioBase=refreshed marks every run stored before the page load as
// screened on an earlier build (#1742).
const baseRefreshed =
  import.meta.env.DEV && new URLSearchParams(window.location.search).get("scenarioBase") === "refreshed";

// The fixture keeps its scenario runs in the tab's sessionStorage, so a reload finds them again as the database keeps them (#1478).
const latest: GridData =
  apiUrl !== undefined
    ? createApiData(apiUrl)
    : createFixtureData(audience, openingAgreed, window.sessionStorage, baseRefreshed);

// A development build can play two sealed fiscal years, to see the fiscal-year selector: ?fiscalYears=two serves an FY2022 build beside the latest one, which stays the default. A call
// whose route takes `fy` (fiscalYear.ts FY_PATHS) is answered by the pinned year's build; every other call, the scenarios' among them, by the latest.
const twoYears =
  apiUrl === undefined &&
  import.meta.env.DEV &&
  new URLSearchParams(window.location.search).get("fiscalYears") === "two";
const earlier = twoYears ? createFixtureData(audience, openingAgreed, undefined, false, FIXTURE_EARLIER_BUILD) : null;
const YEAR_SCOPED = [
  "getBundle",
  "getFrame",
  "getFrameRange",
  "getYear",
  "getAggregate",
  "getServiceAreas",
  "getAreaFrame",
  "getHeadroomMap",
  "getHeadroomExport",
  "getHeadroomSeries",
  "getHeadroom",
  "getCopy",
] as const satisfies readonly (keyof GridData)[];
const base: GridData = earlier
  ? {
      ...latest,
      ...(Object.fromEntries(
        YEAR_SCOPED.map((m) => [
          m,
          (...args: unknown[]) =>
            (
              (requestedYear() === FIXTURE_EARLIER_BUILD.year.fiscalYear ? earlier : latest)[m] as (
                ...a: unknown[]
              ) => unknown
            )(...args),
        ]),
      ) as Partial<GridData>),
      getFiscalYears: async () => [
        ...(await latest.getFiscalYears()),
        ...(await earlier.getFiscalYears()).map((y) => ({ ...y, default: false })),
      ],
    }
  : latest;

// A development build can play the series export's refusals, to see each state the page words: ?seriesExport=503, 413, 403, 500, 500-once (a failure that the retry clears), or slow (a file that takes a moment).
const playedRefusal = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("seriesExport") : null;
const REFUSALS: Record<string, [number, object]> = {
  "503": [503, { code: "not-available", message: "x" }],
  "413": [413, { code: "too-large", message: "x", limit: 40 }],
  "403": [403, { code: "refused", message: "x", refusedBy: "audience" }],
  "500": [500, { code: "error", message: "x" }],
  "500-once": [500, { code: "error", message: "x" }],
};
let refusedOnce = false;
const seriesData: GridData =
  playedRefusal === "slow"
    ? {
        ...base,
        getSeriesExport: async (scope, lang) => {
          await new Promise((done) => setTimeout(done, 1500));
          return base.getSeriesExport(scope, lang);
        },
      }
    : playedRefusal && REFUSALS[playedRefusal]
      ? {
          ...base,
          getSeriesExport: async (scope, lang) => {
            if (playedRefusal !== "500-once" || !refusedOnce) {
              refusedOnce = true;
              const [status, body] = REFUSALS[playedRefusal]!;
              throw new ApiError(status, body);
            }
            return base.getSeriesExport(scope, lang);
          },
        }
      : base;

// A development build can play the station export's states: ?stationExport=503 (not switched on), 500, 500-once (a failure the retry clears), 409-once (a stale build the page reloads
// and retries once), 413 (over the limit, whatever the scope), 413-on-press (the count fits and the file request is answered 413) or slow (a file that takes a moment).
const playedExport = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("stationExport") : null;
let exportRefusedOnce = false;
let countRefusedOnce = false;
const exportData: GridData = playedExport
  ? {
      ...seriesData,
      getStationExportCount: async (scope) => {
        const w = window as unknown as { __stationCountCalls?: number };
        w.__stationCountCalls = (w.__stationCountCalls ?? 0) + 1;
        if (playedExport === "503") throw new ApiError(503, { code: "not-available", message: "x" });
        if (playedExport === "count-500-once" && !countRefusedOnce) {
          countRefusedOnce = true;
          throw new ApiError(500, { code: "error", message: "x" });
        }
        const c = await seriesData.getStationExportCount(scope);
        return playedExport === "413" ? { ...c, limit: 40, fits: false } : c;
      },
      // A small series limit in the bundle (series-limit), and a count of the series requests the page makes, so a test can see that none is made over it.
      getBundle: async () => {
        const b = await seriesData.getBundle();
        if (playedExport === "series-limit") return { ...b, exportLimits: { ...b.exportLimits!, series: 10 } };
        if (playedExport === "limits-missing")
          return { ...b, exportLimits: undefined, seriesExportableByArea: undefined };
        if (playedExport === "limits-off") return { ...b, exportLimits: { series: null, list: null } };
        return b;
      },
      getSeriesExport: async (scope, lang) => {
        const w = window as unknown as { __seriesExportCalls?: number };
        w.__seriesExportCalls = (w.__seriesExportCalls ?? 0) + 1;
        if (playedExport === "413-on-press") throw new ApiError(413, { code: "too-large", message: "x", limit: 40 });
        return seriesData.getSeriesExport(scope, lang);
      },
      getStationExport: async (scope, format, lang) => {
        if (playedExport === "slow") await new Promise((done) => setTimeout(done, 1500));
        if (playedExport === "503") throw new ApiError(503, { code: "not-available", message: "x" });
        if (playedExport === "413" || playedExport === "413-on-press")
          throw new ApiError(413, { code: "too-large", message: "x", limit: 40 });
        if (playedExport === "500") throw new ApiError(500, { code: "error", message: "x" });
        if (!exportRefusedOnce && (playedExport === "500-once" || playedExport === "409-once")) {
          exportRefusedOnce = true;
          throw playedExport === "500-once"
            ? new ApiError(500, { code: "error", message: "x" })
            : new ApiError(409, { code: "stale-build", message: "x" });
        }
        return seriesData.getStationExport(scope, format, lang);
      },
    }
  : seriesData;

// A development build can play the headroom map's file refusing the click: ?headroomExport=403 (refused for the audience), 503 (not switched on), 500 (a failure) or slow.
const playedMapFile = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("headroomExport") : null;
const mapFileData: GridData = playedMapFile
  ? {
      ...exportData,
      getHeadroomExport: async (kind, lang) => {
        if (playedMapFile === "slow") await new Promise((done) => setTimeout(done, 1500));
        else if (playedMapFile === "403") throw new ApiError(403, { code: "refused", message: "x" });
        else if (playedMapFile === "503") throw new ApiError(503, { code: "not-available", message: "x" });
        else if (playedMapFile === "500") throw new ApiError(500, { code: "error", message: "x" });
        return exportData.getHeadroomExport(kind, lang);
      },
    }
  : exportData;

// A development build can play a What-if submit refused: ?scenarioSubmit=429-after-first answers a page load's first submit and refuses every later one for the organisation's quota.
const playedSubmit = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("scenarioSubmit") : null;
let submits = 0;
const submitData: GridData =
  playedSubmit === "429-after-first"
    ? {
        ...mapFileData,
        submitScenario: async (spec) => {
          if (submits++ > 0) throw new ApiError(429, { code: "quota", message: "x" });
          return mapFileData.submitScenario(spec);
        },
      }
    : mapFileData;

// A development build can play a station's headroom call failing or held: ?stationHeadroom=500 (every call fails), 500-once (the tab's first page load fails, the query's retry with it,
// and a reload is answered: the tab's sessionStorage remembers the load that failed) or slow (each call waits 1.5 s).
const playedHeadroom = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("stationHeadroom") : null;
const ONCE_KEY = "pgdt-played-stationHeadroom-once";
const headroomFailsHere =
  playedHeadroom === "500" || (playedHeadroom === "500-once" && window.sessionStorage.getItem(ONCE_KEY) === null);
if (playedHeadroom === "500-once") window.sessionStorage.setItem(ONCE_KEY, "played");
const headroomData: GridData = playedHeadroom
  ? {
      ...submitData,
      getHeadroom: async (unitKey, kind) => {
        if (playedHeadroom === "slow") await new Promise((done) => setTimeout(done, 1500));
        if (headroomFailsHere) throw new ApiError(500, { code: "error", message: "x" });
        return submitData.getHeadroom(unitKey, kind);
      },
    }
  : submitData;

// A development build can play a station's year call failing or held, the KPI strip's figures: ?stationYear=500 (every call fails), 500-once (the tab's first page load fails, the
// query's retry with it, and a reload is answered) or slow (each call is held until the page calls window.__releaseStationYear(), so a test sees the wait whatever the map's arrival takes).
const playedYear = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("stationYear") : null;
const YEAR_ONCE_KEY = "pgdt-played-stationYear-once";
const yearFailsHere =
  playedYear === "500" || (playedYear === "500-once" && window.sessionStorage.getItem(YEAR_ONCE_KEY) === null);
if (playedYear === "500-once") window.sessionStorage.setItem(YEAR_ONCE_KEY, "played");
const yearReleased =
  playedYear === "slow"
    ? new Promise<void>(
        (done) => ((window as unknown as { __releaseStationYear: () => void }).__releaseStationYear = done),
      )
    : null;
const yearData: GridData = playedYear
  ? {
      ...headroomData,
      getYear: async (unitKey) => {
        await yearReleased;
        if (yearFailsHere) throw new ApiError(500, { code: "error", message: "x" });
        return headroomData.getYear(unitKey);
      },
    }
  : headroomData;

// A development build can play the headroom map's call failing or held, the headroom strip's figures and the Headroom tab's national face: ?headroomMap=500 (every call fails), 500-once
// (the tab's first page load fails, the query's retry with it, and a reload is answered) or slow (each call is held until the page calls window.__releaseHeadroomMap()).
const playedMap = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("headroomMap") : null;
const MAP_ONCE_KEY = "pgdt-played-headroomMap-once";
const mapFailsHere =
  playedMap === "500" || (playedMap === "500-once" && window.sessionStorage.getItem(MAP_ONCE_KEY) === null);
if (playedMap === "500-once") window.sessionStorage.setItem(MAP_ONCE_KEY, "played");
const mapReleased =
  playedMap === "slow"
    ? new Promise<void>(
        (done) => ((window as unknown as { __releaseHeadroomMap: () => void }).__releaseHeadroomMap = done),
      )
    : null;
const headroomMapData: GridData = playedMap
  ? {
      ...yearData,
      getHeadroomMap: async (kind) => {
        await mapReleased;
        if (mapFailsHere) throw new ApiError(500, { code: "error", message: "x" });
        return yearData.getHeadroomMap(kind);
      },
    }
  : yearData;

// A development build can play a run's screened stations failing or held, What-if's "Substations screened": ?scenarioStations=500 (every call fails) or slow (each call waits on its
// own promise; window.__releaseScenarioStations() releases every call pending at that moment and says how many, so a test can hold a second call, a new order, after the first).
const playedStations = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("scenarioStations") : null;
const heldStations: (() => void)[] = [];
if (playedStations === "slow")
  (window as unknown as { __releaseScenarioStations: () => number }).__releaseScenarioStations = () =>
    heldStations.splice(0).map((done) => done()).length;
const stationsData: GridData = playedStations
  ? {
      ...headroomMapData,
      getScenarioStations: async (runId, order) => {
        if (playedStations === "slow") await new Promise<void>((done) => heldStations.push(done));
        if (playedStations === "500") throw new ApiError(500, { code: "error", message: "x" });
        return headroomMapData.getScenarioStations(runId, order);
      },
    }
  : headroomMapData;

// A development build can play a caller the register-sources route gives no rows (?registerSources=none), to see that no tab, chip or pointer is drawn for it.
const registerData: GridData =
  import.meta.env.DEV && new URLSearchParams(window.location.search).get("registerSources") === "none"
    ? { ...stationsData, getRegisterSources: async () => [] }
    : stationsData;

// A development build can play the screen's values being absent, to see that the tag says so in place of a count and the map is left as it is: ?screenValues=refused (the station
// statistics route refuses), none (it answers with no value for any station) or no-frame (the run serves no PV or total-demand frame).
const playedScreen = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("screenValues") : null;
const screenData: GridData =
  playedScreen === "refused"
    ? {
        ...registerData,
        getStationStatistics: async () => {
          throw new ApiError(503, { code: "not-available", message: "x" });
        },
      }
    : playedScreen === "none"
      ? {
          ...registerData,
          getStationStatistics: async (variable, stat, arg) =>
            (await registerData.getStationStatistics(variable, stat, arg)).map(() => Number.NaN),
        }
      : playedScreen === "no-frame"
        ? {
            ...registerData,
            getFrame: async (hour, variable) => {
              if (variable === "pv" || variable === "demand")
                throw new ApiError(404, { code: "not-found", message: "x" });
              return registerData.getFrame(hour, variable);
            },
          }
        : registerData;

// A development build can play the dataset catalogue's states, to see that the Data page draws what the route lists and nothing else: ?datasets=extra (one more dataset, in a group the
// fixture has none of), less (one dataset fewer), empty (no dataset ready), refused (the route answers 503), download-500 (a file request that fails), slow (the list, and then a file,
// each taking a moment) or zip (each hourly dataset's CSV file packed as a ZIP of a CSV per area, as the route packs it; the fixture's own files are single CSVs).
const playedDatasets = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("datasets") : null;
const datasetData: GridData = playedDatasets
  ? {
      ...screenData,
      getDatasets: async () => {
        if (playedDatasets === "refused") throw new ApiError(503, { code: "not-available", message: "x" });
        if (playedDatasets === "slow") await new Promise((done) => setTimeout(done, 1500));
        const c = await screenData.getDatasets();
        if (playedDatasets === "empty") return { ...c, datasets: [] };
        if (playedDatasets === "less") return { ...c, datasets: c.datasets.filter((d) => d.id !== "estimated_pv") };
        if (playedDatasets === "zip")
          return {
            ...c,
            datasets: c.datasets.map((d) =>
              d.grain === "station_hour"
                ? { ...d, files: d.files.map((f) => (f.format === "csv" ? { ...f, packaging: "zip" as const } : f)) }
                : d,
            ),
          };
        if (playedDatasets === "extra") {
          const register = c.datasets.find((d) => d.id === "station_register")!;
          return { ...c, datasets: [...c.datasets, { ...register, id: "fixture_extra", group: "mesh" as const }] };
        }
        return c;
      },
      getDatasetFile: async (id, format) => {
        if (playedDatasets === "download-500") throw new ApiError(500, { code: "error", message: "x" });
        if (playedDatasets === "slow") await new Promise((done) => setTimeout(done, 1500));
        return screenData.getDatasetFile(id === "fixture_extra" ? "station_register" : id, format);
      },
    }
  : screenData;

// A development build can play a partial copy, the state of a preview whose copy was loaded before the newest rows: ?copyWithout=<row key prefix>|<row key prefix> leaves out every row whose key starts with one of them,
// in every namespace and language, so a test can see that what the page draws does not depend on a row being served.
const droppedCopy = import.meta.env.DEV
  ? (new URLSearchParams(window.location.search).get("copyWithout") ?? "").split("|").filter(Boolean)
  : [];
const copyData: GridData =
  droppedCopy.length > 0
    ? {
        ...datasetData,
        getCopy: async () => {
          const copy = await datasetData.getCopy();
          return Object.fromEntries(
            Object.entries(copy).map(([ns, langs]) => [
              ns,
              Object.fromEntries(
                Object.entries(langs).map(([lang, rows]) => [
                  lang,
                  Object.fromEntries(Object.entries(rows).filter(([k]) => !droppedCopy.some((d) => k.startsWith(d)))),
                ]),
              ),
            ]),
          ) as Copy;
        },
      }
    : datasetData;

// A development build can play the bundle, the map's first load, held or failing, to see the slow-start line and its Retry: ?bundle=stall (no call answers), stall-once (the first call is
// never answered and later calls are) or 500 (every call fails). The calls are counted in window.__bundleCalls, so a test can see that Retry asks again.
// ?bundle=shared-names renames the units of Town C1 (area C) and Town A2 (area A) to Town A1, each keeping its own code: one name for three towns, in two areas and twice in one.
const playedBundle = import.meta.env.DEV ? new URLSearchParams(window.location.search).get("bundle") : null;
const SHARED_NAME = new Set(["Town C1", "Town A2"]);
const namesData: GridData =
  playedBundle === "shared-names"
    ? {
        ...copyData,
        getBundle: async () => {
          const b = await copyData.getBundle();
          const units = b.units.map((u) =>
            u.municipality && SHARED_NAME.has(u.municipality) ? { ...u, municipality: "Town A1" } : u,
          );
          return { ...b, units };
        },
      }
    : copyData;
export const gridData: GridData =
  playedBundle === "stall" || playedBundle === "stall-once" || playedBundle === "500"
    ? {
        ...copyData,
        getBundle: async () => {
          const w = window as unknown as { __bundleCalls?: number };
          const call = (w.__bundleCalls = (w.__bundleCalls ?? 0) + 1);
          if (playedBundle === "500") throw new ApiError(500, { code: "error", message: "x" });
          if (playedBundle === "stall" || call === 1) return new Promise<never>(() => undefined);
          return copyData.getBundle();
        },
      }
    : namesData;
