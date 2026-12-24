import { useEffect, useMemo } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import {
  useBuild,
  useBundle,
  useHeadroom,
  useRegisterSources,
  useScenarioHourly,
  useScenarioStations,
  useYear,
} from "@/data/hooks";
import type { Lang, ScenarioBaseCase, ScenarioKpiRow, ScenarioRunListed } from "@/data/types";
import { builtDate } from "@/lib/caveat";
import { button } from "@/lib/controlStyles";
import { pageFooterCss, printedName, usePrintTitle } from "@/lib/methodPdf";
import { longDate, nf } from "@/lib/time";
import { ReportScreened, openingOrder } from "./ReportScreened";
import { DurationTable } from "./ScenarioHourly";
import {
  KIND_ROW,
  SIDE_CELL,
  figuresOf,
  hourlyWithProject,
  refreshedLine,
  reportOf,
  stationsOf,
  type Assumption,
  type ReportSection,
} from "./whatIf";

/** The page: A4 with narrower margins than the Method PDF's (this rule follows `pageFooterCss`, so it wins), and the type never under 8 pt. */
export const PAGE_CSS = "@media print { @page { size: A4; margin: 12mm 10mm 16mm; } }";
export const TABLE = "w-full border-collapse text-left";
export const CAPTION = "pb-0.5 text-left text-[9pt] font-semibold";
/** The printed page's own box: hidden on screen, the page's type and colours in print. */
export const PAGE_BOX = "hidden bg-white text-[8pt] leading-snug text-black [print-color-adjust:exact]";

/** While `on`, the app's root is left out of print, so the page prints the report alone. */
export function usePrintAlone(on: boolean): void {
  useEffect(() => {
    if (!on) return;
    const root = document.getElementById("root");
    root?.classList.add("print:hidden");
    return () => root?.classList.remove("print:hidden");
  }, [on]);
}

/** Label and value rows as a two-column table, the label the row's header. */
export function RowsTable({ caption, rows, testId }: { caption: string; rows: [string, string][]; testId: string }) {
  return (
    <table className={TABLE} data-testid={testId}>
      <caption className={CAPTION}>{caption}</caption>
      <tbody>
        {rows.map(([k, v], i) => (
          <tr key={i} className="align-top">
            <th scope="row" className="w-2/5 pr-2 font-normal">
              {k}
            </th>
            <td>{v}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Label and value rows turned on their side: the labels head the columns, the values are one row under them. */
export function ColumnsTable({ caption, rows, testId }: { caption: string; rows: [string, string][]; testId: string }) {
  return (
    <table className={TABLE} data-testid={testId}>
      <caption className={CAPTION}>{caption}</caption>
      <thead>
        <tr>
          {rows.map(([k], i) => (
            <th key={i} scope="col" className="pr-2 font-normal">
              {k}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        <tr className="align-top">
          {rows.map(([, v], i) => (
            <td key={i} className="pr-2">
              {v}
            </td>
          ))}
        </tr>
      </tbody>
    </table>
  );
}

const assumed = (rows: Assumption[]): [string, string][] =>
  rows.map((r) => [r.label, `${r.unit ? `${r.value} ${r.unit}` : r.value}${r.source ? ` (${r.source})` : ""}`]);

function Section({ s, lang }: { s: ReportSection; lang: Lang }) {
  const { t } = useTranslation("headroom");
  const { figure, change } = figuresOf(t, lang);
  switch (s.kind) {
    case "header":
      return (
        <div className="col-span-2">
          <ColumnsTable caption={t("What-if, report")} rows={s.rows} testId="whatif-report-header" />
        </div>
      );
    case "parts":
      return <RowsTable caption={t("What-if, report, parts")} rows={assumed(s.rows)} testId="whatif-report-parts" />;
    case "kpis":
      return (
        <table className={TABLE} data-testid="whatif-report-kpis">
          <caption className={CAPTION}>{t("What-if, report, kpis")}</caption>
          <thead>
            <tr>
              <td />
              <th scope="col">{t("What-if, column, base")}</th>
              <th scope="col">{t("What-if, column, scenario")}</th>
              <th scope="col">{t("What-if, column, change")}</th>
            </tr>
          </thead>
          <tbody>
            {s.rows.map((r) => (
              <tr key={r.kpi}>
                <th scope="row" className="font-normal">
                  {t(`What-if, kpi, ${r.kpi}`)}
                </th>
                <td>{r.base === null ? "" : figure(r.base, r.kpi)}</td>
                <td>{figure(r.scenario, r.kpi)}</td>
                <td>{r.base === null ? "" : change(r.scenario - r.base, r.kpi)}</td>
              </tr>
            ))}
          </tbody>
          {[...new Set(s.parts.map((p) => `${p.position} ${p.type}`))].map((head) => {
            const own = s.parts.filter((p) => `${p.position} ${p.type}` === head);
            const { position, type } = own[0]!;
            return (
              <tbody key={head}>
                <tr>
                  <th scope="rowgroup" colSpan={4} className="pt-0.5 font-medium">
                    {`${t("What-if, part", { n: nf(position + 1, lang, 0) })} ${t(KIND_ROW[type])}`}
                  </th>
                </tr>
                {own.map((r) => (
                  <tr key={r.kpi}>
                    <th scope="row" className="font-normal">
                      {t(`What-if, kpi, ${r.kpi}`)}
                    </th>
                    <td />
                    <td>{figure(r.scenario, r.kpi)}</td>
                    <td />
                  </tr>
                ))}
              </tbody>
            );
          })}
        </table>
      );
    case "limiting":
      return <RowsTable caption={t("What-if, report, limiting")} rows={s.rows} testId="whatif-report-limiting" />;
    case "storage": {
      const h = s.hint;
      if ("shortMwh" in h)
        return (
          <RowsTable
            caption={t("What-if, report, storage")}
            rows={[
              [
                t("What-if, storage hint"),
                t("What-if, storage hint, short", {
                  short: nf(h.shortMwh, lang, 1),
                  unit: t("What-if, unit, energy, large"),
                }),
              ],
            ]}
            testId="whatif-report-storage"
          />
        );
      return (
        <div>
          <ColumnsTable
            caption={t("What-if, report, storage")}
            rows={[
              [t("What-if, storage hint, power"), nf(h.powerMw, lang, 2)],
              [t("What-if, storage hint, energy"), nf(h.energyMwh, lang, 2)],
              [t("What-if, storage hint, duration"), nf(h.durationH, lang, 1)],
              [t("What-if, storage hint, efficiency"), `${nf(h.efficiency * 100, lang, 0)}%`],
            ]}
            testId="whatif-report-storage"
          />
          {h.beyondBounds && <p>{t("What-if, storage hint, beyond")}</p>}
        </div>
      );
    }
    case "monthhour": {
      const month = new Intl.DateTimeFormat(lang === "ja" ? "ja-JP" : "en-GB", { timeZone: "UTC", month: "short" });
      return (
        // A step under the page's 8 pt: the 24 columns of fixed-decimal values with the true minus keep a cell's mark on its value's line, and the page to one A4.
        <table
          className="col-span-2 border-collapse text-right text-[7.5pt] tabular-nums"
          data-testid="whatif-report-monthhour"
        >
          <caption className={CAPTION}>{t("What-if, report, monthhour", { side: t(SIDE_CELL[s.side]) })}</caption>
          <thead>
            <tr>
              <th scope="col" className="pr-1 text-left">
                {t("What-if, hourly, month")}
              </th>
              {Array.from({ length: 24 }, (_, h) => (
                <th key={h} scope="col" className="px-px font-normal even:bg-black/5">
                  {String(h).padStart(2, "0")}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {s.grid[s.side].map((row, m) => (
              <tr key={m} className="border-t border-black/20 align-top">
                <th scope="row" className="whitespace-nowrap pr-1 text-left font-normal">
                  {month.format(new Date(Date.UTC(2024, 3 + m, 1)))}
                </th>
                {row.map((v, h) => {
                  const days = s.grid.pastDays[s.side][m]![h]!;
                  return (
                    <td key={h} className="px-px even:bg-black/5" data-past={days > 0 ? days : undefined}>
                      <span className="whitespace-nowrap">{Number.isFinite(v) ? nf(v, lang, 1, true) : ""}</span>
                      {/* The mark follows its value on one line, and wraps under it only where the page has no room. */}
                      {days > 0 && (
                        <>
                          {" "}
                          <span className="inline-block whitespace-nowrap font-semibold" aria-hidden="true">
                            {t("What-if, monthhour, past", { days: nf(days, lang, 0) })}
                          </span>
                          <span className="sr-only">
                            {t("What-if, monthhour, past, read", { days: nf(days, lang, 0) })}
                          </span>
                        </>
                      )}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      );
    }
    case "curtailment":
      return (
        <DurationTable
          caption={t("What-if, report, curtailment")}
          sides={s.sides}
          lang={lang}
          className={`${TABLE} tabular-nums`}
          captionClass={CAPTION}
          testId="whatif-report-curtailment"
        />
      );
    case "sources":
      return (
        <div className="col-span-2">
          <RowsTable caption={t("What-if, report, sources")} rows={assumed(s.rows)} testId="whatif-report-sources" />
        </div>
      );
    case "refreshed":
      return (
        <p className="col-span-2 font-semibold" data-testid="whatif-report-refreshed">
          {s.text}
        </p>
      );
    case "caveat":
      return (
        <section className="col-span-2" data-testid="whatif-report-caveat">
          <h2 className={CAPTION}>{t("What-if, report, caveat")}</h2>
          <p>{s.text}</p>
        </section>
      );
  }
}

/**
 * The scenario report (#1667): a succeeded run printed as one A4 page by the browser's own print engine, as the Method PDF is. "Print report" sits beside
 * the downloads; while it is mounted the report waits in a portal on `document.body`, hidden on screen, and the app's root is left out of print, so the
 * page prints the report alone. Every value is one the tab already fetches, through the same queries, so no request is added; a section with no input is
 * left out (`reportOf`). Printing names the document for the page and the run's date, never a release or a run id.
 */
export function ScenarioReport({
  runId,
  run,
  kpis,
  station,
  served,
  lang,
}: {
  runId: string;
  run: ScenarioRunListed | undefined;
  kpis: ScenarioKpiRow[] | undefined;
  station: string;
  served: ScenarioBaseCase | undefined;
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const hourly = useScenarioHourly(runId, station, true);
  const year = useYear(station);
  const load = useHeadroom(station, "load");
  const reverse = useHeadroom(station, "reverse");
  const built = useBuild();
  const sources = useRegisterSources();
  const bundle = useBundle();
  // A run at more than one substation also prints "Substations screened" (#2128), read in the screen's opening order: the same query, so no second request.
  const multi = stationsOf(run?.modifications).length > 1;
  const first = run?.modifications?.[0]?.type;
  const screened = useScenarioStations(runId, openingOrder(first), multi);
  const capacityMw = load.data?.operatingCapacityMw ?? reverse.data?.operatingCapacityMw ?? null;
  // It waits for every answer it reads (or its refusal), so no section is guessed.
  const waiting =
    hourly.isPending ||
    sources.isPending ||
    load.isPending ||
    reverse.isPending ||
    built.isPending ||
    year.isPending ||
    (multi && screened.isPending);
  const sections = useMemo(() => {
    if (!run || !kpis || waiting) return null;
    const unit = bundle.data?.units.find((u) => u.key === station);
    const withProject =
      hourly.data && year.data
        ? hourlyWithProject(
            { net: year.data.net, baseCase: served, capacityMw },
            { ...hourly.data, baseCase: run.base_case, current: run.base_case_current ?? null },
          )
        : null;
    return reportOf(
      {
        run,
        kpis,
        station,
        name: unit?.name,
        area: unit ? (bundle.data?.areaNames[unit.area]?.[lang] ?? unit.area) : undefined,
        year: withProject,
        hourly: hourly.data ?? null,
        curtailed: { load: hourly.data?.load_curtailed_kw ?? null, pv: hourly.data?.pv_curtailed_kw ?? null },
        builtAt: built.data?.builtAt,
        printedOn: new Date().toLocaleDateString("sv-SE"),
        sources: sources.data ?? [],
        refreshed: refreshedLine(run, built.data?.builtAt, t, lang),
        served,
        series: year.data?.net,
      },
      t,
      lang,
    );
  }, [
    waiting,
    run,
    kpis,
    station,
    served,
    capacityMw,
    hourly.data,
    year.data,
    built.data,
    sources.data,
    bundle.data,
    t,
    lang,
  ]);
  usePrintTitle(sections && run ? printedName("scenario", run.created_at) : undefined);
  usePrintAlone(sections !== null);
  if (!sections) return null;
  const builtAt = built.data?.builtAt;
  const footer = builtAt
    ? t("What-if, report, footer", { built: longDate(builtDate(builtAt), lang), page: "{page}", pages: "{pages}" })
    : undefined;
  return (
    <>
      <button
        type="button"
        className={`${button()} print:hidden`}
        onClick={() => window.print()}
        data-testid="whatif-report-print"
      >
        {t("What-if, report, print")}
      </button>
      {createPortal(
        <div
          className={`${PAGE_BOX} print:grid print:grid-cols-2 print:items-start print:gap-x-4 print:gap-y-1.5`}
          lang={lang}
          data-testid="whatif-report"
        >
          {footer && <style>{pageFooterCss(footer)}</style>}
          <style>{PAGE_CSS}</style>
          {sections.map((s) => (
            <Section key={s.kind} s={s} lang={lang} />
          ))}
          {multi && <ReportScreened runId={runId} first={first} focus={station} lang={lang} />}
        </div>,
        document.body,
      )}
    </>
  );
}
