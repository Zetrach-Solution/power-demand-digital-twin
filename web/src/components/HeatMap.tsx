import { useEffect, useMemo, useRef, type PointerEvent } from "react";
import { ChartValues, type ChartValueList } from "@/components/CurveChart";
import type { Lang } from "@/data/types";
import { mapRamp } from "@/lib/color";
import { CURVE_PLOT } from "@/lib/curveOption";
import { heatCellOf, heatCells } from "@/lib/derivedViews";
import { windowTicks } from "@/lib/time";

/** The hours of the day named at the left of the heat map. */
const ROW_TICKS = [0, 6, 12, 18] as const;
const MAX_COLUMN_LABELS = 6;
const hh = (h: number) => `${String(h).padStart(2, "0")}:00`;

/**
 * The day by hour heat map of one station over the time window (#349, slice 2): one column per day, one row per hour of the day (midnight at the top), each cell in the net-flow map's own
 * colour scale, the same ramp at the same cap (`mapRamp`, `useMapScale`), so a colour here means what it means on the map. A cell with no value is left blank, never drawn as zero. The time
 * cursor's cell is outlined, and a click on a cell moves the cursor to that hour, as a click in the dock's chart does.
 *
 * It is drawn on a canvas of one pixel per cell, scaled to the box: up to 8,784 cells are too many for the chart library's SVG renderer, and the canvas is coloured by the map's own function.
 */
export function HeatMap({
  values,
  window,
  cursor,
  cap,
  dots,
  lang,
  label,
  height,
  onPick,
  text = [],
}: {
  values: ArrayLike<number>;
  window: readonly [number, number];
  cursor: number;
  /** The map's scale: the value at each end of its legend. */
  cap: number;
  /** Whether the map draws station dots (their ramp) or the service-area wash. */
  dots: boolean;
  lang: Lang;
  label: string;
  height: number;
  onPick: (hour: number) => void;
  /** What the map draws, as text beside the named image (WCAG 2.2 SC 1.1.1): the station's mean and range for each period of the window. */
  text?: ChartValueList;
}) {
  const [from, to] = window;
  const cells = useMemo(() => heatCells(values, [from, to]), [values, from, to]);
  const canvas = useRef<HTMLCanvasElement>(null);

  useEffect(() => {
    const el = canvas.current;
    if (!el) return;
    const paint = () => {
      const ctx = el.getContext("2d");
      if (!ctx) return;
      const colour = mapRamp(el, dots);
      el.width = cells.days;
      el.height = 24;
      const image = ctx.createImageData(cells.days, 24);
      for (let d = 0; d < cells.days; d++)
        for (let r = 0; r < 24; r++) {
          const v = cells.cells[d * 24 + r]!;
          if (!Number.isFinite(v)) continue;
          const [red, green, blue] = colour(v, cap);
          const at = (r * cells.days + d) * 4;
          image.data[at] = red;
          image.data[at + 1] = green;
          image.data[at + 2] = blue;
          image.data[at + 3] = 255;
        }
      ctx.putImageData(image, 0, 0);
      el.dataset.drawn = "true";
    };
    paint();
    // The scale's tokens are the theme's: a change of theme paints the cells again in the new colours, as the map does.
    const themed = el.closest("[data-theme]") ?? document.documentElement;
    const watch = new MutationObserver(paint);
    watch.observe(themed, { attributes: true, attributeFilter: ["data-theme"] });
    return () => watch.disconnect();
  }, [cells, cap, dots]);

  const at = cursor >= from && cursor <= to ? heatCellOf(cursor, cells) : null;
  // The dates under the plot: the window's own labels that fall on a day's start, at that day's column, at most six of them (every other month over the whole year), so none overlaps.
  const starts = windowTicks(window, lang).filter((t) => t.hour % 24 === 0);
  const every = Math.ceil(starts.length / MAX_COLUMN_LABELS);
  const columns = starts.filter((_, i) => i % every === 0);
  const plotH = height - CURVE_PLOT.top - CURVE_PLOT.bottom;
  const pick = (e: PointerEvent<HTMLDivElement>) => {
    const r = e.currentTarget.getBoundingClientRect();
    const d = Math.min(
      cells.days - 1,
      Math.max(0, Math.floor(((e.clientX - r.left) / Math.max(1, r.width)) * cells.days)),
    );
    const row = Math.min(23, Math.max(0, Math.floor(((e.clientY - r.top) / Math.max(1, r.height)) * 24)));
    onPick((cells.firstDay + d) * 24 + row);
  };

  return (
    <>
      <div
        className="relative w-full"
        style={{ height }}
        role="img"
        aria-label={label}
        data-testid="heatmap"
        data-window={`${from},${to}`}
        data-cap={String(cap)}
        data-ramp={dots ? "dots" : "wash"}
        data-days={cells.days}
      >
        {ROW_TICKS.map((h) => (
          <span
            key={h}
            className="absolute right-[calc(100%-36px)] -translate-y-1/2 text-[10px] tabular-nums leading-none text-mute"
            style={{ top: CURVE_PLOT.top + ((h + 0.5) / 24) * plotH }}
          >
            {hh(h)}
          </span>
        ))}
        <div
          className="absolute cursor-crosshair"
          style={{ left: CURVE_PLOT.left, right: CURVE_PLOT.right, top: CURVE_PLOT.top, height: plotH }}
          onPointerDown={pick}
          data-testid="heatmap-plot"
        >
          <canvas
            ref={canvas}
            className="absolute inset-0 h-full w-full"
            style={{ imageRendering: "pixelated" }}
            data-testid="heatmap-canvas"
          />
          {at && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute min-w-[3px] -translate-x-1/2 outline outline-[1.5px] outline-ink"
              style={{
                left: `${((at.day + 0.5) / cells.days) * 100}%`,
                width: `${100 / cells.days}%`,
                top: `${(at.row / 24) * 100}%`,
                height: `${100 / 24}%`,
              }}
              data-testid="heatmap-cursor"
              data-day={cells.firstDay + at.day}
              data-row={at.row}
            />
          )}
        </div>
        {columns.map((t) => (
          <span
            key={t.hour}
            className="absolute bottom-0 -translate-x-1/2 whitespace-nowrap text-[10px] leading-4 text-mute"
            style={{
              left: `calc(${CURVE_PLOT.left}px + ${(t.hour / 24 - cells.firstDay + 0.5) / cells.days} * (100% - ${CURVE_PLOT.left + CURVE_PLOT.right}px))`,
            }}
          >
            {t.label}
          </span>
        ))}
      </div>
      <ChartValues testId="heatmap" values={text} />
    </>
  );
}
