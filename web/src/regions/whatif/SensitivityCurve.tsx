import type { EChartsCoreOption } from "echarts/core";
import { useId } from "react";
import { useTranslation } from "react-i18next";
import { EChartBox } from "@/components/EChartBox";
import type { Lang, ScenarioKpiRow } from "@/data/types";
import type { ChartColours } from "@/lib/chartTheme";
import { nf } from "@/lib/time";
import { MW as MW_UNIT } from "@/lib/units";
import { curveOf, efficiencyOf, type CurvePoint, type EfficiencyPoint } from "./whatIf";

const MW = (kw: number) => kw / 1000;

/**
 * One line of the curve against the project size: a pure option, one axis each way, never a dual axis, each naming its unit (IA rule 3), the size's
 * centred under its tick labels and the value's above its axis.
 */
export function lineOption(
  points: [number, number][],
  xUnit: string,
  yUnit: string,
  lang: Lang,
  colours: ChartColours,
): EChartsCoreOption {
  const label = { color: colours.mute, fontSize: 10, formatter: (v: number) => nf(v, lang, 3) };
  const nameTextStyle = { color: colours.mute, fontSize: 10 };
  return {
    animation: false,
    grid: { left: 48, right: 16, top: 24, bottom: 36 },
    xAxis: {
      type: "value",
      min: 0,
      name: xUnit,
      nameLocation: "middle",
      nameGap: 22,
      nameTextStyle,
      axisLine: { lineStyle: { color: colours.line } },
      splitLine: { show: false },
      axisLabel: label,
    },
    yAxis: {
      type: "value",
      min: 0,
      name: yUnit,
      nameGap: 8,
      nameTextStyle,
      splitLine: { lineStyle: { color: colours.line } },
      axisLabel: label,
    },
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
        build={(colours) => lineOption(drawn, MW_UNIT, unit, lang, colours)}
        deps={[JSON.stringify(drawn), unit, lang]}
        label={caption}
        height={144}
        testId={`${testId}-chart`}
      />
    </div>
  );
}

/** The efficiency sensitivity's columns: the KPI's "What-if, kpi" row, its unit row and its value in that unit. */
const EFFICIENCY_COLUMNS: [string, string, (p: EfficiencyPoint) => number | null][] = [
  ["overload_hours", "What-if, unit, hours", (p) => p.overloadHours],
  ["overload_energy_kwh", "What-if, unit, energy, large", (p) => (p.overloadKwh === null ? null : MW(p.overloadKwh))],
  ["reverse_flow_hours", "What-if, unit, hours", (p) => p.reverseHours],
  [
    "curtailed_energy_kwh",
    "What-if, unit, energy, large",
    (p) => (p.curtailedKwh === null ? null : MW(p.curtailedKwh)),
  ],
];

/**
 * The efficiency sensitivity of a run with added storage (#1785): one row per efficiency `pddt_scenarios.engine.one_at_a_time` ran, the one entered marked as
 * the curve marks its size. A table only, no chart, and no verdict on any efficiency.
 */
function EfficiencyTable({ points, lang }: { points: EfficiencyPoint[]; lang: Lang }) {
  const { t } = useTranslation("headroom");
  return (
    <div className="space-y-1">
      <p className="text-xs text-mute">{t("What-if, efficiency sensitivity, intro")}</p>
      <table className="w-full text-left text-xs" data-testid="whatif-efficiency-table">
        <caption className="text-left font-medium">{t("What-if, efficiency sensitivity")}</caption>
        <thead>
          <tr>
            <th scope="col">{t("What-if, efficiency")}</th>
            {EFFICIENCY_COLUMNS.map(([kpi, unit]) => (
              <th key={kpi} scope="col">
                {t("What-if, efficiency sensitivity, column", { kpi: t(`What-if, kpi, ${kpi}`), unit: t(unit) })}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {points.map((p) => {
            const efficiency = `${nf(p.percent, lang, 0)}%`;
            return (
              <tr key={p.percent} data-testid="whatif-efficiency-point" data-percent={p.percent}>
                <th scope="row" className="font-normal">
                  {p.entered ? t("What-if, efficiency sensitivity, entered", { efficiency }) : efficiency}
                </th>
                {EFFICIENCY_COLUMNS.map(([kpi, , value]) => {
                  const v = value(p);
                  return <td key={kpi}>{v === null ? "" : nf(v, lang, kpi.endsWith("_kwh") ? 1 : 0)}</td>;
                })}
              </tr>
            );
          })}
        </tbody>
      </table>
    </div>
  );
}

/**
 * The sensitivity curve of a succeeded run at the station (#1544): the same project at the sizes `pddt_scenarios.engine.sweep` ran, as overload hours and, when
 * any point has some, curtailed energy and a flexible load's curtailed energy (#1681) in MWh, each against the project size in MW. No mark says a size fits:
 * the curve is figures only. Under it, for a run with added storage entered at `efficiency`, the efficiency sensitivity's table (#1785).
 */
export function SensitivityCurve({
  rows,
  station,
  sizeKw,
  efficiency,
  lang,
}: {
  rows: ScenarioKpiRow[];
  station: string;
  sizeKw: number;
  efficiency: number | undefined;
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const heading = useId();
  const points = curveOf(rows, station, sizeKw);
  const efficiencies = efficiencyOf(rows, station, efficiency);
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
      {efficiencies && <EfficiencyTable points={efficiencies} lang={lang} />}
    </section>
  );
}
