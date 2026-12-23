import { useEffect, useState } from "react";
import { useTranslation } from "react-i18next";

/** A first load that is still unfinished at this many milliseconds is slow (docs/design/spec-shell-control.md section 11). */
export const SLOW_START_MS = 20_000;

/** True once `pending` has stayed true for `ms`; false again the moment it clears. */
export function useSlowStart(pending: boolean, ms: number = SLOW_START_MS): boolean {
  const [slow, setSlow] = useState(false);
  if (!pending && slow) setSlow(false);
  useEffect(() => {
    if (!pending) return;
    const id = setTimeout(() => setSlow(true), ms);
    return () => clearTimeout(id);
  }, [pending, ms]);
  return slow;
}

/** What a map's skeleton shows in place of a slow first load: one line and a Retry that retries that load only. */
export type SlowStartPrompt = { line: string; retry: string; onRetry: () => void };

const LINE = "Slow start, line";
const RETRY = "Slow start, retry";

/** The prompt once the load is slow and both workbench rows are served (no row, no line); otherwise none. */
export function slowStartPrompt(
  slow: boolean,
  row: (key: string) => string | undefined,
  onRetry: () => void,
): SlowStartPrompt | undefined {
  if (!slow) return undefined;
  const line = row(LINE);
  const retry = row(RETRY);
  return line && retry ? { line, retry, onRetry } : undefined;
}

/** A map's first load, past its 20 s budget: the slow-start prompt for `MapSkeleton`, read the same way by every map. */
export function useSlowStartPrompt(pending: boolean, onRetry: () => void): SlowStartPrompt | undefined {
  const slow = useSlowStart(pending);
  const { t, i18n } = useTranslation("workbench");
  return slowStartPrompt(slow, (key) => (i18n.exists(key, { ns: "workbench" }) ? t(key) : undefined), onRetry);
}
