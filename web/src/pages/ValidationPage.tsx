import { useState } from "react";
import { useTranslation } from "react-i18next";
import { useBundle, useKeyNumbers } from "@/data/hooks";
import type { Lang } from "@/data/types";
import {
  accuracyPanel,
  decimalsOf,
  DIGITS,
  fixedOrder,
  round,
  type AccuracyPanel,
  type AreaRow,
  type Cell,
  type Monthly,
} from "@/lib/accuracyPanel";
import type { QueryState } from "@/lib/queryState";
import { nf } from "@/lib/time";
import { cn } from "@/lib/utils";
import { Skeleton } from "@/components/Skeleton";

export const at = (root: unknown, path: string[]): number | undefined => {
  let v = root;
  for (const k of path) v = (v as Record<string, unknown> | undefined)?.[k];
  return typeof v === "number" && Number.isFinite(v) ? v : undefined;
};

/** The accuracy panel as the build publishes it, in the one fixed area order (north to south); undefined where the build does not publish it. The Validation view is drawn only then. */
export function useAccuracyPanel(): AccuracyPanel | undefined {
  const kn = useKeyNumbers().data;
  const areas = useBundle().data?.areas;
  return areas ? accuracyPanel(kn, fixedOrder(areas)) : undefined;
}

type BlockId = "whole" | "partial" | "monthly" | "total";
interface Block {
  id: BlockId;
  heading: string;
  covers: string;
}
const BLOCKS: Block[] = [
  { id: "whole", heading: "Accuracy, whole-station, heading", covers: "Accuracy, whole-station, covers" },
  { id: "partial", heading: "Accuracy, partial, heading", covers: "Accuracy, partial, covers" },
  {
    id: "monthly",
    heading: "Accuracy, monthly ratio, heading",
    covers: "Accuracy, monthly ratio, covers",
  },
  { id: "total", heading: "Accuracy, area total, heading", covers: "Accuracy, area total, covers" },
];

/**
 * The twelve monthly ratios drawn as a range (spec-monitoring.md, "The area card"): a line from the lowest to the highest month, with a mark at the median. It is drawn in ink on its own
 * span (nothing outside the area's own months), with no reference line, no shading and no colour, so nothing in it reads as a pass zone. The values are the card's rows beside it.
 */
function MonthlyRange({ m, id }: { m: Monthly; id: string }) {
  const span = m.max - m.min || 1;
  const at = (v: number) => 4 + ((v - m.min) / span) * 192;
  return (
    <svg viewBox="0 0 200 14" className="h-3.5 w-full max-w-[240px]" aria-hidden="true" data-testid={id}>
      <line x1={4} x2={196} y1={7} y2={7} stroke="hsl(var(--ink))" strokeWidth="1.5" />
      <line x1={4} x2={4} y1={2} y2={12} stroke="hsl(var(--ink))" strokeWidth="1.5" />
      <line x1={196} x2={196} y1={2} y2={12} stroke="hsl(var(--ink))" strokeWidth="1.5" />
      <circle cx={at(m.median)} cy={7} r={3.5} fill="hsl(var(--ink))" data-testid={`${id}-median`} />
    </svg>
  );
}

/**
 * One area's card (docs/design/spec-accuracy-panel.md section 2): up to four blocks (whole-station, partial, monthly ratio, area total), each beginning with its own basis line. The
 * claims are the Validator's and the words the PM's rows; every figure is a published key number filled into a row (no row, no line), through one rounding. The partial block is set
 * apart the same way on every card. Plain ink: nothing grades a value and nothing sorts. `sheet` is Monitoring's area card: it draws the monthly ratios as a range and leaves the band side to the sheet, which states it on either side.
 */
export function AreaCardBody({ a, lang, sheet = false }: { a: AreaRow; lang: Lang; sheet?: boolean }) {
  const { t, i18n } = useTranslation("workbench");
  const kn = useKeyNumbers().data;
  const panel = useAccuracyPanel();
  const has = (k: string) => i18n.exists(k, { ns: "workbench" });
  if (!panel) return null;
  const f = (v: number | undefined, d: number) => (v === undefined ? undefined : nf(round(v, d), lang, d, true));
  const count = (v: number) => nf(v, lang, 0);
  const lowerN = at(kn, ["capture", "tolerance_lower_pct"]);
  const upperN = at(kn, ["capture", "tolerance_upper_pct"]);
  // A capture and its band are written with the digits the key holds, never one more.
  const pub = (v: number | undefined) => (v === undefined ? undefined : nf(v, lang, decimalsOf(v), true));
  const lower = pub(lowerN);
  const upper = pub(upperN);
  const threshold = count(panel.minForMedian);
  const line = (key: string, vars: Record<string, unknown>, id: string, cls = "text-sm leading-relaxed") => {
    if (!has(key) || Object.values(vars).includes(undefined)) return null;
    return (
      <p key={id} className={cls} data-testid={id}>
        {t(key, vars)}
      </p>
    );
  };
  // A block's figures are a definition list: a label and its value, row by row, never a sentence. A row whose label row is not served is not drawn (no row, no line).
  const dl = (
    id: string,
    rows: {
      key: string;
      label: string;
      value: string | undefined;
      strong?: boolean;
      id?: string;
      vars?: Record<string, unknown>;
    }[],
  ) => {
    const shown = rows.filter((r) => r.value !== undefined && has(r.label));
    if (shown.length === 0) return null;
    return (
      <dl key={id} className="space-y-0.5 text-sm" data-testid={id}>
        {shown.map((r) => (
          <div key={r.key} className="flex flex-wrap items-baseline justify-between gap-x-3">
            <dt className="text-mute">{t(r.label, r.vars ?? {})}</dt>
            <dd className={cn("tabular-nums", r.strong && "font-bold")} data-testid={r.id}>
              {r.value}
            </dd>
          </div>
        ))}
      </dl>
    );
  };
  const figures = (c: Cell, id: string, partial: boolean) => {
    if (c.kind === "no-truth") return line("Accuracy, no station-level truth", {}, `${id}-none`, "text-sm text-mute");
    if (c.kind === "none")
      return line(
        partial ? "Accuracy, no partial comparison" : "Accuracy, no whole-station comparison",
        {},
        `${id}-none`,
        "text-sm text-mute",
      );
    if (c.kind === "count-only") return line("Accuracy, count only", { n: count(c.n), count: c.n, threshold }, id);
    // A small count is marked only from the key's own threshold (`small_count_below`); where the build does not publish it nothing is marked. Plain bold, no colour.
    const small = panel.smallBelow !== undefined && c.n < panel.smallBelow;
    return (
      <>
        {dl(id, [
          {
            key: "comparisons",
            label: "Accuracy, label, comparisons",
            value: count(c.n),
            strong: small,
            id: `${id}-n`,
          },
          { key: "r", label: "Accuracy, label, median r", value: f(c.r, DIGITS.r) },
          { key: "cv", label: "Accuracy, label, median CV-RMSE", value: f(c.cv, DIGITS.cv) },
        ])}
        {small && line("Accuracy, small count", { n: count(c.n), count: c.n }, `${id}-small`, "text-xs font-bold")}
      </>
    );
  };
  const cell = (block: BlockId) => {
    const id = `accuracy-${block}-${a.area}`;
    if (block === "whole") return figures(a.whole, id, false);
    // An area with no station-level truth reads that in the partial block too.
    if (block === "partial") return figures(a.whole.kind === "no-truth" ? a.whole : a.partial, id, true);
    if (block === "monthly") {
      const m = a.monthly;
      if (!m) return null;
      const range = t("Accuracy, value, range", { min: f(m.min, DIGITS.ratio), max: f(m.max, DIGITS.ratio) });
      return (
        <>
          {dl(id, [
            { key: "median", label: "Accuracy, label, monthly ratio median", value: f(m.median, DIGITS.ratio) },
            {
              key: "range",
              label: "Accuracy, label, range",
              value: range,
              vars: { months: count(m.months), count: m.months },
            },
          ])}
          {sheet && <MonthlyRange m={m} id={`${id}-drawn`} />}
        </>
      );
    }
    const ratio = at(kn, ["capture_fy2024", "by_region", a.area]);
    if (ratio === undefined) return null;
    const outside = lowerN !== undefined && upperN !== undefined && (ratio < lowerN || ratio > upperN);
    return (
      <>
        {dl(id, [
          { key: "capture", label: "Accuracy, label, capture", value: pub(ratio) },
          {
            key: "band",
            label: "Accuracy, label, band",
            value: t("Accuracy, value, band", { lower, upper }),
          },
        ])}
        {outside &&
          !sheet &&
          line("Accuracy, area total, outside the band", { lower, upper }, `accuracy-outside-${a.area}`)}
      </>
    );
  };
  return (
    <div className="space-y-4" data-testid={`accuracy-card-${a.area}`}>
      {/* An area with no station-level truth says so once, for the card: the whole-station and partial blocks, which would each say it again under a heading and a basis line, are left out. The monthly ratio and the area total stay. */}
      {a.whole.kind === "no-truth" &&
        line("Accuracy, no station-level truth", {}, `accuracy-whole-${a.area}-none`, "text-sm text-mute")}
      {BLOCKS.filter((b) => a.whole.kind !== "no-truth" || (b.id !== "whole" && b.id !== "partial")).map((b) => (
        <section
          key={b.id}
          className={cn(
            "space-y-1",
            // The partial block is set apart the same way on every card: its own heading, a 2 px neutral rule down the left edge, an inset and the surface ground.
            b.id === "partial" && "border-l-2 border-mute bg-surface-2 py-2 pl-3 pr-2",
          )}
          data-testid={`accuracy-card-${b.id}-${a.area}`}
        >
          {has(b.heading) && <h4 className="text-sm font-semibold">{t(b.heading)}</h4>}
          {has(b.covers) && <p className="text-xs text-mute">{t(b.covers)}</p>}
          <div className="space-y-1 tabular-nums">{cell(b.id)}</div>
        </section>
      ))}
    </div>
  );
}

/** True while the bundle has not answered or has failed: the view keeps its place and says which, never drawn as "nothing to show" (#2080). */
export const unsettled = (s: QueryState): s is "pending" | "error" => s === "pending" || s === "error";

/** Where Monitoring's data goes while the bundle is unsettled: the shape of a few rows while it loads, an alert once it has failed (WCAG 2.2 SC 4.1.3). */
export function BundleUnsettled({ state }: { state: "pending" | "error" }) {
  const { t } = useTranslation("workbench");
  const { t: ts } = useTranslation("shell");
  if (state === "error")
    return (
      <p role="alert" className="text-sm leading-relaxed" data-testid="monitoring-could-not-load">
        {t("Monitoring, could not read")}
      </p>
    );
  return (
    <div className="space-y-2" data-testid="monitoring-loading">
      <span className="sr-only">{ts("Shell, loading")}</span>
      {Array.from({ length: 5 }, (_, i) => (
        <Skeleton key={i} className="h-9 w-full" />
      ))}
    </div>
  );
}

/**
 * The Validation view of Monitoring (docs/design/spec-accuracy-panel.md, spec-monitoring.md): a short header, then one card per area in one fixed order (north to south, whatever the
 * data). From 1280 the cards stand in two columns in reading order; on a phone each is a 44 px row that opens in place, one at a time. While the bundle is unsettled it is busy or says it failed.
 */
export function ValidationPage({ lang, bundleState }: { lang: Lang; bundleState: QueryState }) {
  const { t, i18n } = useTranslation("workbench");
  const kn = useKeyNumbers().data;
  const bundle = useBundle().data;
  const panel = useAccuracyPanel();
  const [open, setOpen] = useState<string | null>(null);
  const has = (k: string) => i18n.exists(k, { ns: "workbench" });
  if (unsettled(bundleState))
    return (
      <article
        className="mx-auto w-full max-w-[1040px] space-y-6 p-4 md:p-6"
        aria-busy={bundleState === "pending" || undefined}
        data-testid="validation-page"
      >
        <BundleUnsettled state={bundleState} />
      </article>
    );
  if (!panel || !has("Accuracy, heading")) return null;
  const names = bundle?.areaNames ?? {};
  const count = (v: number) => nf(v, lang, 0);
  const pub = (v: number | undefined) => (v === undefined ? undefined : nf(v, lang, decimalsOf(v), true));
  const line = (key: string, vars: Record<string, unknown>, id: string, cls = "text-sm leading-relaxed") => {
    if (!has(key) || Object.values(vars).includes(undefined)) return null;
    return (
      <p key={id} className={cls} data-testid={id}>
        {t(key, vars)}
      </p>
    );
  };
  const name = (a: AreaRow) => names[a.area]?.[lang] ?? a.area;
  // The one line a collapsed phone row carries: the calibration mark, "no station-level truth", or the area total.
  const summary = (a: AreaRow) => {
    if (a.calibration && has("Accuracy, calibration area")) return t("Accuracy, calibration area");
    if (a.whole.kind === "no-truth" && has("Accuracy, no station-level truth"))
      return t("Accuracy, no station-level truth");
    const ratio = at(kn, ["capture_fy2024", "by_region", a.area]);
    return ratio !== undefined && has("Accuracy, label, capture")
      ? `${t("Accuracy, label, capture")}: ${pub(ratio)}`
      : null;
  };
  const { header } = panel;
  return (
    <article className="mx-auto w-full max-w-[1040px] space-y-6 p-4 md:p-6" data-testid="validation-page">
      <h2 className="text-xl font-semibold">{t("Accuracy, heading")}</h2>
      <div className="space-y-1" data-testid="accuracy-header">
        {line(
          "Accuracy, header, whole-station",
          { n: count(header.wholeN), m: count(header.wholeAreas), nTokyo: count(header.wholeInCalibration) },
          "accuracy-header-whole",
        )}
        {line("Accuracy, header, partial", { nPartial: count(header.partialN) }, "accuracy-header-partial")}
        {has("Accuracy, unit") && <p className="text-sm text-mute">{t("Accuracy, unit")}</p>}
        {has("Accuracy, scope") && <p className="text-sm text-mute">{t("Accuracy, scope")}</p>}
      </div>
      <ul className="grid grid-cols-1 gap-4 min-[1280px]:grid-cols-2" data-testid="accuracy-areas">
        {panel.areas.map((a) => {
          const isOpen = open === a.area;
          const sum = summary(a);
          return (
            <li
              key={a.area}
              className="self-start rounded-card border border-line"
              data-testid={`accuracy-area-${a.area}`}
            >
              {/* From 768 the card is open and its name a heading; on a phone the name is a 44 px row that opens it in place. */}
              <h3 className="hidden px-3 pt-3 text-base font-semibold md:block" data-testid={`accuracy-name-${a.area}`}>
                {name(a)}
              </h3>
              <button
                type="button"
                className="flex min-h-11 w-full flex-col justify-center px-3 py-1 text-left md:hidden"
                aria-expanded={isOpen}
                onClick={() => setOpen(isOpen ? null : a.area)}
                data-testid={`accuracy-area-toggle-${a.area}`}
              >
                <span className="text-sm font-semibold">{name(a)}</span>
                {sum && !isOpen && <span className="line-clamp-1 text-xs text-mute">{sum}</span>}
              </button>
              {a.calibration && has("Accuracy, calibration area") && (
                <p
                  className={cn("px-3 pt-1 text-sm md:block", isOpen ? "block" : "hidden")}
                  data-testid={`accuracy-calibration-${a.area}`}
                >
                  {t("Accuracy, calibration area")}
                </p>
              )}
              <div className={cn("p-3", isOpen ? "block border-t border-line md:border-t-0" : "hidden md:block")}>
                <AreaCardBody a={a} lang={lang} />
              </div>
            </li>
          );
        })}
      </ul>
    </article>
  );
}
