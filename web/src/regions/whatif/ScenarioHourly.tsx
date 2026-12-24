import type { EChartsCoreOption } from "echarts/core";
import { useId, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { EChartBox } from "@/components/EChartBox";
import { HeatMap } from "@/components/HeatMap";
import { useHeadroom, useScenarioHourly, useYear } from "@/data/hooks";
import { notServed } from "@/data/scenario";
import type { Lang, ScenarioBaseCase, ScenarioRunListed } from "@/data/types";
import type { ChartColours } from "@/lib/chartTheme";
import { mapRamp } from "@/lib/color";
import { segment } from "@/lib/controlStyles";
import { sampleCurve } from "@/lib/curveOption";
import { windowDuration } from "@/lib/derivedViews";
import { nf } from "@/lib/time";
import { MW } from "@/lib/units";
import { useMapScale } from "@/regions/MapRegion";
import { useGrid, yearStart } from "@/state/store";
import {
  GRID_SIDE,
  SIDE_CELL,
  curtailmentDuration,
  exceedanceRows,
  hourlyWithProject,
  limitingHour,
  limitingRows,
  monthHourCurtailment,
  monthHourHeadroom,
  monthlyExtremes,
  type CurtailmentDuration,
  type GridSide,
  type LimitingHour,
  type Modification,
  type MonthExtremes,
  type MonthHourCurtailment,
  type MonthHourGrid,
} from "./whatIf";

const CURVE_POINTS = 241;
const CURVE_HEIGHT = 160;
const HEAT_HEIGHT = 120;
const HOUR_MS = 3_600_000;

/** The key under the duration curve: each line's colour token and its stroke, the margin dashed. */
const KEY = [
  { token: "--mute", dashed: false, row: "What-if, column, base" },
  { token: "--var-net", dashed: false, row: "What-if, column, scenario" },
  { token: "--ink", dashed: true, row: "What-if, hourly, margin" },
] as const;

/** One line of a duration curve: its hourly values over the year and its colour. */
interface DurationLine {
  values: ArrayLike<number>;
  color: string;
}

/**
 * A duration curve over the year, one line per series sorted highest first, on one axis in `unit`: net flow without and with the project, with the
 * operating margin drawn either way when there is one, or a run's curtailment profiles with no margin. The hours axis is named `xName` under its tick
 * labels and the value axis `unit` above it (IA rule 3).
 */
export function durationOption(
  lines: DurationLine[],
  marginMw: number | null,
  unit: string,
  xName: string,
  lang: Lang,
  colours: ChartColours,
): EChartsCoreOption {
  // Every line is one value per hour of the same year: its length is the year's hours.
  const hours = lines[0]?.values.length ?? 1;
  const line = (values: ArrayLike<number>) =>
    sampleCurve(windowDuration(values, [0, hours - 1]), CURVE_POINTS).map((v, i) => [
      Math.round((i / (CURVE_POINTS - 1)) * (hours - 1)) + 1,
      v,
    ]);
  const series = (data: number[][], color: string, dashed = false) => ({
    type: "line",
    silent: true,
    showSymbol: false,
    data,
    lineStyle: { color, width: dashed ? 1 : 1.5, type: dashed ? "dashed" : "solid" },
  });
  const label = { color: colours.mute, fontSize: 10, formatter: (v: number) => nf(v, lang, 1) };
  const margins =
    marginMw === null
      ? []
      : [marginMw, -marginMw].map((m) =>
          series(
            [
              [1, m],
              [hours, m],
            ],
            colours.ink,
            true,
          ),
        );
  return {
    animation: false,
    grid: { left: 48, right: 16, top: 16, bottom: 36 },
    xAxis: {
      type: "value",
      min: 1,
      max: hours,
      name: xName,
      nameLocation: "middle",
      nameGap: 22,
      nameTextStyle: { color: colours.mute, fontSize: 10 },
      axisLine: { lineStyle: { color: colours.line } },
      splitLine: { show: false },
      axisLabel: { ...label, formatter: (v: number) => nf(v, lang, 0) },
    },
    yAxis: { type: "value", name: unit, splitLine: { lineStyle: { color: colours.line } }, axisLabel: label },
    series: [...lines.map((l) => series(line(l.values), l.color)), ...margins],
  };
}

/** The key under a duration curve: each line's colour token, its stroke (the margin dashed) and its copy row, as a legend the eye reads. */
function CurveKey({ keys }: { keys: readonly { token: string; dashed: boolean; row: string }[] }) {
  const { t } = useTranslation("headroom");
  return (
    <ul className="flex flex-wrap gap-x-3 text-xs text-mute" aria-hidden="true">
      {keys.map((k) => (
        <li key={k.row} className="flex items-center gap-1">
          <span
            className="inline-block w-4"
            style={{ borderTop: `${k.dashed ? 1 : 2}px ${k.dashed ? "dashed" : "solid"} hsl(var(${k.token}))` }}
          />
          {t(k.row)}
        </li>
      ))}
    </ul>
  );
}

/** A month's highest and lowest net flow, as a table a screen reader and a phone read before the view it stands for. */
function MonthTable({
  months,
  caption,
  sides,
  lang,
  testId,
}: {
  months: MonthExtremes[];
  caption: string;
  sides: ("Without" | "With")[];
  lang: Lang;
  testId: string;
}) {
  const { t } = useTranslation("headroom");
  const month = new Intl.DateTimeFormat(lang === "ja" ? "ja-JP" : "en-GB", {
    timeZone: "UTC",
    month: "short",
    year: "numeric",
  });
  const cell = (v: number) => (Number.isFinite(v) ? nf(v, lang, 2, true) : "");
  const column = { Without: "What-if, column, base", With: "What-if, column, scenario" } as const;
  return (
    <table className="w-full text-left text-xs" data-testid={testId}>
      <caption className="text-left font-medium">{caption}</caption>
      <thead>
        <tr>
          <th scope="col">{t("What-if, hourly, month")}</th>
          {sides.flatMap((s) => [
            <th key={`max${s}`} scope="col">
              {t("What-if, hourly, highest", { side: t(column[s]) })}
            </th>,
            <th key={`min${s}`} scope="col">
              {t("What-if, hourly, lowest", { side: t(column[s]) })}
            </th>,
          ])}
        </tr>
      </thead>
      <tbody>
        {months.map((m) => (
          <tr key={m.firstHour} data-testid="whatif-hourly-month">
            <th scope="row" className="font-normal">
              {month.format(new Date(yearStart() + m.firstHour * HOUR_MS))}
            </th>
            {sides.flatMap((s) => [
              <td key={`max${s}`}>{cell(m[`max${s}`])}</td>,
              <td key={`min${s}`}>{cell(m[`min${s}`])}</td>,
            ])}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** The limiting hour (#1625) as a short list (`limitingRows`). Never called headroom: one thermal limit, screened. */
function LimitingHourList({ limit, lang }: { limit: LimitingHour; lang: Lang }) {
  const { t } = useTranslation("headroom");
  const rows = limitingRows(limit, t, lang);
  return (
    <div className="space-y-1 text-xs">
      <h5 className="font-medium">{t("What-if, limiting")}</h5>
      <p className="text-mute">{t("What-if, limiting, intro")}</p>
      <dl className="grid grid-cols-[auto_1fr] gap-x-3" data-testid="whatif-limiting" data-side={limit.side}>
        {rows.map(([k, v]) => (
          <div key={k} className="contents">
            <dt className="text-mute">{k}</dt>
            <dd>{v}</dd>
          </div>
        ))}
      </dl>
    </div>
  );
}

/** A cell's shade: the net-flow map's ramp, see-through enough that the ink on it keeps its contrast. */
const SHADE_ALPHA = 0.35;

/**
 * The month-by-hour headroom (#1659), the 576 profile: a 12 × 24 table of the least headroom with the project on one side, switched between load and
 * reverse flow and opening on the limiting hour's side. Each cell is shaded by the net flow that sets it (margin less headroom forward, headroom less margin
 * reverse) on the net-flow map's own ramp and cap, as the heat map below; a cell with days past the margin also carries a mark in words, not colour alone.
 * The table is the accessible form itself; on a narrow screen it scrolls sideways in its own box. Indicative, one station's year: no cell is ranked.
 */
function MonthHourTable({
  grid,
  marginMw,
  initial,
  cap,
  dots,
  lang,
}: {
  grid: MonthHourGrid;
  marginMw: number;
  initial: GridSide;
  cap: number;
  dots: boolean;
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const [side, setSide] = useState(initial);
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const colour = box ? mapRamp(box, dots) : null;
  const month = new Intl.DateTimeFormat(lang === "ja" ? "ja-JP" : "en-GB", { timeZone: "UTC", month: "short" });
  const caption = t("What-if, monthhour", { side: t(SIDE_CELL[side]) });
  const shade = (slack: number) => {
    if (!colour || !Number.isFinite(slack)) return undefined;
    const [r, g, b] = colour(side === "load" ? marginMw - slack : slack - marginMw, cap);
    return { backgroundColor: `rgb(${r} ${g} ${b} / ${SHADE_ALPHA})` };
  };
  return (
    <div className="space-y-1 text-xs" data-testid="whatif-monthhour" data-side={side}>
      <p className="text-mute">{t("What-if, monthhour, intro")}</p>
      <div className="flex" role="group" aria-label={t("What-if, limiting, side")}>
        {(["load", "reverse"] as const).map((s) => (
          <button
            key={s}
            type="button"
            className={segment(side === s)}
            aria-pressed={side === s}
            onClick={() => setSide(s)}
            data-testid={`whatif-monthhour-${s}`}
          >
            {t(SIDE_CELL[s])}
          </button>
        ))}
      </div>
      {/* The caption is drawn above the box, which scrolls sideways; the table keeps it for a screen reader. */}
      <p className="font-medium" aria-hidden="true">
        {caption}
      </p>
      <div ref={setBox} className="max-w-full overflow-x-auto" tabIndex={0} role="region" aria-label={caption}>
        <table className="border-collapse text-right tabular-nums">
          <caption className="sr-only">{caption}</caption>
          <thead>
            <tr>
              <th scope="col" className="sticky left-0 bg-surface pr-1 text-left">
                {t("What-if, hourly, month")}
              </th>
              {Array.from({ length: 24 }, (_, h) => (
                <th key={h} scope="col" className="px-1 font-normal text-mute">
                  {String(h).padStart(2, "0")}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {grid[side].map((row, m) => (
              <tr key={m}>
                <th scope="row" className="sticky left-0 whitespace-nowrap bg-surface pr-1 text-left font-normal">
                  {month.format(new Date(Date.UTC(2024, 3 + m, 1)))}
                </th>
                {row.map((v, h) => {
                  const days = grid.pastDays[side][m]![h]!;
                  return (
                    <td
                      key={h}
                      className="whitespace-nowrap px-1"
                      style={shade(v)}
                      data-testid="whatif-monthhour-cell"
                      data-past={days > 0 ? days : undefined}
                    >
                      {Number.isFinite(v) ? nf(v, lang, 1, true) : ""}
                      {days > 0 && (
                        <>
                          <span aria-hidden="true"> {t("What-if, monthhour, past", { days: nf(days, lang, 0) })}</span>
                          <span className="sr-only">
                            {t("What-if, monthhour, past, read", { days: nf(days, lang, 0) })}
                          </span>
                        </>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

/** A curtailment profile of the hourly answer, as the grid's switch names it, and its copy row. */
type CurtailSide = "load" | "pv";
const CURTAIL_SIDE = { load: "What-if, curtailment grid, flexible", pv: "What-if, curtailment grid, pv" } as const;
const energyOf = (g: MonthHourCurtailment | null) => (g ? g.energyKwh.flat().reduce((s, v) => s + v, 0) : 0);
/** The profiles a run has at the station: a flexible load's and an added PV's, in that order. */
const curtailSides = (mods: Modification[]) =>
  (["load", "pv"] as const).filter((s) =>
    mods.some((m) => (s === "pv" ? m.type === "add_pv" : m.type === "add_load" && m.connection === "flexible")),
  );

/**
 * When curtailment falls (#1713): the month-by-hour curtailment of a run with a flexible load or an added PV at the station, a 12 × 24 table as
 * `MonthHourTable` draws it, each cell its energy shaded on the table's own scale, with its hours in words. With both profiles a switch picks one, opening
 * on the side with more curtailed energy. A profile the run did not store (a run from before them) or a year with no hour curtailed draws one line, no
 * table. Nothing for a run with neither part. A screening estimate at one substation: no cell is ranked.
 */
function CurtailmentGrid({
  series,
  mods,
  dots,
  lang,
}: {
  series: { load_curtailed_kw: number[] | null; pv_curtailed_kw: number[] | null };
  mods: Modification[];
  dots: boolean;
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const heading = useId();
  const [picked, setPicked] = useState<CurtailSide | null>(null);
  const [box, setBox] = useState<HTMLDivElement | null>(null);
  const sides = curtailSides(mods);
  if (sides.length === 0) return null;
  const grids = {
    load: monthHourCurtailment(series.load_curtailed_kw),
    pv: monthHourCurtailment(series.pv_curtailed_kw),
  };
  const opening = sides.reduce((best, s) => (energyOf(grids[s]) > energyOf(grids[best]) ? s : best));
  const side = picked !== null && sides.includes(picked) ? picked : opening;
  const before = sides.some((s) => grids[s] === null);
  const none = !before && sides.every((s) => energyOf(grids[s]) === 0);
  const grid = grids[side];
  const colour = box ? mapRamp(box, dots) : null;
  const top = grid ? Math.max(...grid.energyKwh.flat()) : 0;
  const month = new Intl.DateTimeFormat(lang === "ja" ? "ja-JP" : "en-GB", { timeZone: "UTC", month: "short" });
  const caption = t("What-if, curtailment grid, caption", {
    side: t(CURTAIL_SIDE[side]),
    unit: t("What-if, unit, energy"),
  });
  const shade = (kwh: number) => {
    if (!colour || !(kwh > 0)) return undefined;
    const [r, g, b] = colour(kwh, top);
    return { backgroundColor: `rgb(${r} ${g} ${b} / ${SHADE_ALPHA})` };
  };
  return (
    <section className="space-y-1 text-xs" data-testid="whatif-curtail" data-side={side} aria-labelledby={heading}>
      <h5 id={heading} className="font-medium">
        {t("What-if, curtailment grid")}
      </h5>
      {before || none || !grid ? (
        <p data-testid={before ? "whatif-curtail-before" : "whatif-curtail-none"}>
          {t(before ? "What-if, curtailment grid, before" : "What-if, curtailment grid, none")}
        </p>
      ) : (
        <>
          <p className="text-mute">{t("What-if, curtailment grid, intro")}</p>
          {sides.length > 1 && (
            <div className="flex" role="group" aria-label={t("What-if, curtailment grid, side")}>
              {sides.map((s) => (
                <button
                  key={s}
                  type="button"
                  className={segment(side === s)}
                  aria-pressed={side === s}
                  onClick={() => setPicked(s)}
                  data-testid={`whatif-curtail-${s}`}
                >
                  {t(CURTAIL_SIDE[s])}
                </button>
              ))}
            </div>
          )}
          {/* The caption is drawn above the box, which scrolls sideways; the table keeps it for a screen reader. */}
          <p className="font-medium" aria-hidden="true">
            {caption}
          </p>
          <div ref={setBox} className="max-w-full overflow-x-auto" tabIndex={0} role="region" aria-label={caption}>
            <table className="border-collapse text-right tabular-nums">
              <caption className="sr-only">{caption}</caption>
              <thead>
                <tr>
                  <th scope="col" className="sticky left-0 bg-surface pr-1 text-left">
                    {t("What-if, hourly, month")}
                  </th>
                  {Array.from({ length: 24 }, (_, h) => (
                    <th key={h} scope="col" className="px-1 font-normal text-mute">
                      {String(h).padStart(2, "0")}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {grid.energyKwh.map((row, m) => (
                  <tr key={m}>
                    <th scope="row" className="sticky left-0 whitespace-nowrap bg-surface pr-1 text-left font-normal">
                      {month.format(new Date(Date.UTC(2024, 3 + m, 1)))}
                    </th>
                    {row.map((kwh, h) => {
                      const hours = grid.hours[m]![h]!;
                      return (
                        <td
                          key={h}
                          className="whitespace-nowrap px-1"
                          style={shade(kwh)}
                          data-testid="whatif-curtail-cell"
                          data-kwh={kwh}
                          data-hours={hours}
                        >
                          {nf(kwh, lang, 0)}
                          {hours > 0 && (
                            <>
                              <span aria-hidden="true">
                                {" "}
                                {t("What-if, curtailment grid, hours", { hours: nf(hours, lang, 0) })}
                              </span>
                              <span className="sr-only">
                                {t("What-if, curtailment grid, hours, read", { hours: nf(hours, lang, 0) })}
                              </span>
                            </>
                          )}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </>
      )}
      <p className="text-mute">{t("What-if, flexible, caveat")}</p>
    </section>
  );
}

/** The curtailment duration curve's marks as a table (#1757): hours a year down the side, one column per profile in kW; the tab and the report print it. */
export function DurationTable({
  caption,
  sides,
  lang,
  className,
  captionClass,
  testId,
}: {
  caption: string;
  sides: { side: CurtailSide; curve: CurtailmentDuration }[];
  lang: Lang;
  className: string;
  captionClass: string;
  testId: string;
}) {
  const { t } = useTranslation("headroom");
  return (
    <table className={className} data-testid={testId}>
      <caption className={captionClass}>{caption}</caption>
      <thead>
        <tr>
          <th scope="col">{t("What-if, curtailment duration, hours")}</th>
          {/* Each column carries its profile's curtailed hours and energy, the figures the flexible table and the grid print. */}
          {sides.map(({ side, curve }) => (
            <th
              key={side}
              scope="col"
              data-side={side}
              data-hours={curve.hours}
              data-kwh={curve.sorted.reduce((s, v) => s + (Number.isFinite(v) ? v : 0), 0)}
            >
              {t("What-if, curtailment duration, column", {
                side: t(CURTAIL_SIDE[side]),
                unit: t("What-if, unit, power"),
              })}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {exceedanceRows(sides.map((s) => s.curve)).map((r) => (
          <tr key={r.hours} data-testid={`${testId}-mark`} data-hours={r.hours}>
            <th scope="row" className="font-normal">
              {nf(r.hours, lang, 0)}
            </th>
            {r.kw.map((kw, i) => (
              <td key={sides[i]!.side} data-kw={kw ?? undefined}>
                {kw === null ? "" : nf(kw, lang, 0)}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Each profile's line colour on the curtailment duration curve: the flexible load in the demand colour, the added PV in the PV colour. */
const CURTAIL_TOKEN = { load: "--var-demand", pv: "--var-pv" } as const;

/**
 * How deep and how often (#1757): on the runs `CurtailmentGrid` draws, each profile with a curtailed hour as a duration curve over the year, highest
 * first, in kW on one axis, after its marks as a table (`curtailmentDuration`). A profile the run did not store or a year with no hour curtailed draws the
 * grid's own line, no curve. The run's own result, never added to the served year. A screening estimate at one substation: no line is ranked.
 */
function CurtailmentDurationView({
  series,
  mods,
  lang,
}: {
  series: { load_curtailed_kw: number[] | null; pv_curtailed_kw: number[] | null };
  mods: Modification[];
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const heading = useId();
  const sides = curtailSides(mods);
  const { before, shown } = useMemo(() => {
    const curves = { load: series.load_curtailed_kw, pv: series.pv_curtailed_kw };
    const all = curtailSides(mods).map((side) => ({ side, curve: curtailmentDuration(curves[side]) }));
    return {
      before: all.some((s) => s.curve === null),
      shown: all.flatMap(({ side, curve }) => (curve && curve.hours > 0 ? [{ side, curve }] : [])),
    };
  }, [series, mods]);
  if (sides.length === 0) return null;
  return (
    <section className="space-y-1 text-xs" data-testid="whatif-duration" aria-labelledby={heading}>
      <h5 id={heading} className="font-medium">
        {t("What-if, curtailment duration")}
      </h5>
      {before || shown.length === 0 ? (
        <p data-testid={before ? "whatif-duration-before" : "whatif-duration-none"}>
          {t(before ? "What-if, curtailment grid, before" : "What-if, curtailment grid, none")}
        </p>
      ) : (
        <>
          <p className="text-mute">{t("What-if, curtailment duration, intro")}</p>
          <DurationTable
            caption={t("What-if, curtailment duration, caption")}
            sides={shown}
            lang={lang}
            className="w-full text-left text-xs tabular-nums"
            captionClass="text-left font-medium"
            testId="whatif-duration-table"
          />
          <EChartBox
            build={(colours) =>
              durationOption(
                shown.map(({ side, curve }) => ({
                  values: curve.sorted,
                  color: side === "pv" ? colours.pv : colours.demand,
                })),
                null,
                t("What-if, unit, power"),
                t("Chart axis, hours of the year", { ns: "workbench-controls" }),
                lang,
                colours,
              )
            }
            deps={[shown, lang]}
            label={t("What-if, curtailment duration, chart")}
            height={CURVE_HEIGHT}
            testId="whatif-duration-chart"
          />
          <CurveKey
            keys={shown.map(({ side }) => ({ token: CURTAIL_TOKEN[side], dashed: false, row: CURTAIL_SIDE[side] }))}
          />
        </>
      )}
    </section>
  );
}

/**
 * Which hours (#1564): a succeeded run's net flow at the station over the base case's year, without the project and with it, as a duration curve against
 * the operating margin either way and as a day by hour heat map on the net-flow map's own scale, each after a table of the months. The year with the
 * project is the series route's year plus the run's delta, only on the served base case. A screening delta: no value is headroom after the project.
 */
export function ScenarioHourly({
  runId,
  station,
  served,
  run,
  current,
  mods,
  lang,
}: {
  runId: string;
  station: string;
  served: ScenarioBaseCase | undefined;
  run: ScenarioRunListed["base_case"] | undefined;
  /** The run's `base_case_current` (#1742): false, screened on an earlier build, adds nothing to the served year. */
  current: boolean | null;
  mods: Modification[];
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const heading = useId();
  const hourly = useScenarioHourly(runId, station, true);
  const year = useYear(station);
  const load = useHeadroom(station, "load");
  const reverse = useHeadroom(station, "reverse");
  const cap = useMapScale();
  const dots = useGrid((s) => !s.layers.serviceAreas);
  const cursor = useGrid((s) => s.cursor);
  const setCursor = useGrid((s) => s.setCursor);
  const capacityMw = load.data?.operatingCapacityMw ?? reverse.data?.operatingCapacityMw ?? null;
  const result = useMemo(
    () =>
      hourly.data && year.data
        ? hourlyWithProject(
            { net: year.data.net, baseCase: served, capacityMw },
            { ...hourly.data, baseCase: run, current },
          )
        : undefined,
    [hourly.data, year.data, served, run, current, capacityMw],
  );
  const months = useMemo(() => (result ? monthlyExtremes(result.without, result.with) : []), [result]);
  const limit = useMemo(() => (result ? limitingHour(result) : null), [result]);
  const grid = useMemo(() => (result ? monthHourHeadroom(result) : null), [result]);

  const body = (() => {
    if (notServed(hourly.error))
      return <p data-testid="whatif-hourly-not-served">{t("What-if, hourly, not served")}</p>;
    // A 409 (not ready) or any other refusal draws nothing; so does the year while it loads, and a run whose status has not been read yet.
    if (result === undefined || run === undefined || served === undefined || load.isPending || reverse.isPending)
      return null;
    if (result === null)
      return <p data-testid="whatif-hourly-different">{t("What-if, hourly, different base case")}</p>;
    return (
      <>
        <p className="text-xs text-mute">
          {t("What-if, hourly, intro", { margin: `${nf(hourly.data!.operating_margin * 100, lang, 0)}%` })}
        </p>
        {result.marginMw === null && <p data-testid="whatif-hourly-no-margin">{t("What-if, hourly, no margin")}</p>}
        {limit && <LimitingHourList limit={limit} lang={lang} />}
        {limit && grid && (
          <MonthHourTable
            grid={grid}
            marginMw={limit.marginMw}
            initial={GRID_SIDE[limit.side]}
            cap={cap}
            dots={dots}
            lang={lang}
          />
        )}
        <CurtailmentGrid series={hourly.data!} mods={mods} dots={dots} lang={lang} />
        <CurtailmentDurationView series={hourly.data!} mods={mods} lang={lang} />
        <MonthTable
          months={months}
          caption={t("What-if, hourly, months")}
          sides={["Without", "With"]}
          lang={lang}
          testId="whatif-hourly-duration-table"
        />
        <EChartBox
          build={(colours) =>
            durationOption(
              [
                { values: result.without, color: colours.mute },
                { values: result.with, color: colours.net },
              ],
              result.marginMw,
              MW,
              t("Chart axis, hours of the year", { ns: "workbench-controls" }),
              lang,
              colours,
            )
          }
          deps={[result, lang]}
          label={t("What-if, hourly, duration")}
          height={CURVE_HEIGHT}
          testId="whatif-hourly-duration-chart"
        />
        <CurveKey keys={KEY.filter((k) => k.dashed === false || result.marginMw !== null)} />
        <MonthTable
          months={months}
          caption={t("What-if, hourly, months, with")}
          sides={["With"]}
          lang={lang}
          testId="whatif-hourly-heat-table"
        />
        <HeatMap
          values={result.with}
          window={[0, result.with.length - 1]}
          cursor={cursor}
          cap={cap}
          dots={dots}
          lang={lang}
          label={t("What-if, hourly, heat map")}
          height={HEAT_HEIGHT}
          onPick={setCursor}
        />
      </>
    );
  })();
  if (body === null) return null;
  return (
    <section className="space-y-2" data-testid="whatif-hourly" aria-labelledby={heading}>
      <h4 id={heading} className="font-semibold">
        {t("What-if, hourly")}
      </h4>
      {body}
    </section>
  );
}
