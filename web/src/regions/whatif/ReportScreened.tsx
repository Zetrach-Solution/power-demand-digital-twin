import type { i18n as I18n } from "i18next";
import { useTranslation } from "react-i18next";
import { PlaceName } from "@/components/PlaceName";
import { useBundle, useScenarioStations } from "@/data/hooks";
import type { Lang, ScenarioRunStations, ScenarioScreenKpi } from "@/data/types";
import { nf } from "@/lib/time";
import { ColumnsTable, TABLE } from "./ScenarioReport";
import { areaScreened, figuresOf, rowsShown, type Modification } from "./whatIf";

// The printed report's "Substations screened" (#2128): the first STATIONS_MAX rows of a multi-site or area screening in the on-screen table's opening order,
// as the route serves them. Nothing here sorts.
// Sites.tsx should import `openingOrder` from here once #2102 has merged.

type Row = ScenarioRunStations["stations"][number];
/** The firm-size row of the first part's kind, as the screen's table heads its column. */
const FIRM_ROW = { add_load: "What-if, flexible, firm size", add_pv: "What-if, pv, firm size" } as const;

/** An order the screen offers: a constraint KPI or the first part's firm size (the revenue order is not offered yet, so not printed). */
type Opening = ScenarioScreenKpi | "firm_size_kw";

/** The order the on-screen table opens on: the first part's firm size where it is an added load or PV, otherwise the overload hours. */
export const openingOrder = (first: Modification["type"] | undefined): Opening =>
  first === "add_load" || first === "add_pv" ? "firm_size_kw" : "overload_hours";

/** A printed row: its number from 1, its key and name, its reason where not counted (grid-web's `notCounted`), and its value cells for the order. */
export type PrintedRow = { n: string; key: string; name: string; reason: string | null; cells: string[] };

/** The rows the page prints: the first STATIONS_MAX of the route's answer, in its order (`rowsShown`), formatted as the screen formats them. */
export function printedRows(
  all: readonly Row[],
  order: Opening,
  nameOf: (key: string) => string,
  i18n: I18n,
  lang: Lang,
): PrintedRow[] {
  const t = i18n.getFixedT(lang, "headroom");
  const tg = i18n.getFixedT(lang, "grid-web");
  const { figure, change } = figuresOf(t, lang);
  const reasonOf = (code: string | null) =>
    code && i18n.exists(`notCounted.${code}`, { ns: "grid-web", lng: lang })
      ? tg(`notCounted.${code}`)
      : tg("Card, not counted");
  return rowsShown(all, false).map((r, i) => {
    let cells: string[];
    if (order === "firm_size_kw")
      cells = [r.firm_size_kw === null ? "" : `${nf(r.firm_size_kw, lang, 0)} ${t("What-if, unit, power")}`];
    else {
      const v = r.kpis[order];
      cells = [
        v.base === null ? "" : figure(v.base, order),
        v.scenario === null ? "" : figure(v.scenario, order),
        v.change === null ? "" : change(v.change, order),
      ];
    }
    return {
      n: nf(i + 1, lang, 0),
      key: r.station_id,
      name: nameOf(r.station_id),
      reason: r.counted ? null : reasonOf(r.reason),
      cells,
    };
  });
}

/** "Substations screened" on the printed page, across both columns; nothing while the route is read or where it refuses. */
export function ReportScreened({
  runId,
  first,
  focus,
  lang,
}: {
  runId: string;
  first: Modification["type"] | undefined;
  focus: string;
  lang: Lang;
}) {
  const { t, i18n } = useTranslation("headroom");
  const order = openingOrder(first);
  const firm = order === "firm_size_kw";
  const screened = useScenarioStations(runId, order, true);
  const bundle = useBundle().data;
  const units = bundle?.units ?? [];
  const all = screened.data?.stations ?? [];
  if (all.length === 0) return null;
  const rows = printedRows(all, order, (key) => units.find((u) => u.key === key)?.name ?? key, i18n, lang);
  const counted = all.filter((r) => r.counted).length;
  const code = areaScreened(
    units,
    all.map((r) => r.station_id),
  );
  const area = code === null ? null : (bundle?.areaNames[code]?.[lang] ?? code);
  const firmRow = first === "add_pv" ? FIRM_ROW.add_pv : FIRM_ROW.add_load;
  const heads = firm
    ? [t(firmRow)]
    : [t("What-if, column, base"), t("What-if, column, scenario"), t("What-if, column, change")];
  return (
    <section className="space-y-0.5 print:col-span-2" data-testid="whatif-report-screened">
      <ColumnsTable
        caption={t("What-if, sites, table")}
        rows={[[t("What-if, sites, order"), t(firm ? "What-if, sites, order, firm" : "What-if, kpi, overload_hours")]]}
        testId="whatif-report-screened-order"
      />
      <p data-testid="whatif-report-screened-scope">
        {area !== null && `${t("What-if, sites, scope, area", { area })} `}
        {t(firm ? "What-if, sites, scope, firm" : "What-if, sites, scope", {
          counted: nf(counted, lang, 0),
          n: nf(all.length, lang, 0),
        })}
        {counted < all.length && ` ${t("What-if, sites, scope, rest", { rest: nf(all.length - counted, lang, 0) })}`}
      </p>
      <table className={`${TABLE} tabular-nums`} data-testid="whatif-report-screened-table">
        <thead>
          <tr>
            <td />
            <th scope="col" className="font-normal">
              {t("What-if, sites, substation")}
            </th>
            {heads.map((h) => (
              <th key={h} scope="col" className="font-normal">
                {h}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => {
            // The template "{name} ({key})" around the name, so the name keeps its own language tag (PlaceName).
            const [before, after] = t("What-if, assumptions, station", { name: "\u0001", key: r.key }).split("\u0001");
            return (
              <tr
                key={r.key}
                className="border-t border-black/20 align-top"
                data-testid="whatif-report-screened-row"
                data-key={r.key}
                data-counted={r.reason === null}
              >
                <td className="pr-1">{r.n}</td>
                <th scope="row" className="pr-2 font-normal" aria-current={r.key === focus || undefined}>
                  {before}
                  <PlaceName text={r.name} />
                  {after}
                  {r.reason !== null && <span className="block">{r.reason}</span>}
                </th>
                {r.cells.map((c, i) => (
                  <td key={i} className="pr-2">
                    {c}
                  </td>
                ))}
              </tr>
            );
          })}
        </tbody>
      </table>
      <p data-testid="whatif-report-screened-caveat">{t("What-if, sites, caveat")}</p>
    </section>
  );
}
