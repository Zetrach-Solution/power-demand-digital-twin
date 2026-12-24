import { Crosshair, X } from "lucide-react";
import { useRef, useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate, useLocation } from "react-router-dom";
import { useBundle, useKeyNumbers } from "@/data/hooks";
import type { Lang } from "@/data/types";
import { langFromSearch } from "@/i18n";
import { bandSide, coverageRows, STATE_ROW, type CountCell, type CoverageRow } from "@/lib/monitoring";
import { queryState, type QueryState } from "@/lib/queryState";
import { longDate, nf } from "@/lib/time";
import { trustFigures, trustRows } from "@/lib/trustFigures";
import { useModal } from "@/lib/useModal";
import { useBand } from "@/shell/band";
import { RouteTabs } from "@/shell/RouteTabs";
import { at, AreaCardBody, BundleUnsettled, unsettled, useAccuracyPanel, ValidationPage } from "@/pages/ValidationPage";

/** The views of Monitoring that are drawn, in the spec's order. Data freshness joins when the platform serves its sources and checks (it is not in the DOM until then). */
const VIEWS = [
  { id: "status", path: "/monitoring", row: "Monitoring, tab, status" },
  { id: "validation", path: "/monitoring/validation", row: "Monitoring, tab, validation" },
  { id: "how-to-read", path: "/monitoring/how-to-read", row: "Monitoring, tab, how to read" },
] as const;
type ViewId = (typeof VIEWS)[number]["id"];

/**
 * Monitoring (docs/design/spec-monitoring.md, #318): a platform function with its own rail entry. Its views are tabs whose routes are URL segments, so a link opens on its view; on a
 * phone the tabs are one segmented row under the page's name that scrolls sideways when the labels do not fit. A route Monitoring does not draw goes to the Status view.
 */
export default function MonitoringModule() {
  const { t } = useTranslation("workbench");
  const { pathname, search } = useLocation();
  const lang = langFromSearch(search);
  const panel = useAccuracyPanel();
  // The panel is read from the key numbers and the bundle. While the bundle is loading or has failed, every view keeps its route and its tab (a link to Validation is never sent to
  // Status) and says which; only a settled bundle decides whether Validation is drawn (#2080).
  const bundleState = queryState(useBundle());
  const keyPending = useKeyNumbers().isPending;
  const settled = !unsettled(bundleState) && !keyPending;
  const qs = new URLSearchParams({ lang }).toString();
  // The Validation view is drawn where the build publishes the accuracy panel (no figures, no view).
  const views = VIEWS.filter((v) => v.id !== "validation" || panel !== undefined || unsettled(bundleState));
  const path = pathname.replace(/\/$/, "");
  const view: ViewId | undefined = views.find((v) => v.path === path)?.id;
  if (!view && !settled && VIEWS.some((v) => v.path === path)) return null;
  if (!view) return <Navigate to={{ pathname: "/monitoring", search }} replace />;
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-auto" data-testid="monitoring">
      <RouteTabs
        tabs={views.map((v) => ({
          id: `monitoring-tab-${v.id}`,
          label: t(v.row),
          to: { pathname: v.path, search: qs },
          selected: view === v.id,
          testId: `monitoring-tab-${v.id}`,
        }))}
        panelId="monitoring-panel"
        testId="monitoring-tabs"
        fit="scroll"
      />
      <div
        id="monitoring-panel"
        role="tabpanel"
        aria-labelledby={`monitoring-tab-${view}`}
        className="flex flex-1 flex-col"
      >
        {view === "status" && <StatusView lang={lang} qs={qs} bundleState={bundleState} />}
        {view === "validation" && <ValidationPage lang={lang} bundleState={bundleState} />}
        {view === "how-to-read" && <HowToRead lang={lang} />}
      </div>
    </div>
  );
}

/** The grid's five columns, in the grid's order: each column's label row and its tooltip row. */
const GRID_COLUMNS = [
  "Monitoring, grid, area",
  "Monitoring, grid, state",
  "Monitoring, grid, whole-station",
  "Monitoring, grid, partial",
  "Monitoring, grid, months",
] as const;

/**
 * How to read (the PM's rows, Zetrach-Solution/power-grid-dt-history#1544): text only, so it carries no status mark and no status word, and no figure is typed in it. Three blocks, in this order: the Method page's trust
 * section, its slots filled from the key as there; the grid's five columns as a definition list (label as the term, tooltip as the definition), then the unit and the calibration
 * words; and data freshness and checks. A row that is not served, or whose figure the build has not published, is left out; a block with no row is not drawn.
 */
function HowToRead({ lang }: { lang: Lang }) {
  const { t, i18n } = useTranslation("workbench");
  const kn = useKeyNumbers().data;
  const has = (k: string) => i18n.exists(k, { ns: "workbench" });
  const trust = trustRows(trustFigures(kn, lang)).filter(
    (r) => has(r.key) && !Object.values(r.vars ?? {}).includes(undefined),
  );
  const columns = GRID_COLUMNS.filter((k) => has(k) && has(`${k}, tooltip`));
  const gridNotes = ["Accuracy, unit", "Accuracy, calibration area"].filter(has);
  const pipeline = ["Monitoring, how to read, current", "Monitoring, tile, checks, tooltip"].filter(has);
  const p = (key: string, vars: Record<string, unknown> = {}) => (
    <p key={key} className="text-sm leading-relaxed" data-testid="monitoring-read-row">
      {t(key, vars)}
    </p>
  );
  const block = (id: string, heading: string, body: ReactNode[]) =>
    has(heading) && body.length > 0 ? (
      <section key={id} className="space-y-2" data-testid={`monitoring-read-${id}`}>
        <h2 className="text-base font-semibold">{t(heading)}</h2>
        {body}
      </section>
    ) : null;
  return (
    <article className="mx-auto w-full max-w-3xl space-y-6 p-4 md:p-6" data-testid="monitoring-how-to-read">
      {block(
        "trust",
        "Method, trust, heading",
        trust.map((r) => p(r.key, r.vars)),
      )}
      {block("grid", "Monitoring, how to read, grid", [
        ...(columns.length > 0
          ? [
              <dl key="columns" className="space-y-2 text-sm leading-relaxed" data-testid="monitoring-read-columns">
                {columns.map((k) => (
                  <div key={k}>
                    <dt className="font-semibold">{t(k)}</dt>
                    <dd>{t(`${k}, tooltip`)}</dd>
                  </div>
                ))}
              </dl>,
            ]
          : []),
        ...gridNotes.map((k) => p(k)),
      ])}
      {block(
        "pipeline",
        "Monitoring, how to read, pipeline",
        pipeline.map((k) => p(k)),
      )}
    </article>
  );
}

/** A count cell: words where the area has no station-level truth (never 0), the count in bold with the small-count words below the key's threshold, otherwise the count. */
function Count({ c, lang, id }: { c: CountCell; lang: Lang; id: string }) {
  const { t } = useTranslation("workbench");
  if (c.kind === "no-truth")
    return (
      <span className="text-mute" data-testid={id} data-kind="no-truth">
        {t("Monitoring, grid, no station truth")}
      </span>
    );
  const n = nf(c.n, lang, 0);
  return c.small ? (
    <span className="font-bold" data-testid={id} data-kind="small">
      {t("Accuracy, small count", { n, count: c.n })}
    </span>
  ) : (
    <span data-testid={id} data-kind="count">
      {n}
    </span>
  );
}

/** One neutral shape for every comparison state: the same mark and the same ink, so no state reads as better or worse than another. */
const StateMark = () => (
  <span
    aria-hidden="true"
    className="inline-block h-2 w-2 shrink-0 rounded-[2px] border border-ink"
    data-state-mark=""
  />
);

/**
 * The Status view: numbers and state words only, no sentence (spec-monitoring.md, "The Status view"). The as-of strip, the validation coverage grid in the fixed area order, and the
 * link to How to read. The two pipeline-health tiles are not drawn until the platform serves the freshness sources and the publication-integrity count.
 */
function StatusView({ lang, qs, bundleState }: { lang: Lang; qs: string; bundleState: QueryState }) {
  const { t } = useTranslation("workbench");
  const { t: tc } = useTranslation("workbench-controls");
  const bundle = useBundle().data;
  const names = bundle?.areaNames ?? {};
  // The as-of date is the one the footer gives, in the footer's words (spec-monitoring.md, item 1), so the page never carries two build dates. The period is drawn here only
  // below 1024 px, where the top bar leaves it out; from 1024 px up the top bar carries it, so it is drawn once at every width (Designer, Zetrach-Solution/power-grid-dt-history#1542).
  const asOf = bundle?.opening.asOf;
  const panel = useAccuracyPanel();
  const phone = useBand() === "phone";
  const [open, setOpen] = useState<string | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const rows = panel ? coverageRows(panel) : [];
  const name = (area: string) => names[area]?.[lang] ?? area;
  const openArea = (area: string, from: HTMLElement) => {
    opener.current = from;
    setOpen(area);
  };
  const close = () => {
    setOpen(null);
    opener.current?.focus();
  };
  const head = (key: string, id: string) => (
    <th
      scope="col"
      className="px-3 py-2 text-left text-xs font-medium text-mute"
      title={t(`${key}, tooltip`)}
      data-testid={id}
    >
      {t(key)}
    </th>
  );
  const state = (r: CoverageRow) => (
    <span className="inline-flex items-center gap-1.5" data-testid={`monitoring-state-${r.area}`} data-state={r.state}>
      <StateMark />
      {t(STATE_ROW[r.state])}
      {/* The calibration mark, on the calibration area's row only: the glossary's calibration words are its name and tooltip. */}
      {r.calibration && (
        <span
          role="img"
          aria-label={t("Accuracy, calibration area")}
          title={t("Accuracy, calibration area")}
          className="inline-flex shrink-0"
          data-testid={`monitoring-calibration-${r.area}`}
        >
          <Crosshair className="h-3.5 w-3.5" aria-hidden="true" />
        </span>
      )}
    </span>
  );
  return (
    <>
      <div
        className="mx-auto w-full max-w-[1040px] space-y-5 p-4 md:p-6"
        aria-busy={bundleState === "pending" || undefined}
        data-testid="monitoring-status"
      >
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-mute" data-testid="monitoring-asof">
          {asOf && (
            <span data-testid="monitoring-asof-built">{tc("Finding, as of", { date: longDate(asOf, lang) })}</span>
          )}
          <span data-testid="monitoring-asof-period">
            {t("Top bar, period")}: {tc("Period, FY2024")}
          </span>
        </div>
        {unsettled(bundleState) && <BundleUnsettled state={bundleState} />}
        {rows.length > 0 &&
          (phone ? (
            <ul className="divide-y divide-line rounded-card border border-line" data-testid="monitoring-grid">
              {rows.map((r) => (
                <li key={r.area} data-testid={`monitoring-row-${r.area}`}>
                  <button
                    type="button"
                    className="flex min-h-11 w-full items-center justify-between gap-3 px-3 py-2 text-left text-sm"
                    aria-haspopup="dialog"
                    onClick={(e) => openArea(r.area, e.currentTarget)}
                    data-testid={`monitoring-open-${r.area}`}
                  >
                    <span className="min-w-0">
                      <span className="block font-semibold">{name(r.area)}</span>
                      <span className="block text-xs">{state(r)}</span>
                    </span>
                    {/* No header row on a phone: the column's own row names the figure, above it, so the n is never bare (spec-monitoring.md §3). */}
                    <span className="max-w-[45%] shrink-0 text-right text-xs tabular-nums">
                      <span className="block text-mute" data-testid={`monitoring-whole-label-${r.area}`}>
                        {t("Monitoring, grid, whole-station")}
                      </span>
                      <Count c={r.whole} lang={lang} id={`monitoring-whole-${r.area}`} />
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <table className="w-full border-collapse text-sm" data-testid="monitoring-grid">
              <thead className="border-b border-line">
                <tr>
                  {head("Monitoring, grid, area", "monitoring-col-area")}
                  {head("Monitoring, grid, state", "monitoring-col-state")}
                  {head("Monitoring, grid, whole-station", "monitoring-col-whole")}
                  {head("Monitoring, grid, partial", "monitoring-col-partial")}
                  {head("Monitoring, grid, months", "monitoring-col-months")}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr
                    key={r.area}
                    className="cursor-pointer border-b border-line hover:bg-surface-2"
                    onClick={(e) => openArea(r.area, e.currentTarget.querySelector("button") ?? e.currentTarget)}
                    data-testid={`monitoring-row-${r.area}`}
                  >
                    <td className="px-3 py-1.5">
                      <button
                        type="button"
                        className="inline-flex min-h-9 items-center font-semibold underline-offset-2 hover:underline"
                        aria-haspopup="dialog"
                        onClick={(e) => {
                          e.stopPropagation();
                          openArea(r.area, e.currentTarget);
                        }}
                        data-testid={`monitoring-open-${r.area}`}
                      >
                        {name(r.area)}
                      </button>
                    </td>
                    <td className="px-3 py-1.5">{state(r)}</td>
                    <td className="px-3 py-1.5 tabular-nums">
                      <Count c={r.whole} lang={lang} id={`monitoring-whole-${r.area}`} />
                    </td>
                    <td className="px-3 py-1.5 tabular-nums">
                      <Count c={r.partial} lang={lang} id={`monitoring-partial-${r.area}`} />
                    </td>
                    <td className="px-3 py-1.5 tabular-nums" data-testid={`monitoring-months-${r.area}`}>
                      {r.months !== undefined ? nf(r.months, lang, 0) : ""}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          ))}
        <Link
          to={{ pathname: "/monitoring/how-to-read", search: qs }}
          className="inline-flex min-h-11 items-center text-sm underline underline-offset-2"
          data-testid="monitoring-read-more"
        >
          {t("Monitoring, read more")}
        </Link>
      </div>
      {/* Outside the spaced column: as a child of it, the column's sibling margin moved the sheet and its scrim 20 px down from the window's top. */}
      {open && panel && <AreaSheet area={open} name={name(open)} lang={lang} onClose={close} />}
    </>
  );
}

/**
 * The area card, one click from a grid row (spec-monitoring.md, "The area card"): a modal side sheet from the window's top to its bottom, a bottom sheet on a phone, over a scrim
 * that covers the whole window, top bar and rail included (Designer, Zetrach-Solution/power-grid-dt-history#1542). It holds the card of the Validation view with the monthly
 * ratios drawn as a range, and the year's capture against the key's tolerance band in words, with one neutral shape for either side. Escape, the scrim and the close button shut it, and the focus
 * goes back to the row that opened it. While it is open the page behind is inert and Tab stays inside it (useModal).
 */
function AreaSheet({ area, name, lang, onClose }: { area: string; name: string; lang: Lang; onClose: () => void }) {
  const { t } = useTranslation("workbench");
  const { t: ts } = useTranslation("shell");
  const panel = useAccuracyPanel();
  const kn = useKeyNumbers().data;
  // The scrim and the sheet are the modal's one root: the page behind is inert while it is open, and Tab wraps inside the sheet. Held in state, so the modal rule takes hold
  // when the root mounts, also when the panel's data comes after the first render.
  const [root, setRoot] = useState<HTMLDivElement | null>(null);
  const close = useModal(root, onClose);
  const a = panel?.areas.find((x) => x.area === area);
  if (!a) return null;
  const band = (kn as { capture?: { tolerance_band_pct?: unknown } } | undefined)?.capture?.tolerance_band_pct;
  const side = bandSide(
    at(kn, ["capture_fy2024", "by_region", area]),
    Array.isArray(band) && band.every((v) => typeof v === "number") ? (band as number[]) : undefined,
  );
  return (
    <div ref={setRoot}>
      <div
        className="fixed inset-0 z-40 bg-scrim"
        aria-hidden="true"
        onClick={close}
        data-testid="monitoring-sheet-backdrop"
      />
      <section
        role="dialog"
        aria-modal="true"
        aria-labelledby="monitoring-sheet-title"
        className="fixed z-50 flex flex-col overflow-hidden border-line bg-surface shadow-float max-sm:inset-x-0 max-sm:bottom-0 max-sm:max-h-[85vh] max-sm:rounded-t-card max-sm:border-t sm:inset-y-0 sm:right-0 sm:w-[min(440px,100vw)] sm:border-l"
        data-testid="monitoring-sheet"
      >
        <header className="flex shrink-0 items-center justify-between gap-2 border-b border-line px-4 py-2">
          <h2 id="monitoring-sheet-title" className="text-base font-semibold">
            {name}
          </h2>
          <button
            type="button"
            className="inline-flex min-h-11 min-w-11 items-center justify-center text-mute hover:text-ink"
            aria-label={ts("Panel, close")}
            onClick={close}
            data-testid="monitoring-sheet-close"
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        </header>
        <div className="min-h-0 flex-1 space-y-4 overflow-auto p-4">
          {a.calibration && (
            <p className="text-sm" data-testid="monitoring-sheet-calibration">
              {t("Accuracy, calibration area")}
            </p>
          )}
          <AreaCardBody a={a} lang={lang} sheet />
          {side && (
            <div className="space-y-1 text-sm" data-testid="monitoring-band" data-side={side}>
              <p className="inline-flex items-center gap-1.5">
                <StateMark />
                {t(side === "inside" ? "Monitoring, band, inside" : "Monitoring, band, outside")}
              </p>
              {/* Outside the band, the note says the statistic never enters the estimate; not in the calibration area, where the area statistics are part of the calibration. */}
              {side === "outside" && !a.calibration && (
                <p className="text-xs text-mute" data-testid="monitoring-band-note">
                  {t("Monitoring, band, outside, note")}
                </p>
              )}
            </div>
          )}
        </div>
      </section>
    </div>
  );
}
