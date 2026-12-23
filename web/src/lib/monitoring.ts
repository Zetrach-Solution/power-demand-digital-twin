import type { i18n as I18n } from "i18next";
import type { AccuracyPanel, AreaRow, Cell } from "@/lib/accuracyPanel";

/**
 * The validation coverage grid of Monitoring's Status view (docs/design/spec-monitoring.md, "The Status view", item 3): one row per area in the panel's fixed order (north to
 * south), its comparison state in words, the two counts kept apart, and the months compared. Nothing is sorted, summed into a cell or graded here.
 */
export type CoverageState = "calibration" | "no-truth" | "compared" | "partial-only";

/** The four states' copy rows, keyed by state. */
export const STATE_ROW: Record<CoverageState, string> = {
  calibration: "Monitoring, state, calibration",
  "no-truth": "Monitoring, state, no station truth",
  compared: "Monitoring, state, compared",
  "partial-only": "Monitoring, state, partial only",
};

/** What a count cell says: words where the area has no station-level truth (never 0), otherwise the count, marked small below the key's own threshold. */
export type CountCell = { kind: "no-truth" } | { kind: "count"; n: number; small: boolean };

export interface CoverageRow {
  area: string;
  state: CoverageState;
  calibration: boolean;
  whole: CountCell;
  partial: CountCell;
  /** Months of the build's fiscal year with a monthly ratio; undefined where the build publishes none. */
  months?: number;
}

const countOf = (c: Cell): number => (c.kind === "scored" || c.kind === "count-only" ? c.n : 0);

/**
 * The single rule, in its order (the Validator, 2026-11-17): the calibration area; otherwise no station-level truth; otherwise whole-station comparisons above zero; otherwise partial
 * comparisons only. An area with station-level truth and no comparison of either kind is not one of the four, and is left out of the grid rather than given a state it does not have.
 */
export function coverageState(a: AreaRow): CoverageState | undefined {
  if (a.calibration) return "calibration";
  if (a.whole.kind === "no-truth") return "no-truth";
  if (countOf(a.whole) > 0) return "compared";
  if (countOf(a.partial) > 0) return "partial-only";
  return undefined;
}

export function coverageRows(panel: AccuracyPanel): CoverageRow[] {
  const cell = (c: Cell, truth: boolean): CountCell => {
    if (!truth) return { kind: "no-truth" };
    const n = countOf(c);
    return { kind: "count", n, small: panel.smallBelow !== undefined && n > 0 && n < panel.smallBelow };
  };
  return panel.areas.flatMap((a) => {
    const state = coverageState(a);
    if (!state) return [];
    const truth = a.whole.kind !== "no-truth";
    return [
      {
        area: a.area,
        state,
        calibration: a.calibration,
        whole: cell(a.whole, truth),
        partial: cell(a.partial, truth),
        months: a.monthly?.months,
      },
    ];
  });
}

/** Whether the year's area capture lies inside the key's tolerance band: a check against a published range, not a grade. Undefined where either is not published. */
export function bandSide(
  capture: number | undefined,
  band: readonly number[] | undefined,
): "inside" | "outside" | undefined {
  if (capture === undefined || !band || band.length !== 2) return undefined;
  const [lo, hi] = band as [number, number];
  return capture >= lo && capture <= hi ? "inside" : "outside";
}

/**
 * A check-result row's producer text (`measured` or `detail` of GET /v1/checks) in the page's language, from the copy rows "Monitoring, check text, <check id>, <field>[, <shape>]"
 * (docs/product/copy/workbench.md, #352). A producer writes English only, and each English row is that text verbatim with a `{name}` placeholder where the producer filled in a
 * figure: the served text is read against the English rows of its check and field, the values are taken from it as served, and the row in the page's language is drawn with them.
 * A placeholder takes digits with commas between groups only, so a value that is not a figure leaves the row unused. Where no row applies, the text is shown as served.
 */
export const CHECK_TEXT_ROW = "Monitoring, check text";

const FIGURE = "(\\d+(?:,\\d{3})*)";
const PLACEHOLDER = /\{([A-Za-z_]+)\}/g;
const escapeRegExp = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

/** The values of `text` for an English row's placeholders, or undefined where the row does not give the text. */
function rowValues(row: string, text: string): Record<string, string> | undefined {
  const names: string[] = [];
  let pattern = "";
  let last = 0;
  for (const m of row.matchAll(PLACEHOLDER)) {
    pattern += escapeRegExp(row.slice(last, m.index)) + FIGURE;
    names.push(m[1]!);
    last = m.index + m[0].length;
  }
  pattern += escapeRegExp(row.slice(last));
  const got = new RegExp(`^${pattern}$`).exec(text);
  return got ? Object.fromEntries(names.map((n, i) => [n, got[i + 1]!])) : undefined;
}

/** The copy row that gives a producer text, and its values; undefined where none of the check's English rows does. */
export function checkTextRow(
  english: Record<string, string>,
  checkId: string,
  field: "measured" | "detail",
  text: string,
): { key: string; values: Record<string, string> } | undefined {
  const head = `${CHECK_TEXT_ROW}, ${checkId}, ${field}`;
  for (const [key, row] of Object.entries(english)) {
    if (key !== head && !key.startsWith(`${head}, `)) continue;
    const values = rowValues(row, text);
    if (values) return { key, values };
  }
  return undefined;
}

/** The producer text to draw: the copy row in the page's language with the served values, or the served text where no row gives it. An empty field stays empty. */
export function checkText(
  i18n: Pick<I18n, "getResourceBundle" | "t">,
  checkId: string,
  field: "measured" | "detail",
  text: string | null | undefined,
): string | undefined {
  if (text == null) return undefined;
  const english = (i18n.getResourceBundle("en", "workbench") ?? {}) as Record<string, string>;
  const hit = checkTextRow(english, checkId, field, text);
  return hit ? i18n.t(hit.key, { ns: "workbench", ...hit.values }) : text;
}
