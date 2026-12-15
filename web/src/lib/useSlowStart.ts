import { useEffect, useState } from "react";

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
