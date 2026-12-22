import type { EChartsCoreOption } from "echarts/core";
import { useId, useMemo } from "react";
import { useTranslation } from "react-i18next";
import { EChartBox } from "@/components/EChartBox";
import { HeatMap } from "@/components/HeatMap";
import { ApiError } from "@/data/api";
import { useHeadroom, useScenarioHourly, useYear } from "@/data/hooks";
import { HOURS, type Lang, type ScenarioBaseCase, type ScenarioRunListed } from "@/data/types";
import type { ChartColours } from "@/lib/chartTheme";
import { sampleCurve } from "@/lib/curveOption";
import { windowDuration } from "@/lib/derivedViews";
import { START, hourParts, nf } from "@/lib/time";
import { MW } from "@/lib/units";
import { useMapScale } from "@/regions/MapRegion";
import { useGrid } from "@/state/store";
import { hourlyWithProject, limitingHour, monthlyExtremes, type LimitingHour, type MonthExtremes } from "./whatIf";

const YEAR = [0, HOURS - 1] as const;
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

/** The duration curve of net flow without and with the project over the year, the operating margin drawn either way when there is one. */
function durationOption(
  without: Float32Array,
  withProject: Float32Array,
  marginMw: number | null,
  lang: Lang,
  colours: ChartColours,
): EChartsCoreOption {
  const line = (values: Float32Array) =>
    sampleCurve(windowDuration(values, YEAR), CURVE_POINTS).map((v, i) => [
      Math.round((i / (CURVE_POINTS - 1)) * (HOURS - 1)) + 1,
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
              [HOURS, m],
            ],
            colours.ink,
            true,
          ),
        );
  return {
    animation: false,
    grid: { left: 48, right: 16, top: 16, bottom: 24 },
    xAxis: {
      type: "value",
      min: 1,
      max: HOURS,
      axisLine: { lineStyle: { color: colours.line } },
      splitLine: { show: false },
      axisLabel: { ...label, formatter: (v: number) => nf(v, lang, 0) },
    },
    yAxis: { type: "value", name: MW, splitLine: { lineStyle: { color: colours.line } }, axisLabel: label },
    series: [series(line(without), colours.mute), series(line(withProject), colours.net), ...margins],
  };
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
  const cell = (v: number) => (Number.isFinite(v) ? nf(v, lang, 2) : "");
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
              {month.format(new Date(START + m.firstHour * HOUR_MS))}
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

/** The side as the headroom rows name it: the forward side is added load's, the reverse side added generation's. */
const SIDE_ROW = { forward: "Headroom, side, load", reverse: "Headroom, side, reverse flow" } as const;

/**
 * The limiting hour (#1625) as a short list: the side of the margin, the date and hour, the flows there, the margin on that side, the distance to it left
 * or past, and the first hour past it or a line that says none is. Never called headroom: one thermal limit, screened.
 */
function LimitingHourList({ limit, lang }: { limit: LimitingHour; lang: Lang }) {
  const { t } = useTranslation("headroom");
  const mw = (v: number) => `${nf(v, lang, 2)} ${MW}`;
  const at = (hour: number) => t("What-if, limiting, at", hourParts(hour, lang));
  const signed = limit.side === "forward" ? limit.marginMw : -limit.marginMw;
  const rows: [string, string][] = [
    [t("What-if, limiting, side"), t(SIDE_ROW[limit.side])],
    [t("What-if, limiting, hour"), at(limit.hour)],
    [t("What-if, limiting, without"), mw(limit.withoutMw)],
    [t("What-if, limiting, with"), mw(limit.withMw)],
    [t("What-if, hourly, margin"), mw(signed)],
    [
      t("What-if, limiting, distance"),
      t(limit.slackMw < 0 ? "What-if, limiting, past" : "What-if, limiting, left", {
        value: mw(Math.abs(limit.slackMw)),
      }),
    ],
    [
      t("What-if, limiting, first past"),
      limit.firstPastHour === null ? t("What-if, limiting, never past") : at(limit.firstPastHour),
    ],
  ];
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

/** True for the hourly route's 404 `not_served`: the run holds more stations than its hours are served for. */
const notServed = (e: unknown) =>
  e instanceof ApiError && e.status === 404 && (e.body as { code?: unknown } | undefined)?.code === "not_served";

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
  lang,
}: {
  runId: string;
  station: string;
  served: ScenarioBaseCase | undefined;
  run: ScenarioRunListed["base_case"] | undefined;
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
        ? hourlyWithProject({ net: year.data.net, baseCase: served, capacityMw }, { ...hourly.data, baseCase: run })
        : undefined,
    [hourly.data, year.data, served, run, capacityMw],
  );
  const months = useMemo(() => (result ? monthlyExtremes(result.without, result.with) : []), [result]);
  const limit = useMemo(() => (result ? limitingHour(result) : null), [result]);

  const body = (() => {
    if (notServed(hourly.error))
      return <p data-testid="whatif-hourly-not-served">{t("What-if, hourly, not served")}</p>;
    // A 409 (not ready) or any other refusal draws nothing; so does the year while it loads, and a run the member's list does not hold yet.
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
        <MonthTable
          months={months}
          caption={t("What-if, hourly, months")}
          sides={["Without", "With"]}
          lang={lang}
          testId="whatif-hourly-duration-table"
        />
        <EChartBox
          build={(colours) => durationOption(result.without, result.with, result.marginMw, lang, colours)}
          deps={[result, lang]}
          label={t("What-if, hourly, duration")}
          height={CURVE_HEIGHT}
          testId="whatif-hourly-duration-chart"
        />
        <ul className="flex flex-wrap gap-x-3 text-xs text-mute" aria-hidden="true">
          {KEY.filter((k) => k.dashed === false || result.marginMw !== null).map((k) => (
            <li key={k.row} className="flex items-center gap-1">
              <span
                className="inline-block w-4"
                style={{ borderTop: `${k.dashed ? 1 : 2}px ${k.dashed ? "dashed" : "solid"} hsl(var(${k.token}))` }}
              />
              {t(k.row)}
            </li>
          ))}
        </ul>
        <MonthTable
          months={months}
          caption={t("What-if, hourly, months, with")}
          sides={["With"]}
          lang={lang}
          testId="whatif-hourly-heat-table"
        />
        <HeatMap
          values={result.with}
          window={YEAR}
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
