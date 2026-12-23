import { useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { useTranslation } from "react-i18next";
import { CurveChart } from "@/components/CurveChart";
import { Button } from "@/components/ui/button";
import type { Lang } from "@/data/types";
import { hourParts, windowEnds, windowTicks } from "@/lib/time";
import { cn } from "@/lib/utils";
import { isWholeYear, MIN_WINDOW_HOURS, nearerEnd, useGrid, windowWithEnd, yearHours } from "@/state/store";

/**
 * The time window in words and the way back to the whole year (docs/design/spec-time-mode.md, item 4): "Window: 23 Jun – 10 Jul 2024" and one ghost button. The
 * year is written once, and an end's hour only where that end is not at midnight (Designer, Zetrach-Solution/power-grid-dt-history#1538). Absent while the window is the whole year. Without `reset` the
 * button is left out, where another control on the screen already carries the way back.
 */
export function WindowLabel({ className, reset: withReset = true }: { className?: string; reset?: boolean }) {
  const { t, i18n } = useTranslation("workbench-controls");
  const lang = i18n.language as Lang;
  const timeWindow = useGrid((s) => s.timeWindow);
  const reset = useGrid((s) => s.resetTimeWindow);
  if (isWholeYear(timeWindow)) return null;
  return (
    <div className={cn("flex min-w-0 items-center gap-x-1", className)} data-testid="window-row">
      <span className="whitespace-nowrap text-xs font-medium tabular-nums" data-testid="window-label">
        {t("Window, label", windowEnds(timeWindow, lang))}
      </span>
      {withReset && (
        <Button
          variant="ghost"
          className="min-h-11 whitespace-nowrap px-2 text-xs desk:min-h-8"
          onClick={reset}
          data-testid="window-reset"
        >
          {t("Window, reset")}
        </Button>
      )}
    </div>
  );
}

/** A line drawn along the year track: one value a day over the whole year, in a station's colour (the time dock's highlighted station), a design token such as `--series-5`. */
export interface TrackSpark {
  values: ArrayLike<number>;
  token: string;
}

/**
 * The vertical range of the spark: its smallest value a tenth of the track's height above the bottom and its largest a tenth below the top, so the line never touches the track's edges;
 * a flat year lies a tenth above the bottom. None for a year without a value.
 */
export function sparkRange(values: ArrayLike<number>): [number, number] | null {
  let lo = Infinity;
  let hi = -Infinity;
  for (let i = 0; i < values.length; i++) {
    const v = values[i]!;
    if (!Number.isFinite(v)) continue;
    if (v < lo) lo = v;
    if (v > hi) hi = v;
  }
  if (!Number.isFinite(lo)) return null;
  const span = hi > lo ? hi - lo : 1;
  return [lo - span / 8, lo + (span * 9) / 8];
}

/** The hour under a pointer at `clientX` on a track whose box starts at `left` and is `width` wide: rounded, and held inside the year. */
export function hourAtX(clientX: number, box: { left: number; width: number }): number {
  const last = yearHours() - 1;
  return Math.max(0, Math.min(last, Math.round(((clientX - box.left) / box.width) * last)));
}

const NO_TICKS: number[] = [];
const NO_LABELS = new Map<number, string>();

/** The spark drawn by the chart library (#321): a bare curve chart as high as the track, behind the window and its handles, and hidden from assistive technology (the handles carry the window). */
function TrackLine({ spark }: { spark: TrackSpark }) {
  const { values, token } = spark;
  const drawn = useMemo(() => {
    const range = sparkRange(values);
    return range && { range, lines: [{ values: Array.from(values), colour: "accent" as const, token, width: 1.2 }] };
  }, [values, token]);
  if (!drawn) return null;
  return (
    <div aria-hidden="true" className="pointer-events-none absolute inset-x-0 h-6">
      <CurveChart
        bare
        label=""
        testId="window-track-spark"
        height={24}
        lines={drawn.lines}
        range={drawn.range}
        yTicks={NO_TICKS}
        yFormat={String}
        xLabels={NO_LABELS}
        unit=""
      />
    </div>
  );
}

/**
 * Where the window lies in the year (Designer, Zetrach-Solution/power-grid-dt-history#1538, ruling 1): an overview track for the whole fiscal year under the axis, 24 px high, with the window a filled span
 * and a 12 px handle at each end; at the whole year the span fills the track and the handles sit at its ends. A handle is dragged, or moved by the arrow keys one
 * hour at a time (one day with Shift); the window never gets shorter than its minimum. Below 1100 px each handle is a 44 px target. The time dock draws a line of the
 * highlighted station's year in the track (`spark`), so the window is never set blind, and while nothing is selected one line in it says where the year will appear (`note`).
 */
export function WindowTrack({
  marker = false,
  spark,
  note,
  readOnly = false,
}: { marker?: boolean; spark?: TrackSpark; note?: string; readOnly?: boolean } = {}) {
  const { t, i18n } = useTranslation("workbench-controls");
  const lang = i18n.language as Lang;
  const [from, to] = useGrid((s) => s.timeWindow);
  const setTimeWindow = useGrid((s) => s.setTimeWindow);
  const cursor = useGrid((s) => s.cursor);
  // The served year (none drawn until the bundle has named it).
  const hours = useGrid((s) => s.year?.hours);
  const track = useRef<HTMLDivElement>(null);
  const dragging = useRef<"from" | "to" | null>(null);
  // The brush: a drag across the track sets the window to the span it covers. A press that moves under 5 px is a tap, which moves the window's nearer end to the tapped hour,
  // so the window is set by a single pointer without dragging (WCAG 2.2 SC 2.5.7).
  const [brush, setBrush] = useState<{ x0: number; from: number; to: number; moved: boolean } | null>(null);

  const pct = (h: number) => (h / ((hours ?? 1) - 1)) * 100;
  const move = (edge: "from" | "to", hour: number) => setTimeWindow(windowWithEnd([from, to], edge, hour));
  // The track's box as it was when the press began: a gesture maps the pointer through it to its end. Setting a window can resize the track under the pointer (in a short window's one
  // time row the way back appears beside the bar and narrows it), and read afresh the box threw a dragged handle to the year's end (#1409).
  const frame = useRef<DOMRect | null>(null);
  const begin = () => {
    frame.current = track.current!.getBoundingClientRect();
  };
  const hourAt = (clientX: number) => hourAtX(clientX, frame.current ?? track.current!.getBoundingClientRect());
  const handle = (edge: "from" | "to") => {
    const at = edge === "from" ? from : to;
    const { date, hh } = hourParts(at, lang);
    return (
      <span
        role="slider"
        tabIndex={0}
        aria-label={t(edge === "from" ? "Window, start" : "Window, end")}
        aria-orientation="horizontal"
        aria-valuemin={0}
        aria-valuemax={(hours ?? 1) - 1}
        aria-valuenow={at}
        aria-valuetext={`${date} ${hh}:00`}
        className="absolute top-1/2 flex h-6 w-3 -translate-x-1/2 -translate-y-1/2 cursor-ew-resize touch-none items-center justify-center outline-hidden focus-visible:ring-2 focus-visible:ring-accent max-desk:h-11 max-desk:w-11"
        style={{ left: `${pct(at)}%` }}
        onPointerDown={(e: PointerEvent<HTMLSpanElement>) => {
          e.stopPropagation();
          e.currentTarget.setPointerCapture(e.pointerId);
          begin();
          dragging.current = edge;
        }}
        onPointerMove={(e: PointerEvent<HTMLSpanElement>) => {
          if (dragging.current === edge) move(edge, hourAt(e.clientX));
        }}
        onPointerUp={() => {
          dragging.current = null;
          frame.current = null;
        }}
        onKeyDown={(e: KeyboardEvent<HTMLSpanElement>) => {
          // An hour on the arrows, a day with Shift, a week on Page Up and Page Down.
          const step = e.shiftKey ? 24 : 1;
          const by =
            e.key === "ArrowLeft" || e.key === "ArrowDown"
              ? -step
              : e.key === "ArrowRight" || e.key === "ArrowUp"
                ? step
                : e.key === "PageDown"
                  ? -168
                  : e.key === "PageUp"
                    ? 168
                    : 0;
          if (by === 0) return;
          e.preventDefault();
          move(edge, at + by);
        }}
        data-testid={edge === "from" ? "window-start" : "window-end"}
      >
        {/* The handle as drawn: 12 px wide and the track's height; below 1100 px the span around it is the 44 px target. */}
        <span className="h-6 w-3 rounded-[3px] border border-surface bg-accent shadow-float" data-handle="" />
      </span>
    );
  };
  if (hours === undefined) return null;
  // Read-only (the phone row's year indicator, #1461): the span and the cursor only, with no handles and no brush; the window is brushed on the expanded panel's track.
  if (readOnly)
    return (
      <div className="relative mx-1.5 flex h-6 items-center max-desk:h-11">
        <div className="absolute inset-x-0 h-6 rounded-[3px] bg-line/60" />
        <div
          className="absolute h-6 bg-accent/35"
          style={{ left: `${pct(from)}%`, width: `${Math.max(0.3, pct(to) - pct(from))}%` }}
        />
        {marker && (
          <div className="absolute h-6 w-0.5 -translate-x-1/2 bg-ink/70" style={{ left: `${pct(cursor)}%` }} />
        )}
      </div>
    );
  return (
    // A double-click returns the whole year. It is caught here, around the bed and the handles: its first click is a tap that moves an end under the pointer, so the second lands on that handle.
    <div
      className="relative mx-1.5 flex h-6 items-center max-desk:h-11"
      data-testid="window-track"
      onDoubleClick={() => setTimeWindow([0, hours - 1])}
    >
      <div
        ref={track}
        className="absolute inset-x-0 h-6 cursor-crosshair touch-none select-none rounded-[3px] bg-line/60"
        data-testid="window-track-bed"
        onDragStart={(e) => e.preventDefault()}
        onPointerDown={(e) => {
          // No text selection and no native drag from the bar: after a double-click the browser would start one and cancel the pointer, and the next drag would set nothing.
          e.preventDefault();
          // preventDefault also stops the click from focusing the bar, so it is focused here: Escape then resets the window.
          (e.currentTarget.closest('[data-testid="month-bar"]') as HTMLElement | null)?.focus({ preventScroll: true });
          e.currentTarget.setPointerCapture(e.pointerId);
          begin();
          const h = hourAt(e.clientX);
          setBrush({ x0: e.clientX, from: h, to: h, moved: false });
        }}
        onPointerMove={(e) => {
          if (!brush) return;
          const h = hourAt(e.clientX);
          const a = hourAt(brush.x0);
          setBrush({
            ...brush,
            from: Math.min(a, h),
            to: Math.max(a, h),
            moved: brush.moved || Math.abs(e.clientX - brush.x0) >= 5,
          });
        }}
        onPointerUp={() => {
          if (brush?.moved) {
            const lo = Math.max(0, Math.min(brush.from, hours - MIN_WINDOW_HOURS));
            setTimeWindow([lo, Math.max(brush.to, lo + MIN_WINDOW_HOURS - 1)]);
          } else if (brush) {
            // The press's hour through the box frozen when it began (#1409).
            const h = hourAt(brush.x0);
            move(nearerEnd([from, to], h), h);
          }
          setBrush(null);
          frame.current = null;
        }}
      />
      {spark && <TrackLine spark={spark} />}
      {note && (
        <span
          className="pointer-events-none absolute left-3 right-3 truncate text-xs text-mute"
          data-testid="window-track-note"
        >
          {note}
        </span>
      )}
      {brush?.moved && (
        <div
          className="pointer-events-none absolute h-6 bg-accent/20 ring-1 ring-accent/60"
          style={{ left: `${pct(brush.from)}%`, width: `${Math.max(0.3, pct(brush.to) - pct(brush.from))}%` }}
          data-testid="window-brush"
        />
      )}
      <div
        className="pointer-events-none absolute h-6 bg-accent/35"
        style={{ left: `${pct(from)}%`, width: `${Math.max(0.3, pct(to) - pct(from))}%` }}
        data-testid="window-track-span"
      />
      {marker && (
        <div
          className="pointer-events-none absolute h-6 w-0.5 -translate-x-1/2 bg-ink/70"
          style={{ left: `${pct(cursor)}%` }}
          data-testid="window-cursor"
        />
      )}
      {handle("from")}
      {handle("to")}
    </div>
  );
}

/**
 * The month bar under the time card's track (docs/design/spec-one-fact-one-place.md section 3): the months of the whole fiscal year as labels, and under them the window's overview
 * track, where a drag across it sets the window (the brush) and the handles move its ends. The labels stay at the year's months whatever the window is. `every` thins the labels
 * where the bar is narrow (the phone's row shows every third month). Escape on the bar, once it has the focus, returns the window to the whole year. Without `months` the
 * row of labels is left out: the time dock does so while its chart above the bar already names the year's months, so the months are written once. `readOnly` draws it as the
 * phone row's year indicator: the months, the window's span and the cursor, with nothing to drag (spec-shell-control.md section 8).
 */
export function MonthBar({
  every = 1,
  marker = false,
  spark,
  note,
  months = true,
  readOnly,
  testId = "month-bar",
}: {
  every?: number;
  marker?: boolean;
  spark?: TrackSpark;
  note?: string;
  months?: boolean;
  /** An indicator, not a control (the phone row's, #1461): hidden from assistive technology, and a tap on it calls this, as a tap on the row's hour does. */
  readOnly?: { onTap?: () => void };
  testId?: string;
}) {
  const { i18n } = useTranslation("workbench-controls");
  const lang = i18n.language as Lang;
  const resetTimeWindow = useGrid((s) => s.resetTimeWindow);
  const timeWindow = useGrid((s) => s.timeWindow);
  const hours = useGrid((s) => s.year?.hours);
  if (hours === undefined) return null;
  const pct = (h: number) => (h / (hours - 1)) * 100;
  return (
    <div
      className={cn("min-w-0 outline-hidden", readOnly?.onTap && "cursor-pointer")}
      tabIndex={readOnly ? undefined : -1}
      aria-hidden={readOnly ? true : undefined}
      onClick={readOnly?.onTap}
      onKeyDown={(e) => {
        if (readOnly || e.key !== "Escape" || isWholeYear(timeWindow)) return;
        e.stopPropagation();
        resetTimeWindow();
      }}
      data-testid={testId}
    >
      {months && (
        <div
          className="relative mx-1.5 h-3 text-[10px] leading-3 text-mute"
          aria-hidden
          data-testid={readOnly ? undefined : "year-months"}
        >
          {windowTicks([0, hours - 1], lang)
            .filter((_, i) => i % every === 0)
            .map((m) => (
              <span
                key={m.hour}
                className="absolute whitespace-nowrap"
                style={pct(m.hour) > 92 ? { right: 0 } : { left: `${pct(m.hour)}%` }}
              >
                {m.label}
              </span>
            ))}
        </div>
      )}
      <WindowTrack marker={marker} spark={spark} note={note} readOnly={!!readOnly} />
    </div>
  );
}
