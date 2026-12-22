/**
 * The inspector's width rules (docs/design/spec-one-fact-one-place.md section 5): by default 20% of the window, between 280 and 392 px; resized from 280 to 560 px by a splitter on its left
 * edge; collapsible to a 28 px strip; remembered per member in the browser and per page (the net-flow page and the headroom page each keep their own); and the map beside it never
 * narrower than 480 px.
 */
export const INSPECTOR = {
  /** The widest the default is: 392 px. */
  default: 392,
  min: 280,
  max: 560,
  /** The default is this share of the window. */
  share: 0.2,
  strip: 28,
  /** A key press moves the splitter this far. */
  step: 16,
  /** The map beside the inspector is never narrower than this. */
  mapMin: 480,
} as const;

/** The width the inspector has when the member has not set one: 20% of the window, kept between 280 and 392 px (280 at 1366, 307 at 1536, 384 at 1920). */
export function defaultWidth(viewport: number): number {
  return Math.min(INSPECTOR.default, Math.max(INSPECTOR.min, Math.round(viewport * INSPECTOR.share)));
}

/**
 * The widest the inspector may be now: 560 px, or less where the window would leave the map under 480 px. It never goes below the 320 px minimum:
 * a window so narrow that even that leaves the map short is a tablet or phone layout, where the inspector is not docked beside the map.
 */
export function maxWidth(available: number): number {
  return Math.max(INSPECTOR.min, Math.min(INSPECTOR.max, available - INSPECTOR.mapMin));
}

/** A width kept inside the limits; a value that is not a number is the default. */
export function clampWidth(width: number, available: number): number {
  if (!Number.isFinite(width)) return Math.min(INSPECTOR.default, maxWidth(available));
  return Math.min(maxWidth(available), Math.max(INSPECTOR.min, Math.round(width)));
}

/**
 * The width after a key on the splitter, or null for a key it does not use. The splitter is on the inspector's left edge, so moving it left makes the inspector wider.
 * Home and End jump to the limits (Home the narrowest, End the widest); Enter resets to the default.
 */
export function widthAfterKey(key: string, width: number, available: number, viewport: number): number | null {
  switch (key) {
    case "ArrowLeft":
      return clampWidth(width + INSPECTOR.step, available);
    case "ArrowRight":
      return clampWidth(width - INSPECTOR.step, available);
    case "Home":
      return INSPECTOR.min;
    case "End":
      return maxWidth(available);
    case "Enter":
      return clampWidth(defaultWidth(viewport), available);
    default:
      return null;
  }
}

/**
 * The width after a single click on the splitter, the path that needs no dragging (WCAG 2.2 SC 2.5.7): the click steps through the preset widths, the narrowest, the window's default and the
 * widest, to the next one wider than now, and from the widest back to the narrowest.
 */
export function widthAfterClick(width: number, available: number, viewport: number): number {
  const presets = [
    ...new Set([INSPECTOR.min, clampWidth(defaultWidth(viewport), available), maxWidth(available)]),
  ].sort((a, b) => a - b);
  return presets.find((p) => p > width) ?? presets[0]!;
}

/** A single click steps the width this many ms after it, so that a second click inside the double-click interval makes it a double-click, which resets to the default, instead. */
export const CLICK_STEP_DELAY = 300;

/** A press on the splitter that moves less than this many px before it is released is a click, not a drag. */
export const DRAG_SLOP = 4;

/** Whether a press that moved `dx` px from where it began is a drag. */
export const isDrag = (dx: number): boolean => Math.abs(dx) >= DRAG_SLOP;

/** The width the splitter's pointer drag gives: the pointer is at `pointerX`, and the inspector runs from there to the right edge of `right`. */
export function widthFromPointer(pointerX: number, right: number, available: number): number {
  return clampWidth(right - pointerX, available);
}

export interface InspectorState {
  /** What the member set, or null for the default, which follows the window. */
  width: number | null;
  collapsed: boolean;
}

/** The storage key of a page: the net-flow page and the headroom page keep their own width and collapsed state. */
export const inspectorKey = (page: string) => `pgdt.inspector.${page}`;

/** What a member left: the width and the collapsed state, per browser. Anything unreadable is the default; the page works without storage. */
export function loadInspector(storage: Pick<Storage, "getItem"> | undefined, page: string): InspectorState {
  const fallback: InspectorState = { width: null, collapsed: false };
  try {
    const raw = storage?.getItem(inspectorKey(page));
    if (!raw) return fallback;
    const v = JSON.parse(raw) as Partial<InspectorState>;
    const width = typeof v.width === "number" && Number.isFinite(v.width) ? v.width : null;
    return { width, collapsed: v.collapsed === true };
  } catch {
    return fallback;
  }
}

export function saveInspector(
  storage: Pick<Storage, "setItem"> | undefined,
  state: InspectorState,
  page: string,
): void {
  try {
    storage?.setItem(inspectorKey(page), JSON.stringify(state));
  } catch {
    /* private window or blocked storage: the choice lasts until the page closes */
  }
}

/** The width the inspector takes now: the strip when collapsed, else the remembered width kept inside the limits for this window. */
export function dockWidth(state: InspectorState, available: number, viewport: number): number {
  return state.collapsed ? INSPECTOR.strip : clampWidth(state.width ?? defaultWidth(viewport), available);
}
