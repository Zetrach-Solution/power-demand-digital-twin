import { useQueries } from "@tanstack/react-query";
import { useMemo, useRef, useState, type PointerEvent } from "react";
import { useTranslation } from "react-i18next";
import { EChartBox } from "@/components/EChartBox";
import { useBundle, useYearKey } from "@/data/hooks";
import { gridData } from "@/data/index";
import type { Lang, Variable, Year } from "@/data/types";
import { tokenColour } from "@/lib/chartTheme";
import { PLOT } from "@/lib/hourlySeriesOption";
import { stationCss, stationToken } from "@/lib/stationColours";
import { dockMode, timeDockOption, type DockRow } from "@/lib/timeDockOption";
import { MW } from "@/lib/units";
import { dailyBand, type DailyBand } from "@/lib/yearBand";
import { isWholeYear, useGrid } from "@/state/store";

const pick = (y: Year, v: Variable) => (v === "demand" ? y.gross : y[v]);

// Each station's daily band is read once per year and variable, and kept while the window, the cursor or the highlight changes.
const bands = new WeakMap<ArrayLike<number>, DailyBand>();
const bandOf = (values: ArrayLike<number>) => {
  let band = bands.get(values);
  if (!band) {
    band = dailyBand(values);
    bands.set(values, band);
  }
  return band;
};

/** Each selected station's year, as the queries hold it (the same key as every other reader of a station's year), with its place in the selection. */
export function useSelectedYears() {
  const stations = useGrid((s) => s.stations);
  const units = useBundle().data?.units;
  const keyed = useYearKey();
  const years = useQueries({
    queries: stations.map((k) => ({
      queryKey: keyed(["year", k]),
      queryFn: () => gridData.getYear(k),
      staleTime: Infinity,
    })),
  });
  return stations.flatMap((key, place) => {
    const year = years[place]?.data;
    const unit = units?.find((u) => u.key === key);
    return year && unit?.hasSeries !== false ? [{ key, place, year }] : [];
  });
}

/**
 * The time dock's chart (#349): every selected station over the time window, one line each in its own colour, the highlighted one at full strength with its daily band. A click on the plot moves
 * the time cursor there (the map follows); a drag across it sets the window, as the year track's brush does; Escape on it returns the whole year. Its caption names what it draws, the band or the hours.
 */
export function TimeDockChart({ height = 150 }: { height?: number }) {
  const { t, i18n } = useTranslation("workbench-controls");
  const lang = i18n.language as Lang;
  const focus = useGrid((s) => s.focus);
  const variable = useGrid((s) => s.series[0] ?? "net");
  const window = useGrid((s) => s.timeWindow);
  const cursor = useGrid((s) => s.cursor);
  const setCursor = useGrid((s) => s.setCursor);
  const setTimeWindow = useGrid((s) => s.setTimeWindow);
  const resetTimeWindow = useGrid((s) => s.resetTimeWindow);
  const selected = useSelectedYears();
  const mode = dockMode(window);
  const [from, to] = window;

  const selectedKey = selected.map((s) => `${s.key}@${s.place}:${s.year ? 1 : 0}`).join(",");
  const rows = useMemo(
    () =>
      selected.map(({ key, place, year }) => {
        const values = pick(year, variable);
        return { key, place, values, band: bandOf(values), strong: key === focus || selected.length === 1 };
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [selectedKey, variable, focus],
  );

  // The pointer over the plot: a press and release under 5 px is a click (the cursor), a longer drag is a window (the brush).
  const plot = useRef<HTMLDivElement>(null);
  const [drag, setDrag] = useState<{ x0: number; a: number; b: number; moved: boolean } | null>(null);
  const hourAt = (clientX: number) => {
    const r = plot.current!.getBoundingClientRect();
    const f = Math.max(0, Math.min(1, (clientX - r.left) / Math.max(1, r.width)));
    return Math.round(from + f * (to - from));
  };
  const pct = (h: number) => ((h - from) / Math.max(1, to - from)) * 100;
  const caption = `${t("Time dock, chart")} ${MW} · ${t(mode === "band" ? "Chart, band" : "Chart, hourly")}`;

  return (
    <div
      className="relative min-w-0"
      data-testid="dock-chart-frame"
      data-mode={mode}
      data-window={`${from},${to}`}
      data-stations={rows.map((r) => r.key).join(",")}
      data-colours={rows.map((r) => stationToken(r.place)).join(",")}
    >
      <p className="truncate text-[11px] leading-4 text-mute" data-testid="dock-chart-caption">
        {caption}
      </p>
      <div className="relative">
        <EChartBox
          build={(colours, host) =>
            timeDockOption({
              rows: rows.map((r): DockRow => ({
                key: r.key,
                values: r.values,
                band: r.band,
                strong: r.strong,
                colour: tokenColour(host, stationToken(r.place)),
                wash: tokenColour(host, stationToken(r.place), 0.25),
              })),
              window,
              lang,
              colours,
            })
          }
          deps={[rows, from, to, lang]}
          label={caption}
          height={height}
          testId="dock-chart"
        />
        {/* The plot's own box, over the chart: it takes the pointer, and the cursor and the brush are drawn in it from the same hours as the axis. */}
        <div
          ref={plot}
          className="absolute cursor-crosshair touch-none select-none outline-hidden"
          // Focused by a press, so that Escape reaches it; a pointer's focus draws no ring (the brush and the cursor show where it is).
          style={{ left: PLOT.left, right: PLOT.right, top: PLOT.top, bottom: PLOT.bottom, outline: "none" }}
          tabIndex={-1}
          onPointerDown={(e: PointerEvent<HTMLDivElement>) => {
            e.preventDefault();
            e.currentTarget.focus({ preventScroll: true });
            e.currentTarget.setPointerCapture(e.pointerId);
            const h = hourAt(e.clientX);
            setDrag({ x0: e.clientX, a: h, b: h, moved: false });
          }}
          onPointerMove={(e) => {
            if (!drag) return;
            setDrag({ ...drag, b: hourAt(e.clientX), moved: drag.moved || Math.abs(e.clientX - drag.x0) >= 5 });
          }}
          onPointerUp={(e) => {
            if (drag?.moved) setTimeWindow([Math.min(drag.a, drag.b), Math.max(drag.a, drag.b)]);
            else if (drag) setCursor(hourAt(e.clientX));
            setDrag(null);
          }}
          onKeyDown={(e) => {
            if (e.key !== "Escape" || isWholeYear(window)) return;
            e.stopPropagation();
            resetTimeWindow();
          }}
          data-testid="dock-chart-plot"
        >
          {cursor >= from && cursor <= to && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 w-[1.5px] bg-ink"
              style={{ left: `${pct(cursor)}%` }}
              data-testid="dock-chart-cursor"
            />
          )}
          {drag?.moved && (
            <span
              aria-hidden="true"
              className="pointer-events-none absolute inset-y-0 bg-accent/20 ring-1 ring-accent/60"
              style={{
                left: `${pct(Math.min(drag.a, drag.b))}%`,
                width: `${Math.max(0.3, pct(Math.max(drag.a, drag.b)) - pct(Math.min(drag.a, drag.b)))}%`,
              }}
              data-testid="dock-chart-brush"
            />
          )}
        </div>
      </div>
    </div>
  );
}

/** The colour swatch of a selected station: the same colour as its ring on the map and its line in the dock. */
export function StationSwatch({ place }: { place: number }) {
  return (
    <span
      aria-hidden="true"
      className="inline-block h-2.5 w-2.5 shrink-0 rounded-[2px]"
      style={{ background: stationCss(place) }}
      data-testid="station-swatch"
      data-colour={stationToken(place)}
    />
  );
}
