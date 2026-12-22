import { Pause, Play } from "lucide-react";
import { useContext, useMemo, useState, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import { DerivedViews } from "@/components/DerivedViews";
import { LangLink } from "@/components/LangLink";
import { TimeDockChart, useSelectedYears } from "@/components/TimeDockChart";
import { Button } from "@/components/ui/button";
import { VARIABLES, type Variable, type Year } from "@/data/types";
import { segment } from "@/lib/controlStyles";
import { stationToken } from "@/lib/stationColours";
import { useTimeLabel } from "@/lib/useTimeLabel";
import { cn } from "@/lib/utils";
import { VARIABLE_ROW } from "@/lib/variables";
import { dailyBand } from "@/lib/yearBand";
import { useBand, useShortWindow } from "@/shell/band";
import { InfoPopover } from "@/shell/InfoPopover";
import { isWholeYear, useGrid } from "@/state/store";
import { usePlayback } from "@/state/usePlayback";
import { TimeInSheet } from "@/regions/timeInSheet";
import { OpeningHourButton } from "./OpeningHourButton";
import { MonthBar, WindowLabel } from "./TimeWindow";

/** One day of hours: the step of Page Up and Page Down on the slider, and of the phone time row's day buttons (#314). */
export const DAY_HOURS = 24;

/** Whether the cursor can move a day back (-1) or forward (+1): not while it stands at that end of the window. */
export function canStepDay(cursor: number, [from, to]: readonly [number, number], direction: -1 | 1): boolean {
  return direction < 0 ? cursor > from : cursor < to;
}

/**
 * Moves the cursor one day back or forward through the time window's own state. The store's setter keeps the cursor inside the window, so a step that would cross an end
 * stops at it; at the end itself nothing moves. A step pauses a running play loop, so the cursor stays on the hour the step chose.
 */
export function stepDay(direction: -1 | 1): void {
  const { cursor, timeWindow, playing, setCursor, setPlaying } = useGrid.getState();
  if (playing) setPlaying(false);
  if (canStepDay(cursor, timeWindow, direction)) setCursor(cursor + direction * DAY_HOURS);
}

/**
 * The global cursor: the time mode where the module has one, play, the time the map shows, and a slider that moves one hour a step inside the time window.
 * Play loops inside the window. On a wide screen the title row also names the window and offers the way back to the whole year. Pinned on a phone, inside the
 * Time region elsewhere. Inside the phone's sheet it leaves out play and the time, which the sheet's time row above it carries (TimeInSheet).
 */
export function CursorBar({ modes = false }: { modes?: boolean }) {
  const { t, i18n } = useTranslation("workbench-controls");
  const { cursor, timeWindow, playing, setCursor, setPlaying } = useGrid();
  const { value } = useTimeLabel();
  const phone = useBand() === "phone";
  const inSheet = useContext(TimeInSheet);
  // On a phone the sheet's time row runs playback (it is mounted at every snap), so the step is taken once.
  usePlayback(!phone);

  const [hintAt, setHintAt] = useState<{ bottom: number; left: number } | null>(null);
  const keysHint = i18n.exists("Cursor, keys hint", { ns: "workbench-controls" }) ? t("Cursor, keys hint") : null;
  return (
    // The bar stays at the top of the time panel while the panel scrolls to its chart, so the window's label stays in view and in the panel's first 60 px (Designer, Zetrach-Solution/power-grid-dt-history#1538:
    // at 1536 x 864 the chart is below the panel's fold).
    // A 12 px band above it covers the panel's top padding, so nothing scrolled under the bar shows above it; the bar's own box keeps its one-control height.
    <div
      className="sticky top-0 z-10 flex flex-wrap items-center gap-x-2 bg-surface px-3 before:absolute before:inset-x-0 before:-top-3 before:h-3 before:bg-surface before:content-['']"
      data-testid="cursor-bar"
    >
      {modes && (
        // From the tablet's width up the title row shares one line with play and the slider (#302: on a tablet the time region is compact, so the map keeps its 340 px); a phone gives it its own line.
        <div className="flex basis-full flex-wrap items-center gap-x-3 sm:basis-auto" data-testid="time-mode-row">
          {/* The grain, as a caption: one segment is not a choice, so the radiogroup arrives with the second grain (Designer, Zetrach-Solution/power-grid-dt-history#1538, ruling 2). */}
          <span className="shrink-0 text-xs font-medium text-mute" data-testid="time-grain">
            {t("Time mode, hour")}
          </span>
          {/* The label and the button stay together, so the button follows the label at every width. */}
          <span className="flex min-w-0 flex-1 basis-40 items-center gap-1.5 sm:flex-none">
            {!inSheet && (
              <span
                className="min-w-0 text-sm font-semibold tabular-nums sm:whitespace-nowrap"
                data-testid="cursor-text"
              >
                {value}
              </span>
            )}
            <OpeningHourButton />
          </span>
          {/* The window is named in the title row where it is set; a phone names it under the chart instead (the Time region). */}
          {!phone && <WindowLabel />}
        </div>
      )}
      {!inSheet && (
        <Button
          variant="solid"
          size="icon"
          className="rounded-full disabled:opacity-40 desk:h-8 desk:w-8"
          onClick={() => setPlaying(!playing)}
          aria-label={playing ? t("Pause button") : t("Playback button")}
        >
          {playing ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
        </Button>
      )}
      {!modes && !inSheet && (
        <span className="text-sm font-semibold tabular-nums" data-testid="cursor-text">
          {value}
        </span>
      )}
      <input
        type="range"
        min={timeWindow[0]}
        max={timeWindow[1]}
        step={1}
        value={cursor}
        onChange={(e) => setCursor(Number(e.target.value))}
        className="h-11 min-w-[10rem] flex-1 basis-48 accent-accent disabled:opacity-40 desk:h-9"
        aria-describedby={keysHint ? "cursor-keys-hint" : undefined}
        onFocus={(e) => {
          const r = e.currentTarget.getBoundingClientRect();
          // Its lower edge lies 10 px into the slider's own empty top padding (the track is in the middle). It is centred over the slider, clear of the map's credit at the right and the key at
          // the left, and kept 12 px inside the window's edges.
          const half = 122;
          setHintAt({
            bottom: window.innerHeight - r.top - 10,
            left: Math.max(12, Math.min(r.left + r.width / 2 - half, window.innerWidth - 2 * half - 12)),
          });
        }}
        onBlur={() => setHintAt(null)}
        onKeyDown={(e) => {
          // A day at a time on Page Up and Page Down (the browser's own step is a tenth of the year); the arrow keys step one hour, as the control does itself.
          if (e.key !== "PageUp" && e.key !== "PageDown") return;
          e.preventDefault();
          setCursor(cursor + (e.key === "PageUp" ? DAY_HOURS : -DAY_HOURS));
        }}
        aria-label={t("Cursor, slider")}
        data-testid="cursor-slider"
      />
      {/* The keys the slider answers to, said while it has the focus (a click or a drag gives it the focus too). It is fixed over the page above the slider, so the time region's own scroll
          box does not cut it and the bar keeps its height. */}
      {keysHint && hintAt && (
        <p
          id="cursor-keys-hint"
          role="tooltip"
          className="pointer-events-none fixed z-40 w-[244px] rounded-card border border-line bg-surface px-3 py-0.5 text-[11px] leading-snug text-mute shadow-float"
          style={{ bottom: hintAt.bottom, left: hintAt.left }}
          data-testid="cursor-keys-hint"
        >
          {keysHint}
        </p>
      )}
    </div>
  );
}

/**
 * Where the selection's year is drawn (#349): in the time dock under the map on a desktop of a normal height. Below 1100 px, and in a short window, the dock is the time bar alone and the
 * chart stands in the net-flow details panel instead, in the drawer or the sheet, so the map keeps its room.
 */
export function useDockChartHere(): boolean {
  const desktop = useBand() === "desktop";
  const short = useShortWindow();
  return desktop && !short;
}

const pick = (y: Year, v: Variable) => (v === "demand" ? y.gross : y[v]);

const onResize = (notify: () => void) => {
  window.addEventListener("resize", notify);
  return () => window.removeEventListener("resize", notify);
};
const useInnerHeight = () =>
  useSyncExternalStore(
    onResize,
    () => window.innerHeight,
    () => 900,
  );

/**
 * The height the derived views take in the dock (their titles, captions and plots), and the shortest window that leaves the map its 240 px with them open (spec Zetrach-Solution/power-grid-dt-history#1519). Below it they stand in the
 * net-flow details panel instead, as the dock's chart does below 1100 px.
 */
const DERIVED_HEIGHT = 170;
export const DERIVED_FROM_HEIGHT = 760;

/** Whether the dock draws the derived views under its year track: where it draws its chart, in a window tall enough for both. */
export function useDerivedViewsHere(): boolean {
  const here = useDockChartHere();
  const tall = useInnerHeight() >= DERIVED_FROM_HEIGHT;
  return here && tall;
}

/**
 * The height of the dock's chart: 150 px where the window is tall enough, shrinking with it to 72 px, so the map keeps its 240 px under the bars at the common laptop (1536 x 639,
 * spec Zetrach-Solution/power-grid-dt-history#1519) with the dock open. With the derived views under the track, the chart gives up their height first.
 */
function useDockChartHeight(derived: boolean): number {
  const h = useInnerHeight();
  return Math.max(72, Math.min(150, h - 560 - (derived ? DERIVED_HEIGHT : 0)));
}

/** Each variable's method row: what the series is, what it rests on and its limit (`workbench.md`, "Inspector frame"). */
const METHOD_ROW: Record<Variable, string> = {
  net: "Inspector, method, net flow",
  pv: "Inspector, method, PV",
  demand: "Inspector, method, total demand",
};

/**
 * The dock's header once something is selected: its name, how many substations it draws, the variable it draws (one at a time; the strip marks the same one), and the variable's method behind
 * an info button, followed by the method page's link (#349, slice 3: method text goes behind the info button of the view it explains).
 */
function DockHeader({ count }: { count: number }) {
  const { t, i18n } = useTranslation("workbench-controls");
  const { t: tw } = useTranslation("workbench");
  const series = useGrid((s) => s.series);
  const setSeries = useGrid((s) => s.setSeries);
  const variable = series[0] ?? "net";
  const method = i18n.exists(METHOD_ROW[variable], { ns: "workbench" });
  return (
    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 px-3 pb-3 pt-1.5" data-testid="dock-header">
      <h2 className="text-sm font-semibold leading-7">
        {t("Time dock, heading")}
        <span className="ml-2 text-xs font-normal text-mute" data-testid="dock-count">
          {t("Time dock, substations", { count })}
        </span>
      </h2>
      <div className="flex" role="group" aria-label={t("Series, heading")} data-testid="dock-variables">
        {VARIABLES.map((v) => (
          <button
            key={v}
            type="button"
            className={cn(segment(series[0] === v), "whitespace-nowrap")}
            aria-pressed={series[0] === v}
            onClick={() => setSeries(v)}
            data-testid={`dock-variable-${v}`}
          >
            {t(`Variable, ${VARIABLE_ROW[v]}`)}
          </button>
        ))}
      </div>
      {method && (
        <InfoPopover name={t(`Variable, ${VARIABLE_ROW[variable]}`)} side="bottom" testId="dock-method">
          <p>{tw(METHOD_ROW[variable])}</p>
          {i18n.exists("Footer, method link", { ns: "workbench" }) && (
            <p>
              <LangLink to="/docs/method" className="font-medium underline underline-offset-2">
                {tw("Footer, method link")}
              </LangLink>
            </p>
          )}
        </InfoPopover>
      )}
    </div>
  );
}

/**
 * The time dock under the net-flow map (#349, slices 1 and 2): the global cursor (play, the time, the grain, the slider), and the month bar under it, where a drag sets the time window and the
 * handles move its ends; Escape and a double-click on the bar go back to the whole year. Closed while nothing is selected, it is that time bar alone, and its track says where the year will
 * appear. The first selection opens it: a header with the variable, the chart of every selected station over the window, a line of the highlighted station's year in the track, so the
 * window is never set blind, and under the track the derived views over the same window (heat map, duration curve, daily profile). The map reads the cursor, never the window. On a phone the sheet's time row draws the year as an indicator, and the full panel opened under it is this time bar, with the brushable track.
 */
export function TimeRegion({ showCursor = true }: { showCursor?: boolean }) {
  const { t } = useTranslation("workbench-controls");
  const phone = useBand() === "phone";
  const inSheet = useContext(TimeInSheet);
  const here = useDockChartHere() && !inSheet;
  const timeWindow = useGrid((s) => s.timeWindow);
  const count = useGrid((s) => s.stations.length);
  const focus = useGrid((s) => s.focus);
  const variable = useGrid((s) => s.series[0] ?? "net");
  const whole = isWholeYear(timeWindow);
  const [from, to] = timeWindow;
  const open = here && count > 0;
  const derived = useDerivedViewsHere() && open;
  const chartHeight = useDockChartHeight(derived);
  // The track's line: the highlighted station's daily median over the whole year, in its colour.
  const selected = useSelectedYears();
  const lit = selected.find((s) => s.key === focus) ?? selected[selected.length - 1];
  const litValues = lit ? pick(lit.year, variable) : undefined;
  const spark = useMemo(() => (litValues ? dailyBand(litValues).median : undefined), [litValues]);
  return (
    // On a tablet as on a desktop the panel keeps the thin padding, so the tablet's time region is its one-line cursor bar over the thin month strip (#302).
    <div
      className="flex h-full flex-col gap-1 overflow-auto bg-surface p-3 sm:gap-0 sm:px-3 sm:py-0.5 [&>*]:shrink-0"
      data-testid="time-region"
      data-window={whole ? "" : `${from},${to}`}
      data-dock={open ? "open" : "closed"}
    >
      {open && <DockHeader count={count} />}
      {showCursor && <CursorBar modes />}
      {open && (
        <div className="px-3 pb-1 pt-0.5">
          <TimeDockChart height={chartHeight} />
        </div>
      )}
      {/* In the phone's sheet the row above draws a read-only indicator, and the window is brushed here, at full width (#1461). */}
      {inSheet ? (
        <MonthBar every={3} marker />
      ) : (
        <MonthBar
          marker={open}
          spark={open && spark && lit ? { values: spark, token: stationToken(lit.place) } : undefined}
          note={here && count === 0 ? t("Time dock, empty") : undefined}
          // The chart above names the months while it draws the whole year; under a shorter window it names days, and the bar names the year's months.
          months={!(open && whole)}
        />
      )}
      {/* The derived views over the same window, under the track (#349, slice 2). */}
      {derived && (
        <div className="px-3 pb-2 pt-1">
          <DerivedViews />
        </div>
      )}
      {/* On a phone the window is named under the bar, in the expanded panel; a wide screen names it in the title row. */}
      {/* In the phone's sheet the row above carries the way back to the whole year, so the label here goes without its text reset (Designer, Zetrach-Solution/power-grid-dt-history#1538 follow-up). */}
      {(phone || !showCursor) && <WindowLabel className="px-3 sm:px-0" reset={!inSheet} />}
    </div>
  );
}
