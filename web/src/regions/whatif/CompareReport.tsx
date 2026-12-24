import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { useBuild, useBundle } from "@/data/hooks";
import type { Lang } from "@/data/types";
import { builtDate } from "@/lib/caveat";
import { button } from "@/lib/controlStyles";
import { pageFooterCss, printedName, usePrintTitle } from "@/lib/methodPdf";
import { longDate, nf } from "@/lib/time";
import type { CompareRunsPartRow, CompareRunsRow } from "./compare";
import { CAPTION, ColumnsTable, PAGE_BOX, PAGE_CSS, RowsTable, TABLE, usePrintAlone } from "./ScenarioReport";
import { KIND_ROW, figuresOf } from "./whatIf";

/** One run of the comparison as the report heads it: its "What-if, file, first run", "second run" or "third run" row and its project lines, in order entered. */
export interface ComparedRunHead {
  heading: string;
  lines: string[];
}

/** Each other run's difference heading, in the order ticked. */
const DIFFERENCE_ROW = ["What-if, compare, difference", "What-if, compare, difference, third"] as const;

/**
 * The comparison report (#1767, #2062): the comparison of two or three runs on screen printed as one A4 page, in the scenario report's page shell. The title, the substation,
 * the data date, each run's project lines, the comparison table at the station, the headroom once, the caveat and the footer. Every value is one the view
 * already holds; no mark picks a value and no row is ordered by one.
 */
export function CompareReport({
  runs,
  rows,
  parts,
  headroom,
  station,
  createdAt,
  lang,
}: {
  runs: ComparedRunHead[];
  rows: CompareRunsRow[];
  parts: CompareRunsPartRow[];
  headroom: [string, string][];
  station: string;
  createdAt: string;
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const built = useBuild();
  const bundle = useBundle();
  const ready = !built.isPending && !bundle.isPending;
  usePrintTitle(ready ? printedName("comparison", createdAt) : undefined);
  usePrintAlone(ready);
  if (!ready) return null;
  const { figure, change } = figuresOf(t, lang);
  const cell = (v: number | null, kpi: string) => (v === null ? "" : figure(v, kpi));
  const name = bundle.data?.units.find((u) => u.key === station)?.name;
  const builtAt = built.data?.builtAt;
  const footer = builtAt
    ? t("What-if, report, footer", { built: longDate(builtDate(builtAt), lang), page: "{page}", pages: "{pages}" })
    : undefined;
  const header: [string, string][] = [
    [t("What-if, report, substation"), name ? t("What-if, assumptions, station", { name, key: station }) : station],
    ...(builtAt
      ? [[t("What-if, assumptions, data date"), longDate(builtDate(builtAt), lang)] as [string, string]]
      : []),
    [t("What-if, report, printed"), longDate(new Date().toLocaleDateString("sv-SE"), lang)],
  ];
  // A part's row has no year without the project: its cell is empty, as on screen.
  const line = (r: CompareRunsRow | CompareRunsPartRow) => (
    <>
      <th scope="row" className="font-normal">
        {t(`What-if, kpi, ${r.kpi}`)}
      </th>
      <td>{"base" in r ? cell(r.base, r.kpi) : ""}</td>
      {r.values.map((v, i) => (
        <td key={`v${i}`}>{cell(v, r.kpi)}</td>
      ))}
      {r.differences.map((d, i) => (
        <td key={`d${i}`}>{d === null ? "" : change(d, r.kpi)}</td>
      ))}
    </>
  );
  const groups = [...new Set(parts.map((p) => `${p.position} ${p.type}`))];
  return (
    <>
      <button
        type="button"
        className={`${button()} print:hidden`}
        onClick={() => window.print()}
        data-testid="whatif-compare-print"
      >
        {t("What-if, compare, print")}
      </button>
      {createPortal(
        <div className={`${PAGE_BOX} print:block print:space-y-2`} lang={lang} data-testid="whatif-compare-report">
          {footer && <style>{pageFooterCss(footer)}</style>}
          <style>{PAGE_CSS}</style>
          <ColumnsTable caption={t("What-if, compare, report")} rows={header} testId="whatif-compare-report-header" />
          <RowsTable
            caption={t("What-if, report, parts")}
            rows={runs.map((r) => [r.heading, r.lines.join(" / ")])}
            testId="whatif-compare-report-runs"
          />
          <table className={`${TABLE} tabular-nums [&_td]:pr-2 [&_th]:pr-2`} data-testid="whatif-compare-report-kpis">
            <caption className={CAPTION}>{t("What-if, compare")}</caption>
            <thead>
              <tr className="align-bottom">
                <td />
                <th scope="col">{t("What-if, column, base")}</th>
                {runs.map((r, i) => (
                  <th key={i} scope="col">
                    {r.lines.map((l, j) => (
                      <span key={j} className="block">
                        {l}
                      </span>
                    ))}
                  </th>
                ))}
                {runs.slice(1).map((_, i) => (
                  <th key={i} scope="col">
                    {t(DIFFERENCE_ROW[i]!)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.kpi}>{line(r)}</tr>
              ))}
            </tbody>
            {groups.map((g) => {
              const own = parts.filter((p) => `${p.position} ${p.type}` === g);
              const { position, type } = own[0]!;
              return (
                <tbody key={g}>
                  <tr>
                    <th scope="rowgroup" colSpan={1 + runs.length * 2} className="pt-0.5 font-medium">
                      {`${t("What-if, part", { n: nf(position + 1, lang, 0) })} ${t(KIND_ROW[type])}`}
                    </th>
                  </tr>
                  {own.map((r) => (
                    <tr key={r.kpi}>{line(r)}</tr>
                  ))}
                </tbody>
              );
            })}
          </table>
          {headroom.map(([k, v]) => (
            <p key={k} data-testid="whatif-compare-report-headroom">
              {`${k}: ${v}`}
            </p>
          ))}
          <section data-testid="whatif-compare-report-caveat">
            <h2 className={CAPTION}>{t("What-if, report, caveat")}</h2>
            <p>{t("headroom-indicative.caveat", { ns: "claims" })}</p>
            <p>{t("What-if, caveat")}</p>
          </section>
        </div>,
        document.body,
      )}
    </>
  );
}
