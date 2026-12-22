/** The four states of a station's headroom card. Only a settled `null` (the API's 404) is "no value"; a call still running or one that failed is never shown as one. */
export type HeadroomCardState = "pending" | "error" | "none" | "value";

/**
 * The card's state from its headroom query (TanStack Query's result: `data`, `isError`). Data that has arrived wins: a later failed refetch keeps what was shown, as
 * TanStack Query keeps `data` across a refetch error. With no data yet, a failure is an error and anything else is still pending.
 */
export function headroomCardState(q: { data: unknown; isError: boolean }): HeadroomCardState {
  if (q.data !== undefined) return q.data === null ? "none" : "value";
  return q.isError ? "error" : "pending";
}
