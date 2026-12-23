import { useMemo, type ComponentType } from "react";
import { useTranslation } from "react-i18next";
import { CurveChart, type ChartValueList } from "@/components/CurveChart";
import { HeatMap } from "@/components/HeatMap";
import { useBundle } from "@/data/hooks";
import type { Lang } from "@/data/types";
import { sampleCurve } from "@/lib/curveOption";
import { dailyProfile, periodSummary, quantileSorted, windowDuration } from "@/lib/derivedViews";
import { stationToken } from "@/lib/stationColours";
import { labelledTicks } from "@/lib/ticks";
import { hourParts, monthStarts, nf } from "@/lib/time";
import { MW } from "@/lib/units";
import { useMapScale } from "@/regions/MapRegion";
import { useGrid } from "@/state/store";

/**
 * An analysis is a plugin: a manifest that says what it reads, what it produces and which API endpoint it uses, plus the component that draws its output. The analyses are the time dock's
 * derived views (#349, slice 2): every entry is drawn, side by side, over the time window, for the selected stations; there is no switch between them. A new analysis is a new entry here;
 * no region of the page changes.
 */
export interface AnalysisManifest {
  id: string;
  /** The copy rows (namespace `workbench-controls`) that name it and explain it behind its info button. */
  nameKey: string;
  infoKey: string;
  /** What the title states after the name, where the view draws a statistic: a copy row. */
  statisticKey?: string;
  /** Whether the view draws every selected station or the highlighted one only (then its caption names that station). */
  inputs: { stations: "all" | "highlighted"; variable: "any" };
  outputs: "chart";
  /** The data-side route the analysis reads: each station's hourly year, which the dock has already loaded. */
  endpoint: string;
  Component: ComponentType<AnalysisProps>;
}

/** One selected station as an analysis reads it: its hourly values of the dock's variable, its place in the selection (its colour) and whether it is the highlighted one. */
export interface AnalysisRow {
  key: string;
  place: number;
  values: ArrayLike<number>;
  strong: boolean;
}

export interface AnalysisProps {
  /** The stations the manifest asks for: every selected one, or the highlighted one alone. */
  rows: AnalysisRow[];
  window: readonly [number, number];
  cursor: number;
  lang: Lang;
  /** The view's name, its accessible name as a chart. */
  label: string;
}

/** The plot's shape in the dock, width over height: the three views stand side by side at one height. */
const PLOT_ASPECT = 290 / 64;
const HEAT_HEIGHT = 100;
const DURATION_POINTS = 201;

const range = (lo: number, hi: number): [number, number] => {
  const min = Math.min(0, lo);
  const max = Math.max(0, hi);
  return [min, max > min ? max : min + 1];
};

/** A number and its unit stay on one line: a no-break space between them. */
const NBSP = String.fromCharCode(0xa0);

/** A value as the views' text writes it; an hour with no value is a dash, never 0. */
const mw = (v: number, lang: Lang) => (Number.isFinite(v) ? `${nf(v, lang, 1, true)}${NBSP}${MW}` : "—");

/** The shares of the window's hours at which the duration curve's text reads it: a sorted curve is fixed by its quantiles. */
const SHARES = [0, 0.1, 0.25, 0.5, 0.75, 0.9, 1];

/** A window of this many days or fewer is written day by day in the heat map's text; a longer one month by month. */
const DAILY_TEXT_DAYS = 31;

/** The heat map's periods over the window as text (WCAG 2.2 SC 1.1.1): each day, or each month, with its mean and range. */
function heatText(values: ArrayLike<number>, from: number, to: number, lang: Lang) {
  const firstDay = Math.floor(from / 24);
  const days = Math.floor(to / 24) - firstDay + 1;
  const periods =
    days <= DAILY_TEXT_DAYS
      ? Array.from({ length: days }, (_, d) => {
          const hour = (firstDay + d) * 24;
          return { hour, label: hourParts(hour, lang).date };
        })
      : (() => {
          const months = monthStarts(lang);
          const inside = months.filter((m) => m.hour > from && m.hour <= to);
          const open = months.filter((m) => m.hour <= from).pop();
          return [{ hour: from, label: open?.label ?? "" }, ...inside];
        })();
  return periodSummary(
    values,
    [from, to],
    periods.map((p) => p.hour),
  ).map((s, i) => {
    const range = Number.isFinite(s.mean) ? ` (${nf(s.min, lang, 1, true)}–${mw(s.max, lang)})` : "";
    return `${periods[i]!.label}: ${mw(s.mean, lang)}${range}`;
  });
}

function HeatMapView({ rows, window, cursor, lang, label }: AnalysisProps) {
  const cap = useMapScale();
  const dots = useGrid((s) => !s.layers.serviceAreas);
  const setCursor = useGrid((s) => s.setCursor);
  const units = useBundle().data?.units;
  const row = rows[0];
  const [from, to] = window;
  const text = useMemo(
    () =>
      row
        ? [
            {
              key: row.key,
              name: units?.find((u) => u.key === row.key)?.name ?? row.key,
              items: heatText(row.values, from, to, lang),
            },
          ]
        : [],
    [row, from, to, lang, units],
  );
  if (!row) return null;
  return (
    <HeatMap
      values={row.values}
      window={window}
      cursor={cursor}
      cap={cap}
      dots={dots}
      lang={lang}
      label={label}
      height={HEAT_HEIGHT}
      onPick={setCursor}
      text={text}
    />
  );
}

function durationChart(rows: AnalysisRow[], from: number, to: number, lang: Lang, nameOf: (key: string) => string) {
  const hours = to - from + 1;
  const points = Math.min(DURATION_POINTS, hours);
  let lo = Infinity;
  let hi = -Infinity;
  // The curve as text beside the chart (WCAG 2.2 SC 1.1.1): its exceedance points, read before sampling, over the hours that have a value; the highlighted station's list first.
  const values: ChartValueList = [];
  const lines = rows.map((r) => {
    const sorted = windowDuration(r.values, [from, to]);
    let n = 0;
    while (n < sorted.length && Number.isFinite(sorted[n]!)) n++;
    const list = {
      key: r.key,
      name: nameOf(r.key),
      items: SHARES.map((s) => `${nf(s * 100, lang, 0)}%: ${mw(quantileSorted(sorted.subarray(0, n), s), lang)}`),
    };
    if (r.strong) values.unshift(list);
    else values.push(list);
    const curve = sampleCurve(sorted, points);
    for (const v of curve)
      if (Number.isFinite(v)) {
        lo = Math.min(lo, v);
        hi = Math.max(hi, v);
      }
    return {
      values: curve,
      colour: "accent" as const,
      token: stationToken(r.place),
      width: r.strong ? 1.6 : 1.2,
      opacity: r.strong ? 1 : 0.55,
    };
  });
  // The highlighted station is drawn last, over the others.
  lines.sort((a, b) => a.width - b.width);
  const r = range(Number.isFinite(lo) ? lo : 0, Number.isFinite(hi) ? hi : 0);
  return {
    lines,
    values,
    range: r,
    yTicks: labelledTicks(r[0], r[1]),
    // The first, the middle and the last of the window's hours, counted.
    xLabels: new Map([0, 0.5, 1].map((f) => [Math.round(f * (points - 1)), nf(Math.round(f * hours), lang, 0)])),
  };
}

function DurationCurveView({ rows, window, lang, label }: AnalysisProps) {
  const { t } = useTranslation("workbench-controls");
  const [from, to] = window;
  const units = useBundle().data?.units;
  const chart = useMemo(
    () => durationChart(rows, from, to, lang, (key) => units?.find((u) => u.key === key)?.name ?? key),
    [rows, from, to, lang, units],
  );
  return (
    <CurveChart
      {...chart}
      yFormat={(v) => nf(v, lang, 1)}
      unit={MW}
      xUnit={t("Chart axis, hours of the window")}
      label={label}
      testId="duration-chart"
      plotAspect={PLOT_ASPECT}
    />
  );
}

/** An hour of the day as the profile's x labels write it. */
const hh = (h: number) => `${String(h).padStart(2, "0")}:00`;

function profileChart(rows: AnalysisRow[], from: number, to: number, lang: Lang, nameOf: (key: string) => string) {
  let lo = Infinity;
  let hi = -Infinity;
  const take = (v: number) => {
    if (!Number.isFinite(v)) return;
    lo = Math.min(lo, v);
    hi = Math.max(hi, v);
  };
  const profiles = rows.map((r) => ({ r, p: dailyProfile(r.values, [from, to]) }));
  const lines = profiles.map(({ r, p }) => {
    p.mean.forEach(take);
    return {
      values: Array.from(p.mean),
      colour: "accent" as const,
      token: stationToken(r.place),
      width: r.strong ? 1.6 : 1.2,
      opacity: r.strong ? 1 : 0.55,
    };
  });
  lines.sort((a, b) => a.width - b.width);
  // The band of the highlighted station only, as the dock's chart draws it.
  const lit = profiles.find(({ r }) => r.strong) ?? profiles[profiles.length - 1];
  if (lit) {
    lit.p.p10.forEach(take);
    lit.p.p90.forEach(take);
  }
  const r = range(Number.isFinite(lo) ? lo : 0, Number.isFinite(hi) ? hi : 0);
  // The drawn values as text beside the chart (WCAG 2.2 SC 1.1.1): every station's means, the highlighted station's first and with its band. An hour with no value is a dash, never 0.
  const values = (lit ? [lit, ...profiles.filter((x) => x !== lit)] : profiles).map(({ r: row, p }) => ({
    key: row.key,
    name: nameOf(row.key),
    items: Array.from(p.mean, (m, h) => {
      const band =
        row === lit?.r && Number.isFinite(m) ? ` (${nf(p.p10[h]!, lang, 1, true)}–${mw(p.p90[h]!, lang)})` : "";
      return `${hh(h)}: ${mw(m, lang)}${band}`;
    }),
  }));
  return {
    lines,
    values,
    band: lit ? { lo: Array.from(lit.p.p10), hi: Array.from(lit.p.p90), token: stationToken(lit.r.place) } : undefined,
    range: r,
    yTicks: labelledTicks(r[0], r[1]),
    xLabels: new Map([0, 6, 12, 18].map((h) => [h, hh(h)])),
  };
}

function DailyProfileView({ rows, window, cursor, lang, label }: AnalysisProps) {
  const [from, to] = window;
  const units = useBundle().data?.units;
  const chart = useMemo(
    () => profileChart(rows, from, to, lang, (key) => units?.find((u) => u.key === key)?.name ?? key),
    [rows, from, to, lang, units],
  );
  return (
    <CurveChart
      {...chart}
      yFormat={(v) => nf(v, lang, 1)}
      unit={MW}
      label={label}
      testId="profile-chart"
      plotAspect={PLOT_ASPECT}
      cursorAt={(cursor % 24) / 23}
      cursorTestId="profile-cursor"
    />
  );
}

/** The route each analysis reads: the station's hourly year (the dock's own request; nothing more is asked of the data side). */
const YEAR = "/v1/stations/{key}/series";

export const ANALYSES: AnalysisManifest[] = [
  {
    id: "heat-map",
    nameKey: "Heat map, name",
    infoKey: "Heat map, info",
    inputs: { stations: "highlighted", variable: "any" },
    outputs: "chart",
    endpoint: YEAR,
    Component: HeatMapView,
  },
  {
    id: "duration-curve",
    nameKey: "Duration curve, name",
    infoKey: "Duration curve, info",
    inputs: { stations: "all", variable: "any" },
    outputs: "chart",
    endpoint: YEAR,
    Component: DurationCurveView,
  },
  {
    id: "daily-profile",
    nameKey: "Daily profile, name",
    infoKey: "Daily profile, info",
    statisticKey: "Daily profile, band",
    inputs: { stations: "all", variable: "any" },
    outputs: "chart",
    endpoint: YEAR,
    Component: DailyProfileView,
  },
];
