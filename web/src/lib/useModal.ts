import { useCallback, useEffect, useLayoutEffect, useRef } from "react";

const FOCUSABLE =
  "a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex='-1'])";

/** The next index for Tab (or Shift+Tab, `back`) among `n` focusable elements, wrapping at either end; from outside them (`i` < 0), the first or the last. -1 when there are none. */
export function wrapIndex(i: number, n: number, back: boolean): number {
  if (n <= 0) return -1;
  if (i < 0) return back ? n - 1 : 0;
  return (i + (back ? n - 1 : 1)) % n;
}

/**
 * The modal rule (the WAI-ARIA APG Modal Dialog pattern), for as long as `root` is mounted: every sibling along the path from `root` up to `<body>` is inert (the `hideOthers`
 * walk), and exactly what was set is removed on unmount or by the returned close; Tab and Shift+Tab wrap among the focusable elements of `root`; the first of them takes focus on open only; Escape calls
 * `onClose`, read through a ref, so a new function on every render neither re-runs the effect nor moves the focus.
 * `root` is the element itself, held in state by a callback ref (`ref={setRoot}`), not a ref object: a root that mounts after the first render (the caller rendered nothing
 * until its data came) re-runs the effect, where a ref object's change would not.
 * Product: the platform's own `inert` attribute; none of the packaged modals fits. Searched: native `<dialog>` with `showModal()` (its scrim is a `::backdrop`, not an element, and the
 * layout cases of monitoring.spec.ts hit the scrim element with `elementFromPoint`), Radix Dialog, react-aria `useModalOverlay`, focus-trap-react and `aria-hidden`'s `hideOthers`
 * (each is a new dependency, with its own focus scope and portal, for one sheet; `hideOthers` alone sets `aria-hidden`, which leaves the page behind focusable, where `inert` does not).
 */
export function useModal(root: HTMLElement | null, onClose: () => void): () => void {
  const latest = useRef(onClose);
  useLayoutEffect(() => {
    latest.current = onClose;
  });
  // What this modal made inert. The returned close lifts it before calling onClose, so the opener, which is behind the modal, can take the focus back at once.
  const set = useRef<Element[]>([]);
  const release = useCallback(() => {
    for (const sib of set.current) sib.removeAttribute("inert");
    set.current = [];
  }, []);
  const close = useCallback(() => {
    release();
    latest.current();
  }, [release]);
  useEffect(() => {
    const el = root;
    if (!el) return;
    const made: Element[] = (set.current = []);
    for (let node: Element = el; node.parentElement && node !== document.body; node = node.parentElement)
      for (const sib of node.parentElement.children)
        if (sib !== node && !sib.hasAttribute("inert")) {
          sib.setAttribute("inert", "");
          made.push(sib);
        }
    const items = () => [...el.querySelectorAll<HTMLElement>(FOCUSABLE)];
    items()[0]?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
      if (e.key !== "Tab") return;
      e.preventDefault();
      const all = items();
      all[wrapIndex(all.indexOf(document.activeElement as HTMLElement), all.length, e.shiftKey)]?.focus();
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      release();
    };
  }, [root, close, release]);
  return close;
}
