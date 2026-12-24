/**
 * The four states of a region that reads one query: the headroom card, the KPI strip. Only a settled `null` (the API's 404) is "no value"; a call still running or one that failed is never
 * shown as one.
 */
export type QueryState = "pending" | "error" | "none" | "value";

/**
 * The state from a query (TanStack Query's result: `data`, `isError`). Data that has arrived wins: a later failed refetch keeps what was shown, as TanStack Query keeps `data` across a
 * refetch error. With no data yet, a failure is an error and anything else is still pending.
 */
export function queryState(q: { data: unknown; isError: boolean }): QueryState {
  if (q.data !== undefined) return q.data === null ? "none" : "value";
  return q.isError ? "error" : "pending";
}
