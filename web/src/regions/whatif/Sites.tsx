import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { PlaceName } from "@/components/PlaceName";
import { useBundle, useScenarioStations } from "@/data/hooks";
import { gridData } from "@/data/index";
import type { Lang, ScenarioScreenKpi } from "@/data/types";
import { button } from "@/lib/controlStyles";
import { downloadFile } from "@/lib/export";
import { centresView } from "@/lib/geo";
import { searchUnits } from "@/lib/search";
import { nf } from "@/lib/time";
import { useMapCommand } from "@/state/mapCommand";
import { useGrid } from "@/state/store";
import { REVENUE_HEADS, yenCell } from "./ReportScreened";
import {
  STATIONS_MAX,
  areaScreened,
  areaStations,
  figuresOf,
  priceUsedOf,
  refusalRow,
  rowsShown,
  screenOrders,
  type FirstPart,
  type ScreenOrder,
} from "./whatIf";

// Multi-site screening (#1940): the form's "Also screen at", and a run's stations as the API orders them. The order is the API's: nothing here sorts.
// Area screening (#2022): the same at every counted substation of one area, ordered by the first part's firm size, or by the first store's trading
// revenue (#2073).

/** The first part's own firm size, the largest first: the default where the first part is an added load or PV, the kinds that have one. */
const FIRM = "firm_size_kw" satisfies ScreenOrder;
/** The first store's trading revenue, the largest first: the default where the first part is an arbitrage store. */
const REVENUE = "arbitrage_revenue_yen" satisfies ScreenOrder;
/** The orders the table offers (`screenOrders`): a constraint KPI, the firm size or the trading revenue. */
type Order = ScreenOrder;
/** The firm-size row of the first part's kind, as the result's connection table labels it. */
const FIRM_ROW = { add_load: "What-if, flexible, firm size", add_pv: "What-if, pv, firm size" } as const;

/**
 * Where the project is screened (#2022): "these substations", the chips (`SitesChips`), or every counted substation of the inspector's station's area
 * (`areaStations`), whose count is stated before Run. The order of the area's stations is the API's once run.
 */
export function SitesField({
  id,
  focus,
  sites,
  area,
  lang,
  onChange,
  onArea,
}: {
  id: string;
  focus: string;
  sites: string[];
  area: boolean;
  lang: Lang;
  onChange: (sites: string[]) => void;
  onArea: (area: boolean) => void;
}) {
  const { t } = useTranslation("headroom");
  const bundle = useBundle().data;
  const units = bundle?.units ?? [];
  const code = units.find((u) => u.key === focus)?.area;
  const name = code ? (bundle?.areaNames[code]?.[lang] ?? code) : "";
  const n = areaStations(units, focus).length;
  return (
    <fieldset className="space-y-1" data-testid="whatif-where">
      <legend>{t("What-if, sites, where")}</legend>
      {[false, true].map((on) => (
        <label key={String(on)} className="flex items-center gap-1 max-desk:min-h-11">
          <input
            type="radio"
            name={`${id}-where`}
            checked={area === on}
            onChange={() => onArea(on)}
            data-testid={on ? "whatif-where-area" : "whatif-where-these"}
          />
          {on ? t("What-if, sites, area", { area: name }) : t("What-if, sites, these")}
        </label>
      ))}
      {area ? (
        <p className="text-xs text-mute" role="status" data-testid="whatif-area-count">
          {t("What-if, sites, area, count", { n: nf(n, lang, 0), area: name })}
        </p>
      ) : (
        <SitesChips id={id} focus={focus} sites={sites} lang={lang} onChange={onChange} />
      )}
    </fieldset>
  );
}

/**
 * The substations the project is also screened at, beside the inspector's: a search over the bundle's units (`searchUnits`), each pick a removable chip in the
 * order added, at most STATIONS_MAX stations in all. Focus returns to the search once a chip is added or removed (WCAG 2.4.3).
 */
function SitesChips({
  id,
  focus,
  sites,
  lang,
  onChange,
}: {
  id: string;
  focus: string;
  sites: string[];
  lang: Lang;
  onChange: (sites: string[]) => void;
}) {
  const { t } = useTranslation("headroom");
  const units = useBundle().data?.units ?? [];
  const [text, setText] = useState("");
  const input = useRef<HTMLInputElement>(null);
  const shown = sites.filter((s) => s !== focus);
  const full = shown.length + 1 >= STATIONS_MAX;
  const hits = full ? [] : searchUnits(units, text).filter((h) => h.unit.key !== focus && !shown.includes(h.unit.key));
  const nameOf = (key: string) => units.find((u) => u.key === key)?.name ?? key;
  const set = (next: string[]) => {
    onChange(next);
    setText("");
    // the search is drawn again when a removal leaves room: focus it once it is there
    requestAnimationFrame(() => (input.current ?? document.getElementById(`${id}-sites-full`))?.focus());
  };
  return (
    <div className="space-y-1" data-testid="whatif-sites">
      <label className="block" htmlFor={`${id}-sites`}>
        {t("What-if, sites")}
      </label>
      {shown.length > 0 && (
        <ul className="flex flex-wrap gap-1">
          {shown.map((key) => (
            <li
              key={key}
              className="flex items-center gap-1 rounded-ctl border border-line px-2"
              data-testid="whatif-site"
              data-key={key}
            >
              <PlaceName text={nameOf(key)} />
              <button
                type="button"
                className="px-1 max-desk:min-h-11"
                aria-label={t("What-if, sites, remove", { name: nameOf(key) })}
                onClick={() => set(shown.filter((s) => s !== key))}
                data-testid="whatif-site-remove"
              >
                ×
              </button>
            </li>
          ))}
        </ul>
      )}
      {full ? (
        <p id={`${id}-sites-full`} tabIndex={-1} className="text-xs text-mute" data-testid="whatif-sites-full">
          {t("What-if, sites, full", { max: nf(STATIONS_MAX, lang, 0) })}
        </p>
      ) : (
        <input
          ref={input}
          id={`${id}-sites`}
          type="search"
          autoComplete="off"
          className="min-h-7 w-full rounded-ctl border border-line bg-surface px-2 max-desk:min-h-11"
          value={text}
          onChange={(e) => setText(e.target.value)}
          aria-describedby={`${id}-sites-hint`}
          data-testid="whatif-sites-search"
        />
      )}
      <p id={`${id}-sites-hint`} className="text-xs text-mute">
        {t("What-if, sites, hint", { more: nf(STATIONS_MAX - 1, lang, 0) })}
      </p>
      {hits.length > 0 && (
        <ul className="space-y-1" data-testid="whatif-sites-hits">
          {hits.map(({ unit }) => (
            <li key={unit.key}>
              <button
                type="button"
                className={button()}
                onClick={() => set([...shown, unit.key])}
                data-testid="whatif-sites-hit"
                data-key={unit.key}
              >
                <PlaceName text={unit.name} /> · {unit.key}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/**
 * A run's stations (#1940), above the result at the station shown: the API's rows in its order by the KPI chosen, which the control reads again, counted
 * substations first and those not counted after them with their reason, the scope line, the file of the rows in that order (#1957) and the thermal-only
 * caveat. A row opens its substation on the same run;
 * the row acted on keeps focus, as nothing it holds is drawn again (#1698). While it is shown, the headroom map rings the run's stations (the store's `screening`,
 * #1989), and "Show on map" fits the map to them by the grid's rule (`centresView`); the button keeps focus.
 * Where the first part is an added load or PV, the firm-size order is offered and is the default (#2022); where it is an arbitrage store, the trading-revenue
 * order, with its two revenue columns beside the price used (#2073). Past STATIONS_MAX rows, the first STATIONS_MAX
 * are shown in the API's order with "Show all", which moves focus to the first row it adds; the rings follow the rows shown. A run at every counted
 * substation of one area names the area in the scope line.
 * Under the firm-size or revenue order, "Colour the map by firm size" or "by trading revenue" (aria-pressed) sets the store's `screeningLayer` from every row
 * of the run (#2034, #2073), which the headroom map draws in place of its fill; "Download GeoJSON" fetches the same file as GeoJSON for a GIS.
 */
export function ScreenedStations({
  runId,
  focus,
  first,
  lang,
  onOpen,
}: {
  runId: string;
  focus: string;
  first: FirstPart;
  lang: Lang;
  onOpen: (key: string) => void;
}) {
  const { t } = useTranslation("headroom");
  const { t: tg, i18n } = useTranslation("grid-web");
  const heading = useId();
  const firmRow = first?.type === "add_load" || first?.type === "add_pv" ? FIRM_ROW[first.type] : null;
  const orders = screenOrders(first);
  const [order, setOrder] = useState<Order>(orders[0]!);
  const screened = useScenarioStations(runId, order, true);
  // The constraint KPI the table pairs, null by firm size or revenue: their columns are the first part's firm size or the store's two revenues.
  const kpi: ScenarioScreenKpi | null = order === FIRM || order === REVENUE ? null : order;
  const bundle = useBundle().data;
  const units = bundle?.units ?? [];
  const { figure, change } = figuresOf(t, lang);
  const all = screened.data?.stations ?? [];
  const [whole, setWhole] = useState(false);
  const rows = rowsShown(all, whole);
  const counted = all.filter((r) => r.counted).length;
  const [failed, setFailed] = useState(false);
  const code = areaScreened(
    units,
    all.map((r) => r.station_id),
  );
  const area = code === null ? null : (bundle?.areaNames[code]?.[lang] ?? code);
  // The curve each row's arbitrage store was priced on (#2102), a column only in a run that has one; `{area}` is the bundle's name of the row's utility.
  const priced = all.some((r) => r.price_curve !== null);
  const priceOf = (key: string, r: (typeof all)[number]) => {
    const unit = units.find((u) => u.key === key)?.area;
    return priceUsedOf(r, unit ? (bundle?.areaNames[unit]?.[lang] ?? unit) : undefined, t) ?? "";
  };
  // "Show all" moves focus to the first row it adds, as the button goes (WCAG 2.4.3).
  const table = useRef<HTMLTableElement>(null);
  const showAll = () => {
    setWhole(true);
    requestAnimationFrame(() =>
      table.current?.querySelectorAll<HTMLElement>('[data-testid="whatif-screened-open"]')[STATIONS_MAX]?.focus(),
    );
  };
  // The map's rings: the rows shown in the route's order, kept while a new order is read and dropped when the run changes or the table goes.
  const setScreening = useGrid((s) => s.setScreening);
  const keys = rows.map((r) => r.station_id);
  const keysKey = keys.join("|");
  useEffect(() => {
    if (keys.length > 0) setScreening(keys);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [keysKey, setScreening]);
  useEffect(() => () => setScreening([]), [runId, setScreening]);
  // The map's layer under the firm-size (#2034) or revenue (#2073) order: every row of the run, not only the rows shown, while the toggle is pressed; a new
  // order, or leaving the run with the rings, clears it.
  const layer = useGrid((s) => s.screeningLayer);
  const setLayer = useGrid((s) => s.setScreeningLayer);
  const measure = order === FIRM ? "firm" : order === REVENUE ? "revenue" : null;
  const layerOffered = measure !== null && all.length > 1;
  useEffect(() => {
    setLayer(null);
  }, [order, setLayer]);
  const toggleLayer = () =>
    setLayer(
      layer !== null || !first || measure === null
        ? null
        : {
            values: Object.fromEntries(
              all.map((r) => [r.station_id, measure === "firm" ? r.firm_size_kw : r.arbitrage_revenue_yen]),
            ),
            counted: Object.fromEntries(all.map((r) => [r.station_id, r.counted])),
            part: first.type,
            measure,
          },
    );
  const fly = useMapCommand((s) => s.fly);
  const fit = useMapCommand((s) => s.fit);
  const showOnMap = () => {
    const keep = new Set(keys);
    const view = centresView(units, (u) => keep.has(u.key));
    if (view?.kind === "fly") fly(view.to);
    else if (view) fit(view.box);
  };
  // The file is the data side's, in the stations route's order for the control's KPI (#1957), as CSV or GeoJSON for a GIS (#2034); the button acted on
  // keeps focus.
  const save = async (format: "csv" | "geojson") => {
    setFailed(false);
    try {
      const file = await gridData.getScenarioExport(runId, format, lang, undefined, order);
      downloadFile(file.filename, file.text, format === "csv" ? "text/csv" : "application/geo+json");
    } catch {
      setFailed(true);
    }
  };
  const reasonOf = (code: string | null) =>
    code && i18n.exists(`notCounted.${code}`, { ns: "grid-web" }) ? tg(`notCounted.${code}`) : tg("Card, not counted");
  return (
    <section className="space-y-1" aria-labelledby={heading} data-testid="whatif-screened">
      <h4 id={heading} className="font-semibold">
        {t("What-if, sites, table")}
      </h4>
      <label className="block text-xs" htmlFor={`${heading}-order`}>
        {t("What-if, sites, order")}
      </label>
      <select
        id={`${heading}-order`}
        className="min-h-7 w-full rounded-ctl border border-line bg-surface px-2 max-desk:min-h-11"
        value={order}
        onChange={(e) => setOrder(e.target.value as Order)}
        data-testid="whatif-screened-order"
      >
        {orders.map((k) => (
          <option key={k} value={k}>
            {t(
              k === FIRM
                ? "What-if, sites, order, firm"
                : k === REVENUE
                  ? "What-if, sites, order, revenue"
                  : `What-if, kpi, ${k}`,
            )}
          </option>
        ))}
      </select>
      {screened.error != null && <p role="alert">{t(refusalRow(screened.error))}</p>}
      {all.length > 0 && (
        <p className="text-xs text-mute" data-testid="whatif-screened-scope">
          {area !== null && `${t("What-if, sites, scope, area", { area })} `}
          {t(
            order === FIRM
              ? "What-if, sites, scope, firm"
              : order === REVENUE
                ? "What-if, sites, scope, revenue"
                : "What-if, sites, scope",
            {
              counted: nf(counted, lang, 0),
              n: nf(all.length, lang, 0),
            },
          )}
          {counted < all.length && ` ${t("What-if, sites, scope, rest", { rest: nf(all.length - counted, lang, 0) })}`}
        </p>
      )}
      {rows.length > 0 && (
        <table ref={table} className="w-full text-left text-xs" data-testid="whatif-screened-table">
          <thead>
            <tr>
              <th scope="col">{t("What-if, sites, substation")}</th>
              {order === FIRM ? (
                <th scope="col">{t(firmRow ?? FIRM_ROW.add_load)}</th>
              ) : order === REVENUE ? (
                REVENUE_HEADS.map((h) => (
                  <th key={h} scope="col">
                    {t(h)}
                  </th>
                ))
              ) : (
                <>
                  <th scope="col">{t("What-if, column, base")}</th>
                  <th scope="col">{t("What-if, column, scenario")}</th>
                  <th scope="col">{t("What-if, column, change")}</th>
                </>
              )}
              {priced && <th scope="col">{t("What-if, price, used")}</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const v = kpi === null ? null : r.kpis[kpi];
              return (
                <tr
                  key={r.station_id}
                  data-testid="whatif-screened-row"
                  data-key={r.station_id}
                  data-counted={r.counted}
                >
                  <th scope="row" className="font-normal">
                    <button
                      type="button"
                      className="text-left underline"
                      aria-current={r.station_id === focus || undefined}
                      onClick={() => onOpen(r.station_id)}
                      data-testid="whatif-screened-open"
                    >
                      <PlaceName text={units.find((u) => u.key === r.station_id)?.name ?? r.station_id} />
                    </button>
                    {!r.counted && <span className="block text-mute">{reasonOf(r.reason)}</span>}
                  </th>
                  {order === REVENUE ? (
                    <>
                      <td data-testid="whatif-screened-revenue">{yenCell(r.arbitrage_revenue_yen, t, lang)}</td>
                      <td data-testid="whatif-screened-revenue-lost">
                        {yenCell(r.arbitrage_revenue_lost_to_margin_yen, t, lang)}
                      </td>
                    </>
                  ) : v === null || kpi === null ? (
                    <td data-testid="whatif-screened-firm">
                      {r.firm_size_kw === null ? "" : `${nf(r.firm_size_kw, lang, 0)} ${t("What-if, unit, power")}`}
                    </td>
                  ) : (
                    <>
                      <td>{v.base === null ? "" : figure(v.base, kpi)}</td>
                      <td>{v.scenario === null ? "" : figure(v.scenario, kpi)}</td>
                      <td>{v.change === null ? "" : change(v.change, kpi)}</td>
                    </>
                  )}
                  {priced && <td data-testid="whatif-screened-price">{priceOf(r.station_id, r)}</td>}
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
      {rows.length < all.length && (
        <button type="button" className={button()} onClick={showAll} data-testid="whatif-screened-all">
          {t("What-if, sites, show all", { n: nf(all.length, lang, 0) })}
        </button>
      )}
      {rows.length > 0 && (
        <div className="flex flex-wrap gap-1">
          <button
            type="button"
            className={button()}
            onClick={() => void save("csv")}
            data-testid="whatif-screened-download"
          >
            {t("What-if, sites, download")}
          </button>
          <button
            type="button"
            className={button()}
            onClick={() => void save("geojson")}
            aria-label={t("What-if, sites, download, geojson, name")}
            data-testid="whatif-screened-geojson"
          >
            {t("What-if, sites, download, geojson")}
          </button>
          <button
            type="button"
            className={button()}
            onClick={showOnMap}
            aria-label={t("What-if, sites, show on map, name", { n: nf(rows.length, lang, 0) })}
            data-testid="whatif-screened-show"
          >
            {t("What-if, sites, show on map")}
          </button>
          {layerOffered && (
            <button
              type="button"
              className={button()}
              aria-pressed={layer !== null}
              onClick={toggleLayer}
              data-testid={measure === "revenue" ? "whatif-screened-revenue-layer" : "whatif-screened-firm-layer"}
            >
              {t(measure === "revenue" ? "What-if, sites, colour by revenue" : "What-if, sites, colour by firm size")}
            </button>
          )}
        </div>
      )}
      {failed && (
        <p role="alert" data-testid="whatif-download-failed">
          {t("Export, not created", { ns: "workbench-controls" })}
        </p>
      )}
      <p className="text-xs text-mute" data-testid="whatif-screened-caveat">
        {t("What-if, sites, caveat")}
      </p>
    </section>
  );
}
