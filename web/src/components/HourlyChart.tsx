import { useEffect, useRef, useState } from "react";
import { EChartBox } from "@/components/EChartBox";
import type { Lang } from "@/data/types";
import { hourlySeriesOption, PLOT, valueRange } from "@/lib/hourlySeriesOption";
import type { ChartSeries } from "@/lib/seriesColours";
import { hourParts, nf } from "@/lib/time";

interface Props {
  series: ChartSeries[];
  /** The hours shown, inclusive. */
  domain: [number, number];
  /** The hour of the vertical line, drawn when it lies inside the window. */
  cursor: number;
  /** A horizontal line in the unit of the series (a capacity), long-dashed (6 on, 4 off); the vertical range includes it. */
  reference?: number;
  label: string;
  /** The shape of the plot, width over height (the plot only: the room for the labels is added): the chart keeps it as the panel is resized. */
  plotAspect?: number;
  testId?: string;
  lang: Lang;
  unit: string;
}

/**
 * The hourly series chart of a station over a window of the year (the detail window of the Trend tab and the day chart of the headroom card), drawn by the chart library (#321). The
 * lines, the zero line and the axes belong to the chart; the cursor and the reference line are drawn over its plot from the same range and the same plot inset, so each sits where its value is.
 */
export function HourlyChart({
  series,
  domain,
  cursor,
  reference,
  label,
  plotAspect = 640 / 240,
  testId,
  lang,
  unit,
}: Props) {
  const [from, to] = domain;
  const [min, max] = valueRange(series, domain, reference);
  const frac = (cursor - from) / Math.max(1, to - from);
  const root = useRef<HTMLDivElement>(null);
  const [height, setHeight] = useState(135);
  // The plot keeps its shape as the width of the panel changes, as the drawing it replaces did; the labels add a fixed room around it.
  useEffect(() => {
    const el = root.current;
    if (!el) return;
    const fit = () =>
      setHeight(Math.round((el.clientWidth - PLOT.left - PLOT.right) / plotAspect) + PLOT.top + PLOT.bottom);
    fit();
    const watch = new ResizeObserver(fit);
    watch.observe(el);
    return () => watch.disconnect();
  }, [plotAspect]);
  const plotH = `${height - PLOT.top - PLOT.bottom}px`;
  // A figure and its unit joined by a no-break space; a missing value is a dash, never 0.
  const figure = (v: number | undefined) =>
    v !== undefined && Number.isFinite(v) ? `${nf(v, lang, 1, true)}\xa0${unit}` : "—";
  return (
    <div ref={root} className="relative" data-series={series.map((s) => s.key).join(",")}>
      <EChartBox
        build={(colours) => hourlySeriesOption({ series, domain, lang, unit, reference, colours })}
        deps={[series, from, to, reference, lang, unit]}
        label={label}
        height={height}
        testId={testId}
      />
      {cursor >= from && cursor <= to && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute w-[1.5px] bg-ink"
          style={{
            left: `calc(${PLOT.left}px + ${frac} * (100% - ${PLOT.left + PLOT.right}px))`,
            top: PLOT.top,
            height: plotH,
          }}
          data-testid={testId ? `${testId}-cursor` : undefined}
        />
      )}
      {reference !== undefined && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute h-[1.2px]"
          style={{
            left: PLOT.left,
            right: PLOT.right,
            backgroundImage: "repeating-linear-gradient(90deg, hsl(var(--ink)) 0 6px, transparent 6px 10px)",
            top: `calc(${PLOT.top}px + ${(max - reference) / (max - min)} * ${plotH})`,
          }}
          data-testid={testId ? `${testId}-reference` : undefined}
        />
      )}
      {/* The figures the chart draws, as text beside the named image (WCAG 2.2 SC 1.1.1), as the duration chart does: one item per hour of the window. */}
      <ul className="sr-only" data-testid={testId ? `${testId}-values` : undefined}>
        {Array.from({ length: to - from + 1 }, (_, i) => from + i).map((h) => (
          <li key={h}>{`${hourParts(h, lang).hh}:00: ${series.map((s) => figure(s.values[h])).join(", ")}`}</li>
        ))}
      </ul>
    </div>
  );
}
