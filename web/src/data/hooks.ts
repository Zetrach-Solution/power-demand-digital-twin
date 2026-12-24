import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { useCallback, useContext } from "react";
import { FiscalYearContext, servesDefaultYear } from "./fiscalYear";
import { gridData } from "./index";
import { outlineOf, placement, type Outline } from "@/lib/geo";
import { reachedShare } from "@/lib/reachedShare";
import { useGrid } from "@/state/store";
import {
  scenarioHourlyQuery,
  scenarioKpisQuery,
  scenarioRunQuery,
  scenarioRunsQuery,
  scenarioStationsQuery,
} from "./scenario";
import type { HeadroomKind, ScenarioScreenOrder, Scope, Variable } from "./types";

const FOREVER = { staleTime: Infinity, gcTime: Infinity } as const;

/**
 * The one keying rule for a route that takes `fy`: its query key ends with the year the request pins, so each year is its own cache entry and a switch reads the new year's. A request
 * that pins none (the API's default year) keeps its key as given, as outside the shell. Scenario keys never take it.
 */
export function useYearKey() {
  const fy = useContext(FiscalYearContext).requested;
  return useCallback(<K extends readonly unknown[]>(key: K) => (fy === null ? key : [...key, { fy }]), [fy]);
}

/** True while the served year is the API's default year, the only one a route without `fy` answers (`servesDefaultYear`). */
export const useServesDefaultYear = () => servesDefaultYear(useContext(FiscalYearContext));

/** The fiscal years a request may pin (GET /v1/fiscal-years). A refusal or a missing route is an error, and the shell then shows the bundle's year as text. */
export const useFiscalYears = () =>
  useQuery({ queryKey: ["fiscal-years"], queryFn: () => gridData.getFiscalYears(), retry: false, ...FOREVER });

/** The bundle. Its fiscal year goes into the store before the bundle is handed to any screen, so every hour axis reads the served year. */
export const useBundle = () =>
  useQuery({
    queryKey: useYearKey()(["bundle"]),
    queryFn: async () => {
      const bundle = await gridData.getBundle();
      useGrid.getState().setYear(bundle.year);
      return bundle;
    },
    ...FOREVER,
  });
/**
 * The build date, for a member's "built {built}", and the release tag, which only an internal surface may show. The date is the selected fiscal year's row's, where the list is known:
 * /v1/version takes no `fy` and describes the latest build.
 */
export function useBuild() {
  const row = useContext(FiscalYearContext).row;
  const builtAt = row?.builtAt;
  const select = useCallback(
    (b: { estimateVersion?: string; builtAt: string }) => (builtAt ? { ...b, builtAt } : b),
    [builtAt],
  );
  return useQuery({ queryKey: ["build"], queryFn: () => gridData.getBuild(), select, ...FOREVER });
}
export const useServiceAreas = (href: string | undefined) =>
  useQuery({
    queryKey: useYearKey()(["service-areas", href]),
    queryFn: () => gridData.getServiceAreas(href!),
    enabled: href !== undefined,
    ...FOREVER,
  });
/** How the map shows the unit: "polygon", "point" (no polygon: nothing drawn, a ring at its location only while selected) or "none" (nothing drawn). Null until the geometry has loaded. */
export function useOutline(unitKey: string | null): Outline | null {
  const bundle = useBundle();
  const geometry = useServiceAreas(bundle.data?.serviceAreasHref);
  if (!unitKey || !bundle.data || !geometry.data) return null;
  const i = bundle.data.units.findIndex((u) => u.key === unitKey);
  return i < 0 ? null : outlineOf(i, placement(bundle.data.units, geometry.data));
}
export const useAreaFrame = (hour: number, variable: Variable) =>
  useQuery({
    queryKey: useYearKey()(["area-frame", hour, variable]),
    queryFn: () => gridData.getAreaFrame(hour, variable),
    staleTime: Infinity,
    placeholderData: (previous) => previous,
  });
/**
 * The key numbers: the published year's whatever year is selected (CLAUDE.md discipline 2). GET /v1/key-numbers is sent no `fy` (it is not in `FY_PATHS`), so the key carries no
 * year.
 */
export const useKeyNumbers = () =>
  useQuery({ queryKey: ["key-numbers"], queryFn: () => gridData.getKeyNumbers(), ...FOREVER });
/**
 * The register's sources: rows only where the build serves them to this caller; a refusal or a missing route is no rows, so the tab is not drawn. GET /v1/register-sources takes no
 * `fy` (it is not in `FY_PATHS`), so the key carries no year.
 */
export const useRegisterSources = () =>
  useQuery({
    queryKey: ["sources-and-terms"],
    queryFn: () => gridData.getRegisterSources().catch(() => null),
    ...FOREVER,
  });
export const useReachedShare = () => reachedShare(useKeyNumbers().data);
/**
 * The datasets whose files are ready (GET /v1/datasets). Asked again on each visit: a dataset whose files the server is still building joins the list once they are ready.
 * GET /v1/datasets takes no `fy` (it is not in `FY_PATHS`; /v1/files, which does, is not read by the web), so one catalogue serves every year and the key carries no year.
 */
export const useDatasets = () =>
  useQuery({ queryKey: ["datasets"], queryFn: () => gridData.getDatasets(), retry: false, staleTime: 60_000 });
export const useFrame = (hour: number) =>
  useQuery({
    queryKey: useYearKey()(["frame", hour]),
    queryFn: () => gridData.getFrame(hour),
    staleTime: Infinity,
    placeholderData: (previous) => previous,
  });
export const useYear = (unitKey: string | null) =>
  useQuery({
    queryKey: useYearKey()(["year", unitKey]),
    queryFn: () => gridData.getYear(unitKey!),
    enabled: unitKey !== null,
    ...FOREVER,
  });
export const useAggregate = (scope: Scope, variable: Variable) =>
  useQuery({
    queryKey: useYearKey()(["aggregate", [...scope.areas].sort(), variable]),
    // Aggregates cover the eligible set only; the data side decides who is in it.
    queryFn: () => gridData.getAggregate({ ...scope, eligibleOnly: true }, variable),
    // A withheld aggregate (null) is no data: the chart shows nothing for it, never zeros.
    select: (v) => v ?? undefined,
    ...FOREVER,
  });
export const useStationSeries = (unitKey: string | null) => useYear(unitKey);

export const useHeadroomMap = (kind: HeadroomKind) =>
  useQuery({
    queryKey: useYearKey()(["headroom-map", kind]),
    queryFn: () => gridData.getHeadroomMap(kind),
    ...FOREVER,
  });
export const useHeadroom = (unitKey: string | null, kind: HeadroomKind) =>
  useQuery({
    queryKey: useYearKey()(["headroom", unitKey, kind]),
    queryFn: () => gridData.getHeadroom(unitKey!, kind),
    enabled: unitKey !== null,
    ...FOREVER,
  });
/** A scenario run's status, polled until it is terminal (`scenarioRunQuery`), and on `succeeded` every KPI row of the run. */
export function useScenarioRun(runId: string | null) {
  const run = useQuery(scenarioRunQuery(gridData, runId));
  const kpis = useQuery(scenarioKpisQuery(gridData, runId, run.data?.status === "succeeded"));
  return { run, kpis };
}
/** A succeeded run's hourly delta at one station (`scenarioHourlyQuery`). */
export const useScenarioHourly = (runId: string | null, key: string | null, succeeded: boolean) =>
  useQuery(scenarioHourlyQuery(gridData, runId, key, succeeded));
/** A multi-site screening's stations in the API's order (`scenarioStationsQuery`, #1940). */
export const useScenarioStations = (runId: string | null, order: ScenarioScreenOrder, on: boolean) =>
  useQuery(scenarioStationsQuery(gridData, runId, order, on));
/** The member's own scenario runs, newest first, a page at a time (`scenarioRunsQuery`). */
export const useMyScenarioRuns = () => useInfiniteQuery(scenarioRunsQuery(gridData));
export const useHeadroomSeries = (unitKey: string | null, kind: HeadroomKind) =>
  useQuery({
    queryKey: useYearKey()(["headroom-series", unitKey, kind]),
    queryFn: () => gridData.getHeadroomSeries(unitKey!, kind),
    enabled: unitKey !== null,
    ...FOREVER,
  });
