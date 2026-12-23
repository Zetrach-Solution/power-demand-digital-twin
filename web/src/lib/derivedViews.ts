/**
 * The time dock's derived views (#349, slice 2; the Designer's proposal of 2026-11-24, section 3): the day by hour heat map, the duration curve and the daily profile, each computed over the
 * time window from a station's hourly year. Pure functions of the hours, read in a test without a page. An hour with no value is never taken as zero: it is left out of a statistic and drawn
 * blank.
 */

const finite = (v: number | undefined): v is number => v !== undefined && Number.isFinite(v);

/** The window's hours of one series, highest first, then its hours with no value (NaN), so every station's curve has the window's length and a missing hour is a gap at the end. */
export function windowDuration(values: ArrayLike<number>, window: readonly [number, number]): Float32Array {
  const [from, to] = window;
  const out = new Float32Array(to - from + 1);
  let n = 0;
  for (let h = from; h <= to; h++) {
    const v = values[h];
    if (finite(v)) out[n++] = v;
  }
  out.subarray(0, n).sort().reverse();
  out.fill(Number.NaN, n);
  return out;
}

/** The value at fraction `q` of sorted values, interpolated linearly between the two nearest ranks (the common definition, rank (n - 1) q). */
export function quantileSorted(sorted: ArrayLike<number>, q: number): number {
  const n = sorted.length;
  if (n === 0) return Number.NaN;
  const at = (n - 1) * q;
  const lo = Math.floor(at);
  const hi = Math.min(n - 1, lo + 1);
  return sorted[lo]! + (sorted[hi]! - sorted[lo]!) * (at - lo);
}

/** One hour of the day over the window: the mean of its values on the window's days, and their 10th and 90th percentiles; NaN where no day of the window has a value at that hour. */
export interface DailyProfile {
  mean: Float32Array;
  p10: Float32Array;
  p90: Float32Array;
  /** How many values each hour of the day was computed from. */
  count: Uint16Array;
}

/** The daily profile over the window: for each hour of the day (0 to 23), the values at that hour on every day of the window that has one. */
export function dailyProfile(values: ArrayLike<number>, window: readonly [number, number]): DailyProfile {
  const [from, to] = window;
  const byHour: number[][] = Array.from({ length: 24 }, () => []);
  for (let h = from; h <= to; h++) {
    const v = values[h];
    if (finite(v)) byHour[h % 24]!.push(v);
  }
  const mean = new Float32Array(24);
  const p10 = new Float32Array(24);
  const p90 = new Float32Array(24);
  const count = new Uint16Array(24);
  byHour.forEach((vs, i) => {
    count[i] = vs.length;
    if (vs.length === 0) {
      mean[i] = p10[i] = p90[i] = Number.NaN;
      return;
    }
    vs.sort((a, b) => a - b);
    mean[i] = vs.reduce((s, v) => s + v, 0) / vs.length;
    p10[i] = quantileSorted(vs, 0.1);
    p90[i] = quantileSorted(vs, 0.9);
  });
  return { mean, p10, p90, count };
}

/** One period of the window: the mean, lowest and highest of its values and how many there are; NaN where the period has no value. */
export interface PeriodSummary {
  mean: number;
  min: number;
  max: number;
  count: number;
}

/** The window's values in periods: period i runs from hour `starts[i]` up to `starts[i + 1]` (the last to the window's end), clipped to the window. */
export function periodSummary(
  values: ArrayLike<number>,
  window: readonly [number, number],
  starts: readonly number[],
): PeriodSummary[] {
  const [from, to] = window;
  return starts.map((start, i) => {
    const end = Math.min(to, (starts[i + 1] ?? Infinity) - 1);
    let sum = 0;
    let min = Infinity;
    let max = -Infinity;
    let count = 0;
    for (let h = Math.max(from, start); h <= end; h++) {
      const v = values[h];
      if (!finite(v)) continue;
      sum += v;
      min = Math.min(min, v);
      max = Math.max(max, v);
      count++;
    }
    return count === 0
      ? { mean: Number.NaN, min: Number.NaN, max: Number.NaN, count }
      : { mean: sum / count, min, max, count };
  });
}

/** The heat map's cells: one column per day the window touches (from `firstDay`), 24 rows each, hour 0 at the top. A cell outside the window or with no value is NaN. */
export interface HeatCells {
  firstDay: number;
  days: number;
  /** Day-major: the cell of day d (counted from `firstDay`) and hour of day r is `cells[d * 24 + r]`. */
  cells: Float32Array;
}

export function heatCells(values: ArrayLike<number>, window: readonly [number, number]): HeatCells {
  const [from, to] = window;
  const firstDay = Math.floor(from / 24);
  const days = Math.floor(to / 24) - firstDay + 1;
  const cells = new Float32Array(days * 24).fill(Number.NaN);
  for (let h = from; h <= to; h++) {
    const v = values[h];
    if (finite(v)) cells[h - firstDay * 24] = v;
  }
  return { firstDay, days, cells };
}

/** The cell an hour of the year falls in (its column and row), or null where the hour lies outside the cells. */
export function heatCellOf(
  hour: number,
  cells: Pick<HeatCells, "firstDay" | "days">,
): { day: number; row: number } | null {
  const day = Math.floor(hour / 24) - cells.firstDay;
  if (day < 0 || day >= cells.days) return null;
  return { day, row: hour % 24 };
}
