import { infiniteQueryOptions, queryOptions } from "@tanstack/react-query";
import { ApiError } from "./api";
import type { GridData, ScenarioKpiRow, ScenarioRun, ScenarioRunPage, ScenarioScreenOrder } from "./types";

// The client half of the scenario routes' Async Request-Reply: poll the run's status route until a terminal status, then read its KPIs page by page.
// The member's own runs are listed page by page, so a run is found again without its address. Nothing here calls any other route.

const FIRST_POLL_MS = 2_000;
const LAST_POLL_MS = 15_000;

/** The wait before the next poll after `polls` answers: 2 s, doubling, capped at 15 s. */
export const pollDelay = (polls: number) => Math.min(FIRST_POLL_MS * 2 ** Math.max(0, polls - 1), LAST_POLL_MS);

/** The key of the member's own runs (`scenarioRunsQuery`). */
export const SCENARIO_RUNS = ["scenario-runs"] as const;

/** A run that changes no more: succeeded, failed, or cancelled by its member (#2189). Polling stops at it. */
export const isTerminal = (status: ScenarioRun["status"] | undefined) =>
  status === "succeeded" || status === "failed" || status === "cancelled";

/** Whether the member may still cancel the run (#2189): it is queued or running. */
export const isCancellable = (status: ScenarioRun["status"] | undefined) => status === "queued" || status === "running";

/** Whether a run on any loaded page of the member's list is still queued or running. */
export const anyInFlight = (pages: readonly ScenarioRunPage[] | undefined) =>
  pages?.some((p) => p.runs.some((r) => !isTerminal(r.status))) ?? false;

/** 409 not_ready: the KPIs are not served yet, which is a state to wait through and not a failure. */
const notReady = (e: unknown) => e instanceof ApiError && e.status === 409;
/** The hourly routes' 404 `not_served`: the run holds more stations than its hours are served for. */
export const notServed = (e: unknown) =>
  e instanceof ApiError && e.status === 404 && (e.body as { code?: unknown } | undefined)?.code === "not_served";
/** A refusal (403, 404, 422, 429) does not change by asking again; a 503 or a network failure may. */
const retryable = (n: number, e: unknown) => n < 3 && !(e instanceof ApiError && e.status < 500);

/** Every KPI row of a run, following `next` until it is null; null while the route answers 409 not_ready. */
export async function allKpis(data: GridData, runId: string): Promise<ScenarioKpiRow[] | null> {
  const rows: ScenarioKpiRow[] = [];
  let cursor: string | undefined;
  do {
    try {
      const page = await data.getScenarioKpis(runId, cursor);
      rows.push(...page.rows);
      cursor = page.next ?? undefined;
    } catch (e) {
      if (notReady(e)) return null;
      throw e;
    }
  } while (cursor !== undefined);
  return rows;
}

/** The key of one run's status (`scenarioRunQuery`), so a saved rename can replace the run in place. */
export const scenarioRunKey = (runId: string | null) => ["scenario-run", runId] as const;

export const scenarioRunQuery = (data: GridData, runId: string | null) =>
  queryOptions({
    queryKey: scenarioRunKey(runId),
    // The member's list carries each run's status, and a run is ticked for a comparison only once it has succeeded: when a poll sees the run reach a terminal
    // status, the list is read again (#1537).
    queryFn: async ({ client, queryKey }) => {
      const before = client.getQueryData<ScenarioRun>(queryKey)?.status;
      const run = await data.getScenarioRun(runId!);
      if (before !== undefined && !isTerminal(before) && isTerminal(run.status))
        void client.invalidateQueries({ queryKey: SCENARIO_RUNS });
      return run;
    },
    enabled: runId !== null,
    retry: retryable,
    refetchInterval: (q) => (isTerminal(q.state.data?.status) ? false : pollDelay(q.state.dataUpdateCount)),
  });

/**
 * The member's own runs, newest first, page by page through `next_page_token` (#1478). While a run on any loaded page is queued or running, the list is read
 * again every 15 s, so a run left at another substation shows its terminal status without a reload; once none is, it stops. A hidden tab does not poll.
 * A submit, and the run on screen reaching a terminal status (#1537), still read it again at once.
 */
export const scenarioRunsQuery = (data: GridData) =>
  infiniteQueryOptions({
    queryKey: SCENARIO_RUNS,
    queryFn: ({ pageParam }) => data.listScenarioRuns(pageParam),
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last) => last.next_page_token ?? undefined,
    retry: retryable,
    refetchInterval: (q) => (anyInFlight(q.state.data?.pages) ? LAST_POLL_MS : false),
  });

/** A succeeded run's hourly delta at one station (#1564), read once: a 404, a 404 not_served or a 409 is the answer, not a failure to retry. */
export const scenarioHourlyQuery = (data: GridData, runId: string | null, key: string | null, succeeded: boolean) =>
  queryOptions({
    queryKey: ["scenario-hourly", runId, key],
    queryFn: () => data.getScenarioHourly(runId!, key!),
    enabled: runId !== null && key !== null && succeeded,
    retry: retryable,
    staleTime: Infinity,
  });

/** A succeeded run's stations in the API's order by `order` (#1940), read once per order: the region shows them as served, never sorted. */
export const scenarioStationsQuery = (data: GridData, runId: string | null, order: ScenarioScreenOrder, on: boolean) =>
  queryOptions({
    queryKey: ["scenario-stations", runId, order],
    queryFn: () => data.getScenarioStations(runId!, order),
    enabled: runId !== null && on,
    retry: retryable,
    staleTime: Infinity,
  });

export const scenarioKpisQuery = (data: GridData, runId: string | null, succeeded: boolean) =>
  queryOptions({
    queryKey: ["scenario-kpis", runId],
    queryFn: () => allKpis(data, runId!),
    enabled: runId !== null && succeeded,
    retry: retryable,
    staleTime: Infinity,
    // A 409 after the status said succeeded keeps polling, on the same back-off.
    refetchInterval: (q) => (q.state.data === null ? pollDelay(q.state.dataUpdateCount) : false),
  });
