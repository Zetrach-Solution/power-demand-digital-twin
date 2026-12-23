import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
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
import type { HeadroomKind, ScenarioScreenKpi, Scope, Variable } from "./types";

const FOREVER = { staleTime: Infinity, gcTime: Infinity } as const;

/** The bundle. Its fiscal year goes into the store before the bundle is handed to any screen, so every hour axis reads the served year. */
export const useBundle = () =>
  useQuery({
    queryKey: ["bundle"],
    queryFn: async () => {
      const bundle = await gridData.getBundle();
      useGrid.getState().setYear(bundle.year);
      return bundle;
    },
    ...FOREVER,
  });
/** The build date, for a member's "built {built}", and the release tag, which only an internal surface may show. */
export const useBuild = () => useQuery({ queryKey: ["build"], queryFn: () => gridData.getBuild(), ...FOREVER });
export const useServiceAreas = (href: string | undefined) =>
  useQuery({
    queryKey: ["service-areas", href],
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
    queryKey: ["area-frame", hour, variable],
    queryFn: () => gridData.getAreaFrame(hour, variable),
    staleTime: Infinity,
    placeholderData: (previous) => previous,
  });
export const useKeyNumbers = () =>
  useQuery({ queryKey: ["key-numbers"], queryFn: () => gridData.getKeyNumbers(), ...FOREVER });
/** The register's sources: rows only where the build serves them to this caller; a refusal or a missing route is no rows, so the tab is not drawn. */
export const useRegisterSources = () =>
  useQuery({
    queryKey: ["sources-and-terms"],
    queryFn: () => gridData.getRegisterSources().catch(() => null),
    ...FOREVER,
  });
export const useReachedShare = () => reachedShare(useKeyNumbers().data);
/** The datasets whose files are ready (GET /v1/datasets). Asked again on each visit: a dataset whose files the server is still building joins the list once they are ready. */
export const useDatasets = () =>
  useQuery({ queryKey: ["datasets"], queryFn: () => gridData.getDatasets(), retry: false, staleTime: 60_000 });
export const useFrame = (hour: number) =>
  useQuery({
    queryKey: ["frame", hour],
    queryFn: () => gridData.getFrame(hour),
    staleTime: Infinity,
    placeholderData: (previous) => previous,
  });
export const useYear = (unitKey: string | null) =>
  useQuery({
    queryKey: ["year", unitKey],
    queryFn: () => gridData.getYear(unitKey!),
    enabled: unitKey !== null,
    ...FOREVER,
  });
export const useAggregate = (scope: Scope, variable: Variable) =>
  useQuery({
    queryKey: ["aggregate", [...scope.areas].sort(), variable],
    // Aggregates cover the eligible set only; the data side decides who is in it.
    queryFn: () => gridData.getAggregate({ ...scope, eligibleOnly: true }, variable),
    // A withheld aggregate (null) is no data: the chart shows nothing for it, never zeros.
    select: (v) => v ?? undefined,
    ...FOREVER,
  });
export const useStationSeries = (unitKey: string | null) => useYear(unitKey);

export const useHeadroomMap = (kind: HeadroomKind) =>
  useQuery({ queryKey: ["headroom-map", kind], queryFn: () => gridData.getHeadroomMap(kind), ...FOREVER });
export const useHeadroom = (unitKey: string | null, kind: HeadroomKind) =>
  useQuery({
    queryKey: ["headroom", unitKey, kind],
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
export const useScenarioStations = (runId: string | null, order: ScenarioScreenKpi, on: boolean) =>
  useQuery(scenarioStationsQuery(gridData, runId, order, on));
/** The member's own scenario runs, newest first, a page at a time (`scenarioRunsQuery`). */
export const useMyScenarioRuns = () => useInfiniteQuery(scenarioRunsQuery(gridData));
export const useHeadroomSeries = (unitKey: string | null, kind: HeadroomKind) =>
  useQuery({
    queryKey: ["headroom-series", unitKey, kind],
    queryFn: () => gridData.getHeadroomSeries(unitKey!, kind),
    enabled: unitKey !== null,
    ...FOREVER,
  });
