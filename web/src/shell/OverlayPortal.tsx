import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { currentBand } from "./band";
import { hasMeaning } from "./contract";
import { placeOverlay, type OverlayRequest } from "./overlay";
import { Boundary } from "./SlotFrame";

// On the phone's band (by the frame's own media query, band.ts) a popover is a bottom sheet, and a tooltip is shown by a tap and closed by a tap elsewhere.

/**
 * The frame's overlay layer: draws one view's overlay in a portal at the end of the page, placed from its anchor and clamped to the viewport.
 * - A tooltip takes no focus. It stays open while the pointer is over its anchor or over itself, and closes when the pointer has left both, when focus leaves the anchor, or on
 *   Escape (a tap elsewhere on a phone).
 * - A popover takes focus, closes on Escape or an outside click, and returns focus to the anchor; if its content has `role=menuitem` or `role=option` items, Arrow Up and Down
 *   (wrapping), Home and End move focus among them.
 * - It carries the look and theme of the frame its anchor is in, since it is drawn outside the frame's element.
 * - Its content is drawn inside the same error boundary as a slot body: content that throws, or that shows a figure whose datum lacks its meaning, shows the empty state instead.
 * - It repositions on scroll and resize, and closes if its anchor leaves the page.
 * - Its own box is contained and scrolls, so what a view puts in it cannot grow past the viewport or position over the page; its z-order (40) is under the furniture's
 *   (60, in SlotFrame), so it can cover bodies but never a furniture line. It has no transition, so there is nothing for reduced motion to remove.
 */
export function OverlayPortal({
  request,
  onClose,
  emptyText,
  onError,
}: {
  request: OverlayRequest;
  onClose: () => void;
  /** Shown in place of the content if it throws or carries a figure without its meaning, as for a slot body. */
  emptyText: string;
  onError: (e: unknown) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  // The frame passes a new onClose on every render (it re-renders while the time cursor plays); the listeners below must not be torn down and set up again each time,
  // or a pending close would be cancelled. They read the latest one through a ref.
  const latest = useRef(onClose);
  // Stored after render, before the effects below can close with it.
  useLayoutEffect(() => {
    latest.current = onClose;
  });
  const close0 = useCallback(() => latest.current(), []);
  const [at, setAt] = useState<{ left: number; top: number } | null>(null);
  const sheetFor = (r: OverlayRequest) => currentBand() === "phone" && r.kind !== "tooltip";
  const [sheet, setSheet] = useState(() => sheetFor(request));
  // A new request takes the sheet state of its own kind (adjusted while rendering, when the request changes).
  const [lastRequest, setLastRequest] = useState(request);
  if (lastRequest !== request) {
    setLastRequest(request);
    setSheet(sheetFor(request));
  }
  const { anchor, kind } = request;

  const place = () => {
    const el = box.current;
    if (!el) return;
    if (!anchor.isConnected) {
      close0();
      return;
    }
    const a = anchor.getBoundingClientRect();
    const r = el.getBoundingClientRect();
    setAt(
      placeOverlay(
        { left: a.left, top: a.top, width: a.width, height: a.height },
        { width: r.width, height: r.height },
        { width: window.innerWidth, height: window.innerHeight },
        request.side,
        request.align,
      ),
    );
  };

  // Placed again when the sheet state flips, since the box is measured in the layout it is about to have.
  useLayoutEffect(place, [request, sheet]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => {
    // A resize can cross into or out of the phone's band: the sheet state follows it, and the box is placed again.
    const reposition = () => {
      setSheet(sheetFor(request));
      place();
    };
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, true);
    // The anchor leaving the page closes the overlay.
    const watch = new MutationObserver(() => {
      if (!anchor.isConnected) close0();
    });
    watch.observe(document.body, { childList: true, subtree: true });
    return () => {
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
      watch.disconnect();
    };
  }, [request]); // eslint-disable-line react-hooks/exhaustive-deps

  // A popover takes focus when it opens, once it is placed (a box that is not visible cannot take focus).
  const placed = at !== null || sheet;
  useEffect(() => {
    if (kind === "tooltip" || !placed) return;
    const el = box.current;
    if (!el) return;
    const first = el.querySelector<HTMLElement>(
      "a[href], button, input, select, textarea, [tabindex]:not([tabindex='-1'])",
    );
    (first ?? el).focus();
  }, [kind, request, placed]);

  useEffect(() => {
    const close = () => {
      close0();
      if (kind !== "tooltip") anchor.focus();
    };
    const onKey = (e: KeyboardEvent) => {
      const items = box.current?.querySelectorAll<HTMLElement>('[role="menuitem"], [role="option"]');
      if (items && items.length > 0 && box.current?.contains(document.activeElement)) {
        const at = [...items].indexOf(document.activeElement as HTMLElement);
        const to = { ArrowDown: at + 1, ArrowUp: at - 1, Home: 0, End: items.length - 1 }[e.key];
        if (to !== undefined) {
          e.preventDefault();
          items[(to + items.length) % items.length]!.focus();
          return;
        }
      }
      if (e.key === "Escape") {
        if (kind !== "tooltip") e.stopPropagation();
        close();
      }
    };
    const onDown = (e: PointerEvent) => {
      const t = e.target as Node;
      if (box.current?.contains(t) || anchor.contains(t)) return;
      close0();
    };
    // A tooltip follows the pointer over its anchor and over itself: it closes a moment after the pointer has left both, so crossing the gap between them does not close it.
    let timer: number | undefined;
    const hold = () => window.clearTimeout(timer);
    const leave = () => {
      hold();
      timer = window.setTimeout(close0, 120);
    };
    const onFocusOut = (e: FocusEvent) => {
      const to = e.relatedTarget as Node | null;
      if (!to || !box.current?.contains(to)) close0();
    };
    const tip = kind === "tooltip" && currentBand() !== "phone";
    const el = box.current;
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("pointerdown", onDown, true);
    if (tip) {
      anchor.addEventListener("pointerleave", leave);
      anchor.addEventListener("pointerenter", hold);
      anchor.addEventListener("focusout", onFocusOut);
      el?.addEventListener("pointerenter", hold);
      el?.addEventListener("pointerleave", leave);
    }
    return () => {
      window.removeEventListener("keydown", onKey, true);
      window.removeEventListener("pointerdown", onDown, true);
      hold();
      anchor.removeEventListener("pointerleave", leave);
      anchor.removeEventListener("pointerenter", hold);
      anchor.removeEventListener("focusout", onFocusOut);
      el?.removeEventListener("pointerenter", hold);
      el?.removeEventListener("pointerleave", leave);
    };
  }, [close0, anchor, kind]);

  const empty = (
    <p data-testid="overlay-empty" className="p-3 text-sm text-mute">
      {emptyText}
    </p>
  );
  const frame = anchor.closest<HTMLElement>("[data-look]");
  const limit = request.size && request.size !== "content" ? request.size : null;
  return createPortal(
    <div
      ref={box}
      role={kind === "tooltip" ? "tooltip" : "dialog"}
      aria-modal="false"
      aria-label={request.label}
      data-overlay={request.id}
      data-kind={kind}
      data-sheet={sheet ? "true" : "false"}
      data-look={frame?.dataset.look}
      data-theme={frame?.dataset.theme}
      tabIndex={kind === "tooltip" ? undefined : -1}
      className={`fixed z-40 overflow-auto border border-line bg-surface shadow-float [contain:layout_paint_style] ${sheet ? "rounded-t-md" : "rounded-md"}`}
      style={
        sheet
          ? {
              left: 0,
              right: 0,
              bottom: 0,
              maxHeight: "60vh",
              paddingBottom: "env(safe-area-inset-bottom)",
              visibility: "visible",
            }
          : {
              left: at?.left ?? 0,
              top: at?.top ?? 0,
              maxWidth: Math.min(limit?.maxWidth ?? Infinity, window.innerWidth - 16),
              maxHeight: Math.min(limit?.maxHeight ?? Infinity, window.innerHeight - 16),
              visibility: at ? "visible" : "hidden",
            }
      }
    >
      {(request.datums ?? []).every((d) => hasMeaning(d)) ? (
        <Boundary key={request.id} fallback={empty} onError={onError}>
          {request.content}
        </Boundary>
      ) : (
        empty
      )}
    </div>,
    document.body,
  );
}
