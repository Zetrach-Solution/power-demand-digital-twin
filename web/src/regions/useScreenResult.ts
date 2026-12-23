import { useQueries, useQuery } from "@tanstack/react-query";
import { useMemo } from "react";
import { gridData } from "@/data";
import { useBundle, useFrame, useServesDefaultYear, useYearKey } from "@/data/hooks";
import type { StationStatistic, Variable } from "@/data/types";
import {
  complete,
  screen,
  takesArg,
  yearStatistic,
  type Condition,
  type ScreenResult,
  type Statistic,
} from "@/lib/screen";
import { useScreen } from "@/state/screen";
import { useGrid } from "@/state/store";
import { useDirection } from "@/state/useDirection";

const NONE = new Float32Array(0);

/**
 * PV or total demand at the selected hour: that hour's frame of the variable, asked for only while a condition on it is complete. Undefined while it loads; null when the run serves no frame
 * of the variable, which gives no value, so the condition decides nothing and its stations are counted as not decided.
 */
function useFrameOf(
  variable: Exclude<Variable, "net">,
  hour: number,
  wanted: boolean,
): Float32Array | null | undefined {
  const q = useQuery({
    queryKey: useYearKey()(["frame", hour, variable]),
    queryFn: () => gridData.getFrame(hour, variable),
    enabled: wanted,
    staleTime: Infinity,
    retry: false,
    // As the net-flow frame does: the previous hour's values hold while the next hour loads, so the tag does not blink as the time bar moves.
    placeholderData: (previous) => previous,
  });
  return q.isError ? null : q.data?.values;
}

const wants = (conditions: Condition[], quantity: Condition["quantity"]) =>
  conditions.some((c) => c.quantity === quantity && complete(c) && !yearStatistic(c));

const WIRE: Record<Exclude<Statistic, "hour">, StationStatistic> = {
  largest: "max",
  smallest: "min",
  percentile: "percentile",
  "hours above": "hours_above",
};

/** The query of a complete condition's year statistic: its variable, the statistic's wire name and its number. */
const statisticAsk = (c: Condition) => ({
  variable: c.quantity as Variable,
  stat: WIRE[c.statistic as Exclude<Statistic, "hour">],
  arg: takesArg(c) ? c.arg! : undefined,
});

/**
 * The year statistic of each condition that reads one, in condition order (undefined for any other condition): the served values per unit, undefined while they load, null when the route
 * refuses or answers a length that is not the bundle's, which gives no value, so the condition decides nothing and its stations are counted as not decided. The route answers the latest
 * sealed run, whatever hour the time bar is at, so the values hold still as it moves. The route takes no `fy`: on any other year than the default it is not asked, and every year
 * statistic gives no value, never the default year's values under the selected year's name.
 */
function useYearStatistics(conditions: Condition[], units: number | undefined): (Float64Array | null | undefined)[] {
  const served = useServesDefaultYear();
  const asks = conditions.map((c) => (complete(c) && yearStatistic(c) ? statisticAsk(c) : null));
  const results = useQueries({
    queries: asks.map((a) => ({
      queryKey: ["station-statistics", a?.variable, a?.stat, a?.arg],
      queryFn: () => gridData.getStationStatistics(a!.variable, a!.stat, a!.arg),
      enabled: a !== null && served,
      staleTime: Infinity,
      retry: false,
    })),
  });
  return asks.map((a, j) => {
    const r = results[j]!;
    if (a === null) return undefined;
    if (!served || r.isError) return null;
    if (r.data === undefined) return undefined;
    return units !== undefined && r.data.length !== units ? null : r.data;
  });
}

/**
 * The screen on the map in view: the flags the map marks and the counts the tag states. Each condition reads a served value per station and nothing else: net flow, PV and total demand at
 * the selected hour from that hour's frame of each variable (the map reads the cursor hour only; the time window never changes a value), a year statistic from the station statistics the
 * API serves (null for a station with no stored series, so {w} counts the values received, never a fixed register count), indicative headroom from the served headroom map on the side in
 * view. The counts are over the register stations in the breadcrumb's scope; the flags cover the whole map. Null while no condition is complete.
 */
export function useScreenResult(): ScreenResult | null | undefined {
  const conditions = useScreen((s) => s.conditions);
  const mode = useScreen((s) => s.mode);
  const cursor = useGrid((s) => s.cursor);
  const areas = useGrid((s) => s.areas);
  const direction = useDirection();
  const units = useBundle().data?.units;
  const frame = useFrame(cursor).data;
  const pv = useFrameOf("pv", cursor, wants(conditions, "pv"));
  const demand = useFrameOf("demand", cursor, wants(conditions, "demand"));
  // The headroom map is asked for only while a headroom condition is set; the net-flow map does not otherwise load it. Same key and lifetime as the headroom map's own query, so they share it.
  const headroom = useQuery({
    queryKey: useYearKey()(["headroom-map", direction]),
    queryFn: () => gridData.getHeadroomMap(direction),
    enabled: wants(conditions, "headroom"),
    staleTime: Infinity,
    gcTime: Infinity,
  }).data;
  // At most three conditions: each one's year statistic is held apart, so the result is recomputed only when a served array changes, not on every render.
  const [year0, year1, year2] = useYearStatistics(conditions, units?.length);
  return useMemo(() => {
    if (!units) return undefined;
    const blank = () => Float32Array.from(units, () => Number.NaN);
    const atHour = (values: Float32Array | null | undefined) => (values === null ? blank() : values);
    const years = [year0, year1, year2];
    const values = conditions.map((c, j) => {
      // A year statistic is the station's own year: the time bar's hour does not touch it.
      if (yearStatistic(c)) return years[j] === null ? blank() : years[j];
      switch (c.quantity) {
        case "net":
          return frame?.values;
        case "pv":
          return atHour(pv);
        case "demand":
          return atHour(demand);
        case "headroom":
          return headroom === undefined ? undefined : (headroom?.values ?? NONE);
      }
    });
    return screen(
      conditions,
      mode,
      values,
      units.length,
      (i) => areas.length === 0 || areas.includes(units[i]?.area ?? ""),
    );
  }, [conditions, mode, units, frame, pv, demand, headroom, areas, year0, year1, year2]);
}
