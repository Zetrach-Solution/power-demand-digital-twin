import { useEffect, useRef } from "react";
import { LEGEND_CLEAR } from "@/components/MapLegend";
import { PAD_TOP, type MapHandle } from "@/components/MapView";
import { planFit, type Box, type WorldPoint } from "@/lib/geo";
import type { useMapLayout } from "@/lib/useMapLayout";

/** A map under this height (a tablet's) lets the search box lie over the map instead of reserving a band for it. */
const SHORT_MAP = 420;

/**
 * The planned fit both maps share. What lies over the map is measured from the screen, not assumed: the search box, the key and the basemap credit. Each one reserves the
 * room between itself and the edge it lies nearer to, plus a gap, so the fit leaves it clear whatever the language wraps to. The key is measured closed: opening it (the chip
 * on a phone, "All symbols" on a wide map) never moves the map, so while it is open the closed measure is used.
 *
 * `pointsFor` gives the points of an extent the map is following (an area, the stations sent from the grid) or undefined for any other extent, which is then fitted by padding.
 * On a short map (a tablet's) the search box lies over the map and the margins are a search box tall at the top and 32 px at the bottom, so the stations get the height.
 */
export function useFitPlan(
  layout: ReturnType<typeof useMapLayout>,
  framedByArea: boolean,
  pointsFor: (fit: [number, number, number, number]) => WorldPoint[] | undefined,
  handle: React.MutableRefObject<MapHandle | null>,
) {
  const pane = useRef<HTMLDivElement | null>(null);
  const keyReserve = useRef<{ top: number; bottom: number } | null>(null);
  // The closed key's box measured from the pane's bottom and right edges, when it stands in the lower half (a wide map): what the planned fit keeps clear.
  const keyBox = useRef<{ w: number; h: number; fromBottom: number; fromRight: number } | null>(null);
  const short = layout.height > 0 && layout.height < SHORT_MAP && !layout.stackSearch;

  const reserve = () => {
    const root = pane.current;
    if (!root) return { top: 0, bottom: 0 };
    const box = root.getBoundingClientRect();
    const out = { top: 0, bottom: 0 };
    const add = (r: DOMRect, into: { top: number; bottom: number }) => {
      if (r.top + r.height / 2 < box.top + box.height / 2) into.top = Math.max(into.top, r.bottom - box.top + 12);
      else into.bottom = Math.max(into.bottom, box.bottom - r.top + 12);
    };
    for (const el of root.querySelectorAll<HTMLElement>("[data-testid=map-search], .maplibregl-ctrl-attrib")) {
      const r = el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) add(r, out);
    }
    // On a phone the key is a chip (the legend's own layer fills the pane); on a wide map it is the legend box.
    const toggle = root.querySelector<HTMLElement>("[data-testid=legend-toggle]");
    const key =
      toggle && toggle.getBoundingClientRect().width > 0
        ? toggle
        : root.querySelector<HTMLElement>("[data-testid=map-legend]");
    if (key) {
      // The pill is the same size and place open or closed, so it is measured either way: the open key lies over the map and opening it never moves the map.
      const r = key.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) {
        const own = { top: 0, bottom: 0 };
        add(r, own);
        keyReserve.current = own;
        keyBox.current =
          r.top + r.height / 2 >= box.top + box.height / 2
            ? { w: r.width, h: r.height, fromBottom: box.bottom - r.bottom, fromRight: box.right - r.right }
            : null;
      }
      const k = keyReserve.current;
      if (k) {
        out.top = Math.max(out.top, k.top);
        out.bottom = Math.max(out.bottom, k.bottom);
      }
    }
    return out;
  };

  // The search box, the key (closed) and the credit change size with the language and the window: the view is fitted again for what now lies over the map (not once the member has moved it).
  useEffect(() => {
    const root = pane.current;
    if (!root) return;
    const watch = new ResizeObserver(() => handle.current?.refit());
    for (const el of root.querySelectorAll(
      "[data-testid=map-search], [data-testid=map-legend], [data-testid=legend-toggle], .maplibregl-ctrl-attrib",
    ))
      watch.observe(el);
    return () => watch.disconnect();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layout.chip]);

  const plan = (fit: [number, number, number, number]) => {
    const root = pane.current;
    const pts = pointsFor(fit);
    if (!root || !pts) return undefined;
    reserve(); // measures the closed key
    const box = root.getBoundingClientRect();
    const search = root.querySelector<HTMLElement>("[data-testid=map-search]")?.getBoundingClientRect();
    const searchBottom = search && search.height > 0 ? search.bottom - box.top : 0;
    const margin = {
      top: short
        ? searchBottom + 8
        : Math.max(layout.stackSearch ? PAD_TOP.stacked : PAD_TOP.beside, searchBottom + 12 || 0),
      right: 40,
      bottom: short ? 32 : 40,
      // A framed area keeps the key's width clear on a wide map: the key lies over the lower left, and the south of an area must not run under it.
      left: framedByArea && !layout.chip && box.width >= 700 ? LEGEND_CLEAR : 40,
    };
    const boxes: Box[] = [];
    const k = keyBox.current;
    if (k)
      boxes.push({
        x: box.width - k.fromRight - k.w - 12,
        y: box.height - k.fromBottom - k.h - 12,
        w: k.w + 24,
        h: k.h + 24,
      });
    const credit = root.querySelector<HTMLElement>(".maplibregl-ctrl-attrib")?.getBoundingClientRect();
    if (credit && credit.width > 0)
      boxes.push({
        x: credit.left - box.left - 12,
        y: credit.top - box.top - 12,
        w: credit.width + 24,
        h: credit.height + 24,
      });
    return planFit(pts, { w: box.width, h: box.height }, margin, boxes);
  };

  /** The top margin the padding fit starts from: the planned fit measures the search box itself. */
  const padTop = short ? 8 : layout.stackSearch ? PAD_TOP.stacked : PAD_TOP.beside;
  return { paneRef: pane, reserve, plan, padTop };
}
