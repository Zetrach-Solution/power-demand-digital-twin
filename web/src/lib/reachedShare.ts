/**
 * The share of the served fiscal year's hours the headroom value is reached in, as a percent. It is the build's definition of the value and is read from the key numbers
 * (`headroom.share_of_hours`), never typed on the page. Absent until the build publishes it.
 */
export function reachedShare(keyNumbers: unknown): number | undefined {
  const share = (keyNumbers as { headroom?: { share_of_hours?: unknown } } | undefined)?.headroom?.share_of_hours;
  return typeof share === "number" ? share : undefined;
}
