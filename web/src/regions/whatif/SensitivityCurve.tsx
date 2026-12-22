import type { EChartsCoreOption } from "echarts/core";
import { useId } from "react";
import { useTranslation } from "react-i18next";
import { EChartBox } from "@/components/EChartBox";
import type { Lang, ScenarioKpiRow } from "@/data/types";
import type { ChartColours } from "@/lib/chartTheme";
import { nf } from "@/lib/time";
import { curveOf, type CurvePoint } from "./whatIf";

const MW = (kw: number) => kw / 1000;

/** One line of the curve against the project size in MW: a pure option, one axis each way, never a dual axis. */
function lineOption(points: [number, number][], lang: Lang, colours: ChartColours): EChartsCoreOption {
  const label = { color: colours.mute, fontSize: 10, formatter: (v: number) => nf(v, lang, 3) };
  return {
    animation: false,
    grid: { left: 48, right: 16, top: 12, bottom: 24 },
    xAxis: {
      type: "value",
      min: 0,
      axisLine: { lineStyle: { color: colours.line } },
      splitLine: { show: false },
      axisLabel: label,
    },
    yAxis: { type: "value", min: 0, splitLine: { lineStyle: { color: colours.line } }, axisLabel: label },
    series: [
      {
        type: "line",
        silent: true,
        data: points,
        symbolSize: 5,
        lineStyle: { color: colours.accent, width: 1.5 },
        itemStyle: { color: colours.accent },
      },
    ],
  };
}

/** A table of the curve's points, for a screen reader and a phone, then its chart: one KPI against the project size. */
function Curve({
  points,
  value,
  caption,
  unit,
  lang,
  testId,
}: {
  points: CurvePoint[];
  value: (p: CurvePoint) => number | null;
  caption: string;
  unit: string;
  lang: Lang;
  testId: string;
}) {
  const { t } = useTranslation("headroom");
  const drawn = points.flatMap((p) => (value(p) === null ? [] : [[MW(p.sizeKw), value(p)!] as [number, number]]));
  return (
    <div className="space-y-1">
      <table className="w-full text-left text-xs" data-testid={`${testId}-table`}>
        <caption className="text-left font-medium">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">{t("What-if, curve, size")}</th>
            <th scope="col">{unit}</th>
          </tr>
        </thead>
        <tbody>
          {points.map((p) => {
            const size = nf(MW(p.sizeKw), lang, 3);
            const v = value(p);
            return (
              <tr key={p.percent} data-testid="whatif-curve-point" data-percent={p.percent}>
                <th scope="row" className="font-normal">
                  {p.percent === 100 ? t("What-if, curve, entered", { size }) : size}
                </th>
                <td>{v === null ? "" : nf(v, lang, 0)}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
      <EChartBox
        build={(colours) => lineOption(drawn, lang, colours)}
        deps={[JSON.stringify(drawn), lang]}
        label={caption}
        height={120}
        testId={`${testId}-chart`}
      />
    </div>
  );
}

/**
 * The sensitivity curve of a succeeded run at the station (#1544): the same project at the sizes `pddt_scenarios.engine.sweep` ran, as overload hours and, when
 * any point has some, curtailed energy and a flexible load's curtailed energy (#1681) in MWh, each against the project size in MW. No mark says a size fits:
 * the curve is figures only.
 */
export function SensitivityCurve({
  rows,
  station,
  sizeKw,
  lang,
}: {
  rows: ScenarioKpiRow[];
  station: string;
  sizeKw: number;
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const heading = useId();
  const points = curveOf(rows, station, sizeKw);
  const curtailed = points?.some((p) => (p.curtailedKwh ?? 0) > 0) ?? false;
  const loadCurtailed = points?.some((p) => (p.loadCurtailedKwh ?? 0) > 0) ?? false;
  return (
    <section className="space-y-2" data-testid="whatif-curve" aria-labelledby={heading}>
      <h4 id={heading} className="font-semibold">
        {t("What-if, curve")}
      </h4>
      {points === null ? (
        <p data-testid="whatif-curve-none">{t("What-if, curve, none")}</p>
      ) : (
        <>
          <p className="text-xs text-mute">{t("What-if, curve, intro")}</p>
          <Curve
            points={points}
            value={(p) => p.overloadHours}
            caption={t("What-if, curve, overload")}
            unit={t("What-if, unit, hours")}
            lang={lang}
            testId="whatif-curve-overload"
          />
          {curtailed && (
            <Curve
              points={points}
              value={(p) => (p.curtailedKwh === null ? null : p.curtailedKwh / 1000)}
              caption={t("What-if, curve, curtailed")}
              unit={t("What-if, unit, energy, large")}
              lang={lang}
              testId="whatif-curve-curtailed"
            />
          )}
          {loadCurtailed && (
            <Curve
              points={points}
              value={(p) => (p.loadCurtailedKwh === null ? null : p.loadCurtailedKwh / 1000)}
              caption={t("What-if, curve, flexible")}
              unit={t("What-if, unit, energy, large")}
              lang={lang}
              testId="whatif-curve-flexible"
            />
          )}
        </>
      )}
    </section>
  );
}
