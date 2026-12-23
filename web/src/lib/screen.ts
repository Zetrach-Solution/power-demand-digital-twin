// The screen (docs/design/spec-screening.md, #317): a condition the member types about each station's own value, and the map shows which stations meet it. It is a line drawn on an
// estimate, never an order: nothing here sorts, ranks or compares one station with another, and every value it reads is a served one.

/** The quantities this build can screen on: the ones the API serves per station. The order is the scope bar's. */
export type Quantity = "net" | "pv" | "demand" | "headroom";
/**
 * The statistic of a station's own year that a condition on net flow, PV or total demand reads: the value at the selected hour (that hour's served frame), or a year statistic the API serves
 * per station (GET /v1/station-statistics): the largest or the smallest hourly value, a percentile of its own hours, or the hours above a value. None is computed in the browser. Indicative
 * headroom has one statistic, its served screening value on the side in view, and ignores this field.
 */
export type Statistic = "hour" | "largest" | "smallest" | "percentile" | "hours above";
export type Operator = "above" | "below" | "between" | "at least" | "at most";
export const QUANTITIES: readonly Quantity[] = ["net", "pv", "demand", "headroom"];
export const STATISTICS: readonly Statistic[] = ["hour", "largest", "smallest", "percentile", "hours above"];
export const OPERATORS: readonly Operator[] = ["above", "below", "between", "at least", "at most"];
export const MAX_CONDITIONS = 3;

export interface Condition {
  quantity: Quantity;
  op: Operator;
  /** The member's value in MW (in hours for the hours above a value); null until one is typed (there is no default), and then the condition screens nothing. */
  value: number | null;
  /** The upper value of "between"; null until typed. */
  high: number | null;
  statistic: Statistic;
  /** The statistic's own number, typed by the member: p for a percentile, or the value in MW the hours are above. Null until typed, and for every other statistic. */
  arg: number | null;
}
export type Mode = "all" | "any";

/** Whether a condition reads a year statistic: its values are the station's own year, served once, and do not move with the time bar. A headroom condition never does. */
export const yearStatistic = (c: Condition) => c.quantity !== "headroom" && c.statistic !== "hour";

/** Whether the condition's statistic takes a number of its own: p for a percentile, the value the hours are above. */
export const takesArg = (c: Condition) =>
  yearStatistic(c) && (c.statistic === "percentile" || c.statistic === "hours above");

/** A condition is complete when every value it needs is typed, the statistic's own number included; an incomplete one screens nothing. */
export const complete = (c: Condition) =>
  c.value !== null && (c.op !== "between" || c.high !== null) && (!takesArg(c) || c.arg !== null);

/** Whether a station's own value meets one condition. "Between" includes both ends, in either order of the two values. */
export function meets(c: Condition, v: number): boolean {
  const a = c.value!;
  switch (c.op) {
    case "above":
      return v > a;
    case "below":
      return v < a;
    case "at least":
      return v >= a;
    case "at most":
      return v <= a;
    case "between": {
      const b = c.high!;
      return v >= Math.min(a, b) && v <= Math.max(a, b);
    }
  }
}

export interface ScreenResult {
  /** Per unit in unit order: decided and within the screen. Never ordered, never ranked. */
  flags: boolean[];
  /** Decided stations in the scope that are within the screen. */
  n: number;
  /** Decided stations in the scope: the denominator. A station with a value missing for a statistic it needs is not in it. */
  w: number;
  /** Stations in the scope that are not decided because a value is missing. */
  k: number;
  /** Stations in the scope: w + k. */
  total: number;
  /**
   * A condition's statistic has no value at any station (the route refused, or answered with none): the tag says so in place of a count, and the map and its key are left as they are
   * with no screen. The flags are then all false and the counts are not stated.
   */
  noValues: boolean;
}

/**
 * The screen over every unit. `values[j]` is the served value per unit (unit order) for condition j; a non-finite value is no value, never zero. Only complete conditions count; with none, null.
 * Under "all" a station is decided when it has a value for every condition, and is within the screen when it meets all of them. Under "any" it is decided when it meets at least one
 * condition on a value, or has a value for every condition and meets none (the Validator's rule of 2026-11-17). `inScope` is the breadcrumb's scope, which counts; the flags cover the whole map.
 */
export function screen(
  conditions: Condition[],
  mode: Mode,
  values: (ArrayLike<number> | undefined)[],
  units: number,
  inScope: (index: number) => boolean,
): ScreenResult | null {
  const live = conditions.flatMap((c, j) => (complete(c) ? [{ c, v: values[j] }] : []));
  if (live.length === 0 || live.some((l) => l.v === undefined)) return null;
  const flags = new Array<boolean>(units).fill(false);
  if (live.some(({ v }) => !Array.prototype.some.call(v!, (x: number) => Number.isFinite(x))))
    return { flags, n: 0, w: 0, k: 0, total: 0, noValues: true };
  let n = 0;
  let w = 0;
  let total = 0;
  for (let i = 0; i < units; i++) {
    let missing = false;
    let met = 0;
    for (const { c, v } of live) {
      const x = v![i]!;
      if (!Number.isFinite(x)) missing = true;
      else if (meets(c, x)) met++;
    }
    const decided = mode === "all" ? !missing : met > 0 || !missing;
    const within = decided && (mode === "all" ? met === live.length : met > 0);
    flags[i] = within;
    if (!inScope(i)) continue;
    total++;
    if (!decided) continue;
    w++;
    if (within) n++;
  }
  return { flags, n, w, k: total - w, total, noValues: false };
}

/**
 * The typed value, in MW: any number, negative, zero or positive; an empty or invalid entry is null. The text is NFKC-normalised first, as search and the datasets fold it, so full-width
 * digits, commas and minus signs typed with a Japanese IME read as their ASCII forms.
 */
export function parseValue(text: string): number | null {
  const t = text.normalize("NFKC").trim().replace(/,/g, "").replace("−", "-");
  if (!/^-?\d+(\.\d+)?$/.test(t)) return null;
  const v = Number(t);
  return Number.isFinite(v) ? v : null;
}

/**
 * The statistic's own number as typed, or null. For a percentile, a whole number from 1 to 99. For the hours above a value, a plain decimal in MW of at most seven whole and six decimal
 * digits and at most 1,000,000 either way: what the API accepts, so a number the member types is never one it refuses. Full-width input is NFKC-normalised first, as in parseValue.
 */
export function parseArg(statistic: Statistic, text: string): number | null {
  const t = text.normalize("NFKC").trim().replace(/,/g, "").replace("−", "-");
  if (statistic === "percentile") {
    if (!/^\d{1,2}$/.test(t)) return null;
    const p = Number(t);
    return p >= 1 && p <= 99 ? p : null;
  }
  if (statistic !== "hours above" || !/^-?\d{1,7}(\.\d{1,6})?$/.test(t)) return null;
  const x = Number(t);
  return Math.abs(x) <= 1_000_000 ? x : null;
}

/** The flags the map marks when a mark and a screen are both set: a station is marked when it meets both. With one set, its flags; with neither, none. */
export function combineMarks(a: boolean[] | undefined, b: boolean[] | undefined): boolean[] | undefined {
  if (!a) return b;
  if (!b) return a;
  return a.map((x, i) => x && b[i] === true);
}

// The screen in the address (?screen=), so a link reopens it: the mode, then each condition as quantity~operator~value~high, joined by "!". A value not typed is empty. A year statistic adds
// ~statistic~its number; a condition at the selected hour has no such part, so a link made before the year statistics reopens as it was.
const OP_CODE: Record<Operator, string> = {
  above: "gt",
  below: "lt",
  between: "bt",
  "at least": "ge",
  "at most": "le",
};
const CODE_OP = Object.fromEntries(Object.entries(OP_CODE).map(([k, v]) => [v, k])) as Record<string, Operator>;
const STAT_CODE: Record<Exclude<Statistic, "hour">, string> = {
  largest: "max",
  smallest: "min",
  percentile: "pct",
  "hours above": "hrs",
};
const CODE_STAT = Object.fromEntries(Object.entries(STAT_CODE).map(([k, v]) => [v, k])) as Record<string, Statistic>;

export function encodeScreen(conditions: Condition[], mode: Mode): string {
  if (conditions.length === 0) return "";
  const part = (c: Condition) =>
    [
      c.quantity,
      OP_CODE[c.op],
      c.value ?? "",
      c.op === "between" ? (c.high ?? "") : "",
      ...(yearStatistic(c)
        ? [STAT_CODE[c.statistic as Exclude<Statistic, "hour">], takesArg(c) ? (c.arg ?? "") : ""]
        : []),
    ].join("~");
  return [mode, ...conditions.map(part)].join("!");
}

export function decodeScreen(text: string | null): { conditions: Condition[]; mode: Mode } {
  const [head, ...rest] = (text ?? "").split("!");
  const mode: Mode = head === "any" ? "any" : "all";
  const conditions = rest.slice(0, MAX_CONDITIONS).flatMap((p): Condition[] => {
    const [q, o, v, h, s, a] = p.split("~");
    if (!QUANTITIES.includes(q as Quantity) || !o || !(o in CODE_OP)) return [];
    if (s !== undefined && (q === "headroom" || !Object.hasOwn(CODE_STAT, s))) return [];
    const op = CODE_OP[o]!;
    const statistic = s === undefined ? "hour" : CODE_STAT[s]!;
    return [
      {
        quantity: q as Quantity,
        op,
        value: parseValue(v ?? ""),
        high: op === "between" ? parseValue(h ?? "") : null,
        statistic,
        arg: parseArg(statistic, a ?? ""),
      },
    ];
  });
  return { conditions, mode };
}
