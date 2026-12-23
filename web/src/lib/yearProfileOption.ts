import type { EChartsCoreOption } from "echarts/core";
import type { Lang } from "@/data/types";
import type { ChartColours } from "@/lib/chartTheme";
import { niceTicks } from "@/lib/ticks";
import { nf } from "@/lib/time";
import { MW } from "@/lib/units";
import type { DailyBand } from "@/lib/yearBand";

/** The top of the value axis: the last round tick within the largest daily maximum (a value above it is drawn at the top, as before). */
export function profileTop(band: DailyBand): number {
  let m = 0;
  for (const v of band.max) if (Number.isFinite(v) && v > m) m = v;
  const ticks = niceTicks(0, m > 0 ? m : 1, 3);
  return ticks[ticks.length - 1] ?? (m > 0 ? m : 1);
}

/**
 * The year profile of docs/design/spec-shell-control.md section 8 as a chart option: the daily minimum to maximum as a tinted band (a transparent base and a stacked range), the daily
 * median as a line, and a ringed point at the lowest hour, on a value axis in MW floored at zero. No peak mark, no maximum label and no project-size line: that is the whole option.
 * A pure function of its inputs, so it is read in a test without a chart library or a page.
 */
export function yearProfileOption(input: {
  band: DailyBand;
  lowestHour: number;
  lowValue: number;
  lang: Lang;
  colours: ChartColours;
}): EChartsCoreOption {
  const { band, lowestHour, lowValue, lang, colours } = input;
  const days = band.min.length;
  const top = profileTop(band);
  const ticks = niceTicks(0, top, 3);
  const step = ticks.length > 1 ? ticks[1]! - ticks[0]! : top;
  const clamp = (v: number) => Math.min(Math.max(v, 0), top);
  const lowDay = Math.min(days - 1, Math.floor(lowestHour / 24));
  const finite = (d: number) => Number.isFinite(band.max[d]!);
  const base: (number | null)[] = [];
  const range: (number | null)[] = [];
  const median: (number | null)[] = [];
  for (let d = 0; d < days; d++) {
    base.push(finite(d) ? clamp(band.min[d]!) : null);
    range.push(finite(d) ? clamp(band.max[d]!) - clamp(band.min[d]!) : null);
    median.push(finite(d) ? clamp(band.median[d]!) : null);
  }
  const mid = Math.round((days - 1) / 2);
  // The band holds one entry a day of the series, so the year's hours are its days times 24.
  const hourOfDay = (d: number) => nf(Math.round((d / Math.max(1, days - 1)) * days * 24), lang, 0);
  const none = { silent: true, symbol: "none", animation: false } as const;
  return {
    animation: false,
    // The unit stands at the top left of the chart, flush with the card heading (a title of the chart, not the name of the axis, which hangs from the axis line).
    title: {
      text: MW,
      left: 0,
      top: 0,
      padding: 0,
      textStyle: { color: colours.mute, fontSize: 10, fontWeight: "normal" },
    },
    grid: { left: 40, right: 16, top: 16, bottom: 20 },
    xAxis: {
      type: "category",
      data: Array.from({ length: days }, (_, d) => d),
      boundaryGap: false,
      axisLine: { lineStyle: { color: colours.line } },
      axisTick: { show: false },
      axisLabel: {
        color: colours.mute,
        fontSize: 10,
        interval: (index: number) => index === 0 || index === mid || index === days - 1,
        formatter: (v: string) => hourOfDay(Number(v)),
        hideOverlap: false,
      },
    },
    yAxis: {
      type: "value",
      min: 0,
      max: top,
      interval: step,
      axisLine: { show: false },
      axisTick: { show: false },
      splitLine: { show: false },
      axisLabel: { color: colours.mute, fontSize: 10, formatter: (v: number) => nf(v, lang, 0) },
    },
    series: [
      { ...none, id: "band-base", type: "line", stack: "band", data: base, lineStyle: { opacity: 0 }, z: 1 },
      {
        ...none,
        id: "band",
        type: "line",
        stack: "band",
        data: range,
        lineStyle: { opacity: 0 },
        areaStyle: { color: colours.accentWash },
        z: 1,
      },
      { ...none, id: "median", type: "line", data: median, lineStyle: { color: colours.ink, width: 1.5 }, z: 2 },
      {
        id: "lowest",
        type: "scatter",
        silent: true,
        animation: false,
        data: [[lowDay, clamp(lowValue)]],
        symbolSize: 6,
        itemStyle: { color: "rgba(0,0,0,0)", borderColor: colours.ink, borderWidth: 1.5 },
        z: 3,
      },
    ],
  };
}
