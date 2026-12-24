import type { EChartsCoreOption } from "echarts/core";
import { useId } from "react";
import { useTranslation } from "react-i18next";
import { EChartBox } from "@/components/EChartBox";
import type { Lang, ScenarioKpiRow } from "@/data/types";
import type { ChartColours } from "@/lib/chartTheme";
import { nf } from "@/lib/time";
import { tornadoOf, type Modification, type Tornado as TornadoOfRun } from "./whatIf";

/** The measure in the unit the tab shows it in: hours as they are, curtailed energy in MWh. */
const shown = (measure: TornadoOfRun["measure"], v: number) => (measure === "overload_hours" ? v : v / 1000);

/**
 * The tornado as a pure option: one horizontal bar per input from its lower to its higher value, widest at the top, an invisible stacked bar holding each
 * one's start, and a tick at the run's own value. One value axis, never a dual axis, named by the measure's `unit` under its tick labels (IA rule 3).
 */
export function tornadoOption(
  tornado: TornadoOfRun,
  labels: string[],
  unit: string,
  lang: Lang,
  colours: ChartColours,
): EChartsCoreOption {
  const spans = tornado.bars.map((b) => {
    const v = [b.low, b.high, b.entered].flatMap((x) => (x === null ? [] : [shown(tornado.measure, x)]));
    return [Math.min(...v), Math.max(...v)] as const;
  });
  const label = { color: colours.mute, fontSize: 10 };
  return {
    animation: false,
    grid: { left: 8, right: 16, top: 8, bottom: 24, containLabel: true },
    xAxis: {
      type: "value",
      name: unit,
      nameLocation: "middle",
      nameGap: 22,
      nameTextStyle: label,
      axisLine: { lineStyle: { color: colours.line } },
      splitLine: { lineStyle: { color: colours.line } },
      axisLabel: { ...label, formatter: (v: number) => nf(v, lang, 0) },
    },
    yAxis: { type: "category", inverse: true, data: labels, axisLabel: label, axisTick: { show: false } },
    series: [
      { type: "bar", stack: "span", silent: true, itemStyle: { color: "transparent" }, data: spans.map(([lo]) => lo) },
      {
        type: "bar",
        stack: "span",
        silent: true,
        barMaxWidth: 16,
        itemStyle: { color: colours.accent },
        data: spans.map(([lo, hi]) => hi - lo),
      },
      {
        type: "scatter",
        silent: true,
        symbol: "rect",
        symbolSize: [2, 20],
        itemStyle: { color: colours.ink },
        data: tornado.bars.map((b, i) => [shown(tornado.measure, b.entered), labels[i]]),
      },
    ],
  };
}

/**
 * The input sensitivity of a succeeded run at the station (#1821): each input moved alone to a stated low and high point, as a table and then a tornado, the
 * bars ordered by the width of their swing at this station. Figures only: no verdict, no recommendation and no ranking. Nothing when the run has fewer than two
 * inputs moved.
 */
export function Tornado({
  rows,
  station,
  mods,
  lang,
}: {
  rows: ScenarioKpiRow[];
  station: string;
  mods: Modification[];
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const heading = useId();
  const tornado = tornadoOf(rows, station, mods);
  if (!tornado) return null;
  const caption = t(
    tornado.measure === "overload_hours"
      ? "What-if, tornado, measure, overload"
      : "What-if, tornado, measure, curtailed",
  );
  const labels = tornado.bars.map((b) => t(`What-if, tornado, input, ${b.input}`));
  const unit = t(tornado.measure === "overload_hours" ? "What-if, unit, hours" : "What-if, unit, energy, large");
  const digits = tornado.measure === "overload_hours" ? 0 : 1;
  const cell = (v: number | null) => (v === null ? "" : nf(shown(tornado.measure, v), lang, digits));
  return (
    <section className="space-y-2" data-testid="whatif-tornado" aria-labelledby={heading}>
      <h4 id={heading} className="font-semibold">
        {t("What-if, tornado")}
      </h4>
      <p className="text-xs text-mute">{t("What-if, tornado, intro")}</p>
      <table className="w-full text-left text-xs" data-testid="whatif-tornado-table">
        <caption className="text-left font-medium">{caption}</caption>
        <thead>
          <tr>
            <th scope="col">{t("What-if, assumptions, item")}</th>
            <th scope="col">{t("What-if, tornado, low")}</th>
            <th scope="col">{t("What-if, tornado, high")}</th>
            <th scope="col">{t("What-if, tornado, entered")}</th>
          </tr>
        </thead>
        <tbody>
          {tornado.bars.map((b, i) => (
            <tr key={b.input} data-testid="whatif-tornado-bar" data-input={b.input} data-swing={b.swing}>
              <th scope="row" className="font-normal">
                {labels[i]}
              </th>
              <td>{cell(b.low)}</td>
              <td>{cell(b.high)}</td>
              <td>{cell(b.entered)}</td>
            </tr>
          ))}
        </tbody>
      </table>
      <EChartBox
        build={(colours) => tornadoOption(tornado, labels, unit, lang, colours)}
        deps={[JSON.stringify(tornado), labels.join("\n"), unit, lang]}
        label={caption}
        height={32 + 28 * tornado.bars.length}
        testId="whatif-tornado-chart"
      />
    </section>
  );
}
