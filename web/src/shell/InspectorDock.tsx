import { cn } from "@/lib/utils";
import { ChevronLeft, ChevronRight } from "lucide-react";
import { useCallback, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { drawerWidth, SHEET_SNAPS, useBand } from "./band";
import {
  CLICK_STEP_DELAY,
  INSPECTOR,
  dockWidth,
  loadInspector,
  maxWidth,
  saveInspector,
  isDrag,
  widthAfterClick,
  widthAfterKey,
  widthFromPointer,
  type InspectorState,
} from "./inspectorSize";

const storage = () => {
  try {
    return typeof window === "undefined" ? undefined : window.localStorage;
  } catch {
    return undefined;
  }
};

/**
 * The map and the inspector side by side (docs/design/spec-shell-control.md section 8). The inspector is docked at the right, resized by a splitter on its left edge (a drag, a single click stepping through preset widths, or keys),
 * collapsed to a 28 px strip by its own control or the `]` key, and remembered per browser; the map takes what is left and is never narrower than 480 px.
 * The labels are served copy and have no default: a missing one is a type error.
 *
 * The frame by width (section 8): that is the desktop, at 1100 and wider. On a tablet (640 to 1099) the inspector is a drawer over the map's right edge, closed until a station or scope
 * is selected or the Details panel button is pressed (`open`), closed again by Escape, its close control or a tap on the map, and never by a change of scope or filter; the map keeps its full width
 * and is not resized, and there is no splitter. On a phone it is a bottom sheet with three snap heights that is always present, at its peek height at least; it never closes, and Escape, a tap on the map
 * or a change of scope or filter (`peekKey`) returns it to the peek. The map has no minimum width below the desktop: it takes what the rail and the bars leave.
 */
export function InspectorDock({
  map,
  inspector,
  labels,
  open = false,
  onClose,
  selectionKey,
  peekKey,
  sheetHead,
  mapFooter,
  page = "net",
}: {
  map: ReactNode;
  inspector: ReactNode;
  labels: { resize: string; collapse: string; expand: string; close: string; sheet: string };
  /** Whether the tablet's drawer is shown. The desktop's dock and the phone's sheet are always shown. */
  open?: boolean;
  /** Asked for by Escape, the close control or a tap on the map, on a tablet or phone. */
  onClose?: () => void;
  /** What is selected, so that a tap which changed it is told from a tap on empty map. */
  selectionKey?: string | null;
  /** What the phone's sheet goes back to its peek for: the scope and the filter. */
  peekKey?: string;
  /**
   * The phone sheet's head, the same at every snap: the KPI row with the headroom row, the time row (a tap on it opens the full time panel in place under it; closed at every snap until a tap),
   * and the panel when it is open.
   */
  sheetHead?: (state: { timeOpen: boolean; toggleTime: () => void }) => ReactNode;
  /** The desktop's strip under the map only (the time panel): the inspector beside it spans the whole height. */
  mapFooter?: ReactNode;
  /** Which page's width and collapsed state this dock keeps: the net-flow page and the headroom page each have their own. */
  page?: string;
}) {
  const band = useBand();
  const [snap, setSnap] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const [available, setAvailable] = useState(1440);
  const [viewport, setViewport] = useState(() => (typeof window === "undefined" ? 1440 : window.innerWidth));
  const [state, setState] = useState<InspectorState>(() => loadInspector(storage(), page));
  const press = useRef<{ x: number; dragged: boolean } | null>(null);

  useEffect(() => {
    const el = root.current;
    if (!el) return;
    const read = () => {
      setAvailable(el.getBoundingClientRect().width);
      setViewport(window.innerWidth);
    };
    read();
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const change = useCallback(
    (next: InspectorState) => {
      setState(next);
      saveInspector(storage(), next, page);
    },
    [page],
  );

  const toggle = useCallback(() => change({ ...state, collapsed: !state.collapsed }), [change, state]);

  // `]` collapses and expands, unless the member is typing in a field.
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key !== "]" || e.ctrlKey || e.metaKey || e.altKey) return;
      const t = e.target as HTMLElement | null;
      if (t && (t.isContentEditable || /^(INPUT|TEXTAREA|SELECT)$/.test(t.tagName))) return;
      toggle();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggle]);

  const width = dockWidth(state, available, viewport);
  const onSplitterKey = (e: KeyboardEvent) => {
    const next = widthAfterKey(e.key, width, available, viewport);
    if (next === null) return;
    e.preventDefault();
    change({ ...state, width: next });
  };
  // A press that moves the pointer the drag slop or more drags the splitter; one released before that is a single click, which steps the width (WCAG 2.2 SC 2.5.7: no dragging needed).
  // The step waits out the double-click interval: a second click inside it cancels the step, and the double-click resets to the default as before (the splitter has not moved under the pointer).
  const step = useRef<() => void>(() => {});
  useEffect(() => {
    step.current = () => change({ ...state, width: widthAfterClick(width, available, viewport) });
  });
  const pendingStep = useRef<ReturnType<typeof setTimeout> | null>(null);
  const cancelStep = () => {
    if (pendingStep.current !== null) clearTimeout(pendingStep.current);
    pendingStep.current = null;
  };
  useEffect(() => cancelStep, []);
  const onClickUp = () => {
    if (pendingStep.current !== null) return cancelStep();
    pendingStep.current = setTimeout(() => {
      pendingStep.current = null;
      step.current();
    }, CLICK_STEP_DELAY);
  };
  const onPointerDown = (e: PointerEvent) => {
    if (e.button !== 0) return;
    press.current = { x: e.clientX, dragged: false };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const onPointerMove = (e: PointerEvent) => {
    const p = press.current;
    if (!p || !root.current) return;
    if (!p.dragged && !isDrag(e.clientX - p.x)) return;
    p.dragged = true;
    const right = root.current.getBoundingClientRect().right;
    change({ ...state, width: widthFromPointer(e.clientX, right, available) });
  };
  const onPointerUp = (e: PointerEvent) => {
    const p = press.current;
    press.current = null;
    if (!p) return;
    e.currentTarget.releasePointerCapture(e.pointerId);
    if (!p.dragged) onClickUp();
  };
  const onPointerCancel = () => {
    press.current = null;
  };

  // A tap on the map closes the drawer, but a tap that picked a station (which opens the drawer, or moves the selection) must not close it again: the selection can re-render the dock
  // before the click reaches this handler, so a click that began before the selection changed is not a tap on empty map.
  const changedAt = useRef(0);
  useEffect(() => {
    changedAt.current = performance.now();
  }, [open, selectionKey]);
  // A change of scope or filter returns the phone's sheet to its peek (state adjusted while rendering, when the input changes).
  const [lastPeekKey, setLastPeekKey] = useState(peekKey);
  if (lastPeekKey !== peekKey) {
    setLastPeekKey(peekKey);
    setSnap(0);
  }
  // The sheet never closes: Escape and a tap on the map send it back to the peek; the drawer closes.
  const dismiss = useCallback(() => {
    if (band === "phone") setSnap(0);
    onClose?.();
  }, [band, onClose]);

  // The phone's peek ends at the last whole row of the head that fits within 45% of the main area: the KPI and headroom rows, the time row, the selection head and the opening sentence (each marks its
  // end with data-peek-end). It always holds the first two rows, so the KPI row and the time row are never cut. Until it is measured the peek is the first snap's share of the height.
  const body = useRef<HTMLDivElement>(null);
  const [peekPx, setPeekPx] = useState<number | null>(null);
  const [midPx, setMidPx] = useState<number | null>(null);
  const [timeOpen, setTimeOpen] = useState(false);
  // The peek has no room for the time row: it is closed whenever the sheet is at its peek.
  if (snap === 0 && timeOpen) setTimeOpen(false);
  // Closed at every snap, full height included, until a tap on the time row opens it; the peek has no room for it, so the peek is always closed and a tap there lifts the sheet to half height.
  useEffect(() => {
    const el = body.current;
    if (band !== "phone" || !el) return;
    const read = () => {
      const base = el.getBoundingClientRect().top - el.scrollTop;
      const home = root.current?.getBoundingClientRect();
      const ends = [...el.querySelectorAll("[data-peek-end]")]
        .map((n) => n.getBoundingClientRect())
        .filter((r) => r.height > 0)
        .map((r) => r.bottom - base)
        .sort((x, y) => x - y);
      if (ends.length === 0) return setPeekPx(null);
      const budget = (home?.height ?? window.innerHeight) * 0.45 - 44;
      const fit = ends.filter((e) => e <= budget);
      // At least the first two rows (the KPI row, then the time row) stay whole.
      const end = fit.length >= 2 ? fit[fit.length - 1]! : (ends[Math.min(1, ends.length - 1)] ?? 0);
      setPeekPx(Math.round(end + 44));
      // The middle snap ends at the bottom of the card's headline row (the first body element that marks it), never under 60% nor over 70% of the main area.
      const mid = [...el.querySelectorAll("[data-mid-end]")]
        .map((n) => n.getBoundingClientRect())
        .find((r) => r.height > 0);
      const h = home?.height ?? window.innerHeight;
      setMidPx(mid ? Math.round(Math.min(Math.max(mid.bottom - base + 44 + 4, h * 0.6), h * 0.7)) : null);
    };
    read();
    const ro = new ResizeObserver(read);
    ro.observe(el);
    const mo = new MutationObserver(read);
    mo.observe(el, { childList: true, subtree: true, attributes: true });
    return () => {
      ro.disconnect();
      mo.disconnect();
    };
  }, [band]);

  // The tablet's drawer starts below what floats over the top of the map (the toolbar, its strip and the search field), so none of them covers its first rows.
  const [clearTop, setClearTop] = useState(0);
  useEffect(() => {
    const el = root.current;
    if (!(open && band === "tablet") || !el) return;
    const parts = () =>
      ["map-toolbar", "map-toolbar-strip", "map-search"].flatMap((id) => {
        const n = el.querySelector(`[data-testid=${id}]`);
        return n ? [n] : [];
      });
    const read = () => {
      const base = el.getBoundingClientRect().top;
      const bottom = Math.max(
        0,
        ...parts().map((n) => (n.getBoundingClientRect().height > 0 ? n.getBoundingClientRect().bottom - base : 0)),
      );
      setClearTop(bottom > 0 ? Math.round(bottom + 8) : 0);
    };
    read();
    const watch = new ResizeObserver(read);
    watch.observe(el);
    parts().forEach((n) => watch.observe(n));
    // The toolbar, its strip and the search field are drawn after the drawer opens or move with a mark: look again when the map's children change.
    const mo = new MutationObserver(read);
    mo.observe(el, { childList: true, subtree: true });
    return () => {
      watch.disconnect();
      mo.disconnect();
    };
  }, [open, band]);

  // Escape closes the drawer or returns the sheet to its peek.
  const overlaid = band === "tablet" ? open : band === "phone";
  useEffect(() => {
    if (!overlaid) return;
    const onKey = (e: globalThis.KeyboardEvent) => {
      if (e.key === "Escape") dismiss();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [overlaid, dismiss]);

  if (band !== "desktop")
    return (
      <div
        ref={root}
        className="relative h-full min-h-0 w-full overflow-hidden"
        data-testid="inspector-dock"
        data-band={band}
      >
        <div
          // On a phone the map is its own stacking layer, so the credit (above the legend, as the tile terms require) and everything else the map draws lie under the raised sheet, not over it.
          className={cn("h-full min-w-0", band === "phone" && "isolate")}
          // On a phone the sheet is always present, so the map ends where its peek begins: nothing the map fits or draws lies under the peek (the taller snaps lie over the map).
          // On a tablet with the drawer open the map's credit moves left of the drawer (--drawer-w, read by the credit's container in index.css), so it never lies over the drawer's rows.
          style={
            band === "phone"
              ? { height: peekPx ? `calc(100% - ${peekPx}px)` : `${(1 - SHEET_SNAPS[0]) * 100}%` }
              : open && band === "tablet"
                ? ({ "--drawer-w": `${drawerWidth(window.innerWidth)}px` } as React.CSSProperties)
                : undefined
          }
          data-testid="dock-map"
          onClick={(e) => {
            // Only a tap on the map itself: a click in what lies over it (the search and its results, the toolbar, the legend) is that control's own.
            if (overlaid && (e.target as Element).tagName === "CANVAS" && e.timeStamp > changedAt.current) dismiss();
          }}
        >
          {map}
        </div>
        {open && band === "tablet" && (
          <aside
            className="absolute bottom-0 right-0 z-20 flex flex-col overflow-hidden border-l border-line bg-surface shadow-lg"
            style={{ width: drawerWidth(window.innerWidth), top: clearTop }}
            data-testid="dock-inspector"
            data-mode="drawer"
          >
            <div className="flex shrink-0 justify-end">
              <button
                type="button"
                className="h-11 w-11 text-mute hover:text-ink focus-visible:outline focus-visible:outline-2"
                aria-label={labels.close}
                onClick={onClose}
                data-testid="dock-close"
              >
                ×
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-auto">{inspector}</div>
          </aside>
        )}
        {/* The phone's sheet lies over the map, above what the map draws over itself (the search, the legend and the toolbar are at z-10). */}
        {band === "phone" && (
          <aside
            className="absolute inset-x-0 bottom-0 z-20 flex flex-col overflow-hidden rounded-t-lg border-t border-line bg-surface shadow-lg"
            style={{
              height:
                snap === 0 && peekPx
                  ? `${peekPx}px`
                  : snap === 1 && midPx
                    ? `${midPx}px`
                    : `${SHEET_SNAPS[snap]! * 100}%`,
            }}
            data-testid="dock-inspector"
            data-mode="sheet"
            data-snap={["peek", "half", "full"][snap]}
          >
            <button
              type="button"
              className="flex h-11 shrink-0 items-center justify-center text-mute hover:text-ink focus-visible:outline focus-visible:outline-2"
              aria-label={labels.sheet}
              onClick={() => setSnap((snap + 1) % SHEET_SNAPS.length)}
              data-testid="dock-sheet-handle"
            >
              <span aria-hidden="true" className="h-1 w-8 rounded-full bg-line" />
            </button>
            <div ref={body} className="min-h-0 flex-1 overflow-auto">
              {sheetHead?.({
                timeOpen,
                toggleTime: () => {
                  if (!timeOpen && snap === 0) setSnap(1);
                  setTimeOpen(!timeOpen);
                },
              })}
              {inspector}
            </div>
          </aside>
        )}
      </div>
    );

  return (
    <div ref={root} className="flex h-full min-h-0 w-full" data-testid="inspector-dock" data-band="desktop">
      <div className="flex min-w-0 flex-1 flex-col" style={{ minWidth: INSPECTOR.mapMin }}>
        <div className="min-h-0 flex-1" data-testid="dock-map">
          {map}
        </div>
        {mapFooter}
      </div>
      {state.collapsed ? (
        <aside
          className="flex shrink-0 flex-col items-center border-l border-line bg-surface"
          style={{ width: INSPECTOR.strip }}
          data-testid="dock-inspector"
          data-collapsed="true"
        >
          <button
            type="button"
            className="h-8 w-full text-mute hover:text-ink focus-visible:outline focus-visible:outline-2"
            aria-label={labels.expand}
            aria-expanded={false}
            onClick={toggle}
            data-testid="dock-expand"
          >
            <ChevronLeft className="mx-auto h-4 w-4" aria-hidden="true" />
          </button>
          {/* The strip names what it holds, turned to read along it. */}
          <span
            className="mt-2 select-none whitespace-nowrap text-xs text-mute [text-orientation:mixed] [writing-mode:vertical-rl]"
            aria-hidden="true"
            data-testid="dock-strip-label"
          >
            {labels.expand}
          </span>
        </aside>
      ) : (
        <>
          <div
            role="separator"
            aria-orientation="vertical"
            aria-label={labels.resize}
            aria-valuemin={INSPECTOR.min}
            aria-valuemax={maxWidth(available)}
            aria-valuenow={width}
            tabIndex={0}
            className="group relative w-[7px] shrink-0 cursor-col-resize focus-visible:outline-hidden"
            style={{ touchAction: "none" }}
            onKeyDown={onSplitterKey}
            onDoubleClick={() => {
              cancelStep();
              change({ ...state, width: null });
            }}
            onPointerDown={onPointerDown}
            onPointerMove={onPointerMove}
            onPointerUp={onPointerUp}
            onPointerCancel={onPointerCancel}
            data-testid="dock-splitter"
          >
            {/* A hairline at the middle of the 7 px hit area, and a grip mark in the muted ink (3:1 or better against the panel in both themes) that shows the edge can be dragged. */}
            <span
              aria-hidden="true"
              className="absolute inset-y-0 left-[3px] w-px bg-line group-hover:bg-accent group-focus-visible:bg-accent"
            />
            <span
              aria-hidden="true"
              className="absolute left-[1px] top-1/2 h-8 w-[5px] -translate-y-1/2 rounded-full bg-mute group-hover:bg-accent group-focus-visible:bg-accent"
            />
          </div>
          <aside
            className="flex shrink-0 flex-col overflow-hidden bg-surface"
            style={{ width }}
            data-testid="dock-inspector"
            data-collapsed="false"
          >
            <div className="flex shrink-0 justify-end">
              <button
                type="button"
                className="h-8 w-8 text-mute hover:text-ink focus-visible:outline focus-visible:outline-2"
                aria-label={labels.collapse}
                aria-expanded
                onClick={toggle}
                data-testid="dock-collapse"
              >
                <ChevronRight className="mx-auto h-4 w-4" aria-hidden="true" />
              </button>
            </div>
            <div className="min-h-0 flex-1 overflow-auto">{inspector}</div>
          </aside>
        </>
      )}
    </div>
  );
}
