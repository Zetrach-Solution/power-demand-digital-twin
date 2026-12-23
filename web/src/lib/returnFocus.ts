/** What can take the focus back: an element, or anything that says whether it is still in the document and can be focused. */
export interface FocusTarget {
  readonly isConnected: boolean;
  focus(): void;
}

/**
 * Where the focus goes when a dialog closes (the WAI-ARIA APG Dialog pattern; WCAG 2.2 SC 2.4.3): to the element that opened it while that element is still in the document,
 * otherwise to the fallback (the list the opener was in) when that is, and otherwise nowhere, so the caller leaves the focus as it is rather than dropping it to `<body>`.
 */
export function returnFocusTo<T extends FocusTarget>(
  opener: T | null | undefined,
  fallback: T | null | undefined,
): T | null {
  if (opener?.isConnected) return opener;
  if (fallback?.isConnected) return fallback;
  return null;
}
