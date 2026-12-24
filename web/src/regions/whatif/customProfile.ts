// Relative imports: the fixture (src/data/fixture.ts), which node scripts load as well, reads `fiscalYearHours` and the bounds from here.
import { ApiError } from "../../data/api";
import BOUNDS from "../../data/scenarioBounds.json" with { type: "json" };

// An added load's custom profile from the developer's own file (#1930): the rules the form reads a CSV by before Run, and the API's per-hour refusals
// (#1911) mapped back to the file's rows. The bounds are the API's (scenarioBounds.json, from dt/api/openapi.yaml); its 422 stays the authority (decision 0081).

/** The API's bounds on `shape_kw`, or on a store's `schedule_kw` (#1968): each hour's value and the longest list. */
export interface ShapeBounds {
  minimum: number;
  maximum: number;
  maxItems: number;
}
export const SHAPE_BOUNDS: ShapeBounds = BOUNDS.add_load.shape_kw;
/** A storage operating schedule's bounds (#1968): a discharge is below zero, so its values are signed. */
export const SCHEDULE_BOUNDS: ShapeBounds = BOUNDS.add_storage.schedule_kw;
/** A price curve's bounds (#2048), in yen per kWh: a price may be below zero, so it is read `signed`, within these bounds. */
export const PRICE_BOUNDS: ShapeBounds = BOUNDS.add_storage.price_yen_per_kwh;

/** The largest file the form reads, in bytes: 32 bytes per hour of the API's longest profile. A reversible bound of the form, derived from the API's. */
export const fileBytesMax = (b: ShapeBounds = SHAPE_BOUNDS) => b.maxItems * 32;

/** The hours of fiscal year `fy`, 1 April to the next 1 April, as `pddt_scenarios.spec._fiscal_year_hours` counts them. */
export const fiscalYearHours = (fy: number) => (24 * (Date.UTC(fy + 1, 3, 1) - Date.UTC(fy, 3, 1))) / 86_400_000;

/** The most rows a problem list names, as the API's ERRORS_MAX caps its errors; one "more" row follows. */
export const PROBLEMS_MAX = 20;

export type ProfileRule = "number" | "columns" | "below" | "above" | "count" | "zero" | "size" | "more" | "refused";
/** One problem of a file: its line in the file from 1, the header counted (null for the whole file), its rule, and the count the rule names. */
export interface ProfileProblem {
  row: number | null;
  rule: ProfileRule;
  count?: number;
}

/** A file read: the hourly values, whether its first line was a header, and its peak hour (from 0); or its problems. */
export type ParsedProfile =
  { shape_kw: number[]; header: boolean; peakHour: number } | { problems: ProfileProblem[]; header: boolean };

const NUMBER = /^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$/;
const SEPARATOR = /[,;\t]/;
const BOM = 0xfeff;

/** The list cut at PROBLEMS_MAX, with one "more" row naming the rest. */
const capped = (all: ProfileProblem[]): ProfileProblem[] =>
  all.length <= PROBLEMS_MAX
    ? all
    : [...all.slice(0, PROBLEMS_MAX), { row: null, rule: "more", count: all.length - PROBLEMS_MAX }];

/**
 * A CSV of one value per line as `shape_kw`: UTF-8 with any BOM stripped, LF or CRLF, a first line that is not a number read as a header, a decimal point,
 * trailing empty lines ignored. Each line's problem names its line; the count and a profile never above zero are the whole file's, listed first.
 * `signed` reads a storage operating schedule (#1968) instead, a charge above zero and a discharge below it, within its own bounds (`SCHEDULE_BOUNDS`): its
 * whole-file rule is a schedule zero in every hour, and its peak hour is the largest charge or discharge.
 */
export function parseLoadProfile(
  text: string,
  hours: number,
  { signed = false, bounds = signed ? SCHEDULE_BOUNDS : SHAPE_BOUNDS }: { signed?: boolean; bounds?: ShapeBounds } = {},
): ParsedProfile {
  const lines = (text.charCodeAt(0) === BOM ? text.slice(1) : text).split(/\r?\n/);
  while (lines.length > 0 && lines[lines.length - 1]!.trim() === "") lines.pop();
  const header = lines.length > 0 && !NUMBER.test(lines[0]!.trim());
  const rows: ProfileProblem[] = [];
  const values: number[] = [];
  lines.forEach((line, i) => {
    if (i === 0 && header) return;
    const cell = line.trim();
    const v = Number(cell);
    const rule: ProfileRule | null = SEPARATOR.test(cell)
      ? "columns"
      : !NUMBER.test(cell) || !Number.isFinite(v)
        ? "number"
        : v < bounds.minimum
          ? "below"
          : v > bounds.maximum
            ? "above"
            : null;
    if (rule) rows.push({ row: i + 1, rule });
    else values.push(v);
  });
  const read = lines.length - (header ? 1 : 0);
  const whole: ProfileProblem[] = [
    ...(read === hours ? [] : [{ row: null, rule: "count" as const, count: read }]),
    ...(values.length > 0 && values.every((v) => (signed ? v === 0 : v <= 0))
      ? [{ row: null, rule: "zero" as const }]
      : []),
  ];
  const problems = capped([...whole, ...rows]);
  if (problems.length > 0) return { problems, header };
  const size = signed ? values.map(Math.abs) : values;
  return { shape_kw: values, header, peakHour: size.indexOf(Math.max(...size)) };
}

/** A file too large to read: the one problem the form names without reading it. */
export const tooLarge = (bytes: number, b: ShapeBounds = SHAPE_BOUNDS): ProfileProblem[] | null =>
  bytes > fileBytesMax(b) ? [{ row: null, rule: "size" }] : null;

const POINTER = /^\/modifications\/(\d+)\/(?:shape_kw|schedule_kw|price_yen_per_kwh)(?:\/(\d+))?$/;

/** The API's refusal of a submit as each part's profile rows: by part (in `specOf`'s order), and whether any error is not a profile's. */
export interface ProfileRefusal {
  parts: Map<number, ProfileProblem[]>;
  rest: boolean;
}

/**
 * A submit's 422 (RFC 9457, one RFC 6901 pointer per error, #1911) as rows of the parts' files: `/modifications/{i}/shape_kw/{h}` is part i's row h + 1, plus
 * one when its file had a header; `/modifications/{i}/shape_kw`, and `""` for each custom part, is that part's whole profile. A storage operating schedule's
 * `/modifications/{i}/schedule_kw/{h}` (#1968) and a price curve's `/modifications/{i}/price_yen_per_kwh/{h}` (#2048) are read alike. `custom` is each part, in order, as null when it sends no hourly file. Null for any other refusal, and for a 422 none of whose pointers names a profile. The API's `detail` is
 * never kept.
 */
export function profileRefusal(e: unknown, custom: (null | { header: boolean })[]): ProfileRefusal | null {
  if (!(e instanceof ApiError) || e.status !== 422) return null;
  const errors = (e.body as { errors?: unknown } | null)?.errors;
  if (!Array.isArray(errors)) return null;
  const parts = new Map<number, ProfileProblem[]>();
  const add = (i: number, p: ProfileProblem) => parts.set(i, [...(parts.get(i) ?? []), p]);
  let rest = false;
  for (const err of errors as ({ pointer?: unknown } | null)[]) {
    const pointer = typeof err?.pointer === "string" ? err.pointer : null;
    const m = pointer === null ? null : POINTER.exec(pointer);
    const part = m ? custom[Number(m[1])] : null;
    if (m && part) {
      const row = m[2] === undefined ? null : Number(m[2]) + 1 + (part.header ? 1 : 0);
      add(Number(m[1]), { row, rule: "refused" });
    } else if (pointer === "" && custom.some(Boolean))
      custom.forEach((c, i) => c && add(i, { row: null, rule: "refused" }));
    else rest = true;
  }
  if (parts.size === 0) return null;
  for (const [i, list] of parts) parts.set(i, capped(list));
  return { parts, rest };
}
