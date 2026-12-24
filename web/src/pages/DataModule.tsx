import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import type { TFunction } from "i18next";
import { useTranslation } from "react-i18next";
import { useNavigate, useSearchParams } from "react-router-dom";
import { useBundle, useHeadroomMap, useReachedShare } from "@/data/hooks";
import type { Lang } from "@/data/types";
import {
  buildRows,
  filterRows,
  effectiveSort,
  ORDER_ROWS,
  isFiltered,
  paramsToState,
  orderCounts,
  sortRows,
  stateToParams,
  type GridState,
  type Row,
  type SortColumn,
  type Status,
  windowRange,
} from "@/lib/stationGrid";
import { queryState, type QueryState } from "@/lib/queryState";
import { returnFocusTo } from "@/lib/returnFocus";
import { useModal } from "@/lib/useModal";
import { longDate } from "@/lib/time";
import { cn } from "@/lib/utils";
import { nf } from "@/lib/time";
import { PlaceName } from "@/components/PlaceName";
import { PanelSkeleton, Skeleton } from "@/components/Skeleton";
import { StationExport } from "@/components/StationExport";
import { HeadroomDisplayRegion } from "@/regions/headroom/HeadroomDisplay";
import { useBand } from "@/shell/band";
import { useGrid } from "@/state/store";
import { DataTabs, dataPanel } from "./DataTabs";

/** The height of a desktop row, and how many rows beyond the window are drawn: the grid draws only the rows in view, so every one of them is reachable by scrolling. */
const ROW_H = 52;
const OVERSCAN = 8;
/** A phone card has a fixed height (every line truncates), so the list can be windowed like the table; the gap is part of the slot. */
/** A card's body, and under it the row of the card's own link to the map. */
const CARD_BODY = 128;
const CARD_H = 176;

/**
 * The Data entry: the station grid (docs/design/spec-station-grid.md). Every row of the register is reachable by scrolling; the filters are on the register's own attributes (area,
 * municipality) and on whether the reverse-flow side has a value, never on how large it is; the order is the register's own (area, then key) or one of its own attributes the person
 * chooses, and no headroom column can order the rows. A row opens the same card the map uses, in a drawer. Words are the PM's rows (no row, no line).
 */
export default function DataModule() {
  const { t, i18n } = useTranslation("workbench-controls");
  const lang = i18n.language as Lang;
  const has = (k: string) => i18n.exists(k, { ns: "workbench-controls" });
  const { t: ts } = useTranslation("shell");
  // Each query's state (#2157): a bundle or a headroom map still loading, or one that failed, is never drawn as "nothing" or as "no value".
  const bundleQuery = useBundle();
  const bundle = bundleQuery.data;
  const loadQuery = useHeadroomMap("load");
  const generationQuery = useHeadroomMap("reverse");
  const load = loadQuery.data;
  const generation = generationQuery.data;
  const sides = { load: queryState(loadQuery), generation: queryState(generationQuery) };
  const share = useReachedShare();
  // The card's full caveat, as a visible line above the grid: one source for both.
  const { t: th } = useTranslation("headroom");
  const hasCaveat = i18n.exists("Headroom, caveat, member, lead", { ns: "headroom" });
  const [params, setParams] = useSearchParams();
  const state = useMemo(() => paramsToState(params), [params]);
  const setState = (next: GridState) => setParams(stateToParams(next, new URLSearchParams(params)), { replace: true });
  const units = bundle?.units;
  const areaOrder = useMemo(() => bundle?.areas ?? [], [bundle]);
  const rows = useMemo(
    () => (units ? buildRows(units, load?.values, generation?.values) : []),
    [units, load, generation],
  );
  // An order by a headroom value is offered, and followed from the address, only where its key line and both count lines are served in the page's language (decision 0044): otherwise the
  // grid keeps the default order and draws no order lines.
  const orderServed = ORDER_ROWS.every((k) => i18n.getResource(lang, "workbench-controls", k) !== undefined);
  const sort = effectiveSort(state.sort, orderServed);
  const filtered = useMemo(() => filterRows(rows, state), [rows, state]);
  const shown = useMemo(() => sortRows(filtered, sort, areaOrder), [filtered, sort, areaOrder]);
  const counts = orderCounts(shown, sort);
  const muniAreas = useMemo(() => {
    const pairs = new Map<string, Set<string>>();
    for (const r of rows) {
      const m = r.unit.municipality;
      if (m) pairs.set(m, (pairs.get(m) ?? new Set<string>()).add(r.unit.area));
    }
    return [...pairs].flatMap(([m, areas]) => [...areas].map((a): [string, string] => [m, a]));
  }, [rows]);
  const [drawer, setDrawer] = useState<string | null>(null);
  // What had the focus when the drawer opened (the row's name button or the phone card): the focus goes back to it when the drawer closes.
  const opener = useRef<HTMLElement | null>(null);
  // The rows ticked for the map. The map receives them only when the person chooses Show on map; they are kept in the store so that Back from the map finds them still ticked.
  const tickedKeys = useGrid((s) => s.ticked);
  const ticked = useMemo<ReadonlySet<string>>(() => new Set(tickedKeys), [tickedKeys]);
  const setTicked = (s: ReadonlySet<string>) => useGrid.getState().setTicked([...s]);
  const navigate = useNavigate();
  const [sheet, setSheet] = useState<"filters" | "sort" | null>(null);
  if (!has("Grid, heading")) return null;
  if (!bundle) {
    const failed = queryState(bundleQuery) === "error";
    return (
      <div className="flex min-h-0 flex-1 flex-col" data-testid="data-module">
        <DataTabs />
        <div {...dataPanel("register")} aria-busy={failed ? undefined : "true"} className="p-4 md:p-6">
          {failed ? (
            <p role="alert" className="text-sm" data-testid="grid-could-not-load">
              {ts("Shell, load failed")}
            </p>
          ) : (
            <PanelSkeleton />
          )}
        </div>
      </div>
    );
  }
  // A filter on the reverse-flow side, or an order by a headroom side, while that side's map is unsettled: the list is replaced by the busy shape or the alert, never sorted on nothing.
  const sortSide = sort?.column === "load" || sort?.column === "generation" ? sides[sort.column] : "value";
  const blocking = [state.status ? sides.generation : "value", sortSide];
  const blocked = blocking.includes("error") ? "error" : blocking.includes("pending") ? "pending" : null;
  const headroomFailed = sides.load === "error" || sides.generation === "error";
  const areaName = (a: string) => bundle.areaNames[a]?.[lang] ?? a;
  const built = bundle.opening.asOf ? longDate(bundle.opening.asOf, lang) : undefined;
  // The municipalities offered are those of the chosen areas (every area's when none is chosen): one of another area would only give an empty list.
  const inAreas = (a: string) => state.areas.length === 0 || state.areas.includes(a);
  const municipalities = [
    ...new Set(
      rows
        .filter((r) => inAreas(r.unit.area))
        .map((r) => r.unit.municipality)
        .filter((m): m is string => !!m),
    ),
  ].sort();
  const open = (key: string) => {
    const at = document.activeElement;
    // A click on a row's cell leaves the focus on <body>: there is no opener then, and the list takes the focus back.
    opener.current = at instanceof HTMLElement && at !== document.body && !at.closest("[data-grid-drawer]") ? at : null;
    useGrid.getState().select(key);
    setDrawer(key);
  };
  const closeDrawer = () => {
    // The list shown (the table at tablet and desktop, the cards on a phone) when the opener has scrolled out of the window and left the document; never <body>.
    const list = [...document.querySelectorAll<HTMLElement>("[data-drawer-return]")].find(
      (e) => e.getClientRects().length > 0,
    );
    returnFocusTo(opener.current, list)?.focus();
    opener.current = null;
    setDrawer(null);
  };
  const filterLabels = [
    ...state.areas.map(areaName),
    ...state.municipalities,
    ...(state.status
      ? [t(`Grid, filter, reverse-flow value, ${state.status === "value" ? "has a value" : "no value"}`)]
      : []),
    ...(state.text.trim() ? [state.text.trim()] : []),
  ];
  const showOnMap = (keys: string[]) => {
    if (keys.length === 0) return;
    // The map rings them and fits to them once (the arrival state says so); its colour scale is the served one and does not change. They are not the selection: no key goes
    // to the address, the compare chart or a series request, however many are ticked.
    useGrid.getState().show(keys);
    const lang = params.get("lang");
    navigate(`/map?layer=headroom${lang ? `&lang=${lang}` : ""}`, { state: { show: true } });
  };
  // The list the export panel starts from: the rows as shown, after the filters, the search and the map-view toggle, with the filters in words for the file's header.
  const exportList = { keys: shown.map((r) => r.unit.key), filters: filterLabels.join(", ") };
  const sortBy = (column: SortColumn) => {
    const cur = state.sort;
    const next = cur?.column === column ? (cur.dir === "asc" ? "desc" : null) : "asc";
    setState({ ...state, sort: next ? { column, dir: next } : null });
  };
  const sortState = (c: SortColumn) =>
    sort?.column === c ? (sort.dir === "asc" ? "ascending" : "descending") : "none";
  const controls = (
    <FilterBar
      state={state}
      setState={setState}
      areas={areaOrder}
      areaName={areaName}
      municipalities={municipalities}
      muniAreas={muniAreas}
      t={t}
      has={has}
    />
  );
  return (
    <div className="flex min-h-0 flex-1 flex-col" data-testid="data-module">
      <DataTabs />
      <div
        {...dataPanel("register")}
        className="flex min-h-0 flex-1 flex-col gap-3 p-4 md:p-6"
        data-testid="station-grid"
      >
        <h2 className="text-xl font-semibold">{t("Grid, heading")}</h2>
        {has("Grid, search, placeholder") && (
          <input
            type="search"
            className="min-h-11 w-full max-w-xl rounded-md border border-line bg-surface px-3 text-sm"
            placeholder={t("Grid, search, placeholder")}
            aria-label={t("Grid, search, placeholder")}
            value={state.text}
            onChange={(e) => setState({ ...state, text: e.target.value })}
            data-testid="grid-search"
          />
        )}
        {/* Tablet and desktop: the filters in a bar. A phone has them in a sheet, with the sort. */}
        <div className="hidden md:block">{controls}</div>
        <div className="flex gap-2 md:hidden">
          {has("Grid, filters") && (
            <button
              type="button"
              className="min-h-11 rounded-md border border-line px-3 text-sm font-medium"
              aria-expanded={sheet === "filters"}
              onClick={() => setSheet(sheet === "filters" ? null : "filters")}
              data-testid="grid-filters-button"
            >
              {t("Grid, filters")}
            </button>
          )}
          {has("Grid, sort") && (
            <button
              type="button"
              className="min-h-11 rounded-md border border-line px-3 text-sm font-medium"
              aria-expanded={sheet === "sort"}
              onClick={() => setSheet(sheet === "sort" ? null : "sort")}
              data-testid="grid-sort-button"
            >
              {t("Grid, sort")}
            </button>
          )}
        </div>
        {sheet === "filters" && (
          <div className="rounded-card border border-line p-3 md:hidden" data-testid="grid-sheet-filters">
            {controls}
          </div>
        )}
        {sheet === "sort" && (
          <div
            className="flex flex-col gap-1 rounded-card border border-line p-3 md:hidden"
            data-testid="grid-sheet-sort"
          >
            {(
              [
                "station",
                "area",
                "municipality",
                "capacity",
                ...(orderServed ? (["load", "generation"] as const) : []),
              ] as SortColumn[]
            ).map((c) => (
              <button
                key={c}
                type="button"
                className="min-h-11 text-left text-sm"
                aria-pressed={sort?.column === c}
                onClick={() => sortBy(c)}
              >
                {columnLabel(c, t)}
                {sort?.column === c ? ` · ${t(`Grid, sort, ${sort.dir === "asc" ? "ascending" : "descending"}`)}` : ""}
              </button>
            ))}
          </div>
        )}
        {counts && orderServed && !blocked && (
          <div className="text-xs text-mute" data-testid="grid-order-lines">
            <p data-testid="grid-order-key">{t("Grid, order, headroom, key")}</p>
            <p data-testid="grid-order-count">
              {counts.none === 0
                ? t("Grid, order, headroom, count, all", { m: nf0(shown.length, lang), count: shown.length })
                : t("Grid, order, headroom, count", {
                    n: nf0(counts.withValue, lang),
                    m: nf0(shown.length, lang),
                    none: nf0(counts.none, lang),
                    count: counts.withValue,
                  })}
            </p>
          </div>
        )}
        {has("Grid, count") && built && !blocked && (
          <div className="flex flex-wrap items-center gap-3">
            <p className="text-xs text-mute" data-testid="grid-count">
              {t("Grid, count", { shown: nf0(shown.length, lang), total: nf0(rows.length, lang), date: built })}
            </p>
            <StationExport list={exportList} />
            {has("Grid, show on map") && ticked.size > 0 && (
              <button
                type="button"
                className="min-h-11 rounded-md border border-line px-3 text-sm font-medium"
                onClick={() => showOnMap([...ticked])}
                data-testid="grid-show-on-map"
              >
                {t("Grid, show on map")} · {nf0(ticked.size, lang)}
              </button>
            )}
          </div>
        )}
        {has("Grid, column, headroom note") && share !== undefined && (
          <p className="text-xs text-mute" data-testid="grid-share-note">
            {t("Grid, column, headroom note", { share })}
          </p>
        )}
        {has("Grid, column, operating capacity, note") && (
          <p className="text-xs text-mute" data-testid="grid-capacity-note">
            {t("Grid, column, operating capacity, note")}
          </p>
        )}
        {hasCaveat && (
          <p className="text-xs text-mute" data-testid="grid-caveat-note">
            {th("Headroom, caveat, member, lead")}
          </p>
        )}
        {headroomFailed && (
          <p role="alert" className="text-sm" data-testid="grid-headroom-could-not-load">
            {ts("Shell, load failed")}
          </p>
        )}
        {blocked === "pending" ? (
          <PanelSkeleton />
        ) : blocked === "error" ? null : shown.length === 0 && rows.length > 0 ? (
          <div className="space-y-2" data-testid="grid-empty">
            {has("Grid, empty") && <p className="text-sm">{t("Grid, empty", { filters: filterLabels.join(", ") })}</p>}
            {has("Grid, empty, clear") && (
              <button
                type="button"
                className="min-h-11 rounded-md border border-line px-3 text-sm font-medium"
                onClick={() =>
                  setState({ ...state, areas: [], municipalities: [], status: null, text: "", inView: false })
                }
                data-testid="grid-empty-clear"
              >
                {t("Grid, empty, clear")}
              </button>
            )}
          </div>
        ) : (
          <>
            <div className="hidden min-h-0 flex-1 md:flex md:flex-col">
              <Table
                rows={shown}
                total={shown.length}
                lang={lang}
                t={t}
                has={has}
                areaName={areaName}
                sortState={sortState}
                sortBy={sortBy}
                orderServed={orderServed}
                open={open}
                ticked={ticked}
                setTicked={setTicked}
                showOnMap={showOnMap}
                active={drawer}
                sides={sides}
              />
            </div>
            <CardList
              rows={shown}
              sides={sides}
              lang={lang}
              t={t}
              has={has}
              areaName={areaName}
              open={open}
              ticked={ticked}
              setTicked={setTicked}
              showOnMap={showOnMap}
            />
          </>
        )}
      </div>
      {drawer && (
        <StationDrawer
          station={drawer}
          name={units?.find((u) => u.key === drawer)?.name ?? drawer}
          t={t}
          has={has}
          onClose={closeDrawer}
        />
      )}
    </div>
  );
}

/**
 * A station's drawer, as a dialog named by its heading (the WAI-ARIA APG Dialog pattern, made responsive; WCAG 2.2 SC 2.4.3, 2.4.11 and 4.1.2). On a phone it covers the list, so it
 * is modal there: `useModal` makes the page behind inert, wraps Tab, focuses Close and closes on Escape. At tablet and desktop it is non-modal: the list beside it stays live (a click
 * on another row switches the station), and this component's own effect moves the focus in, on every station, and closes on an Escape from inside it. The export panel's own
 * Escape (a capture listener that stops it) closes only the panel, so a second Escape closes the drawer.
 */
function StationDrawer({
  station,
  name,
  t,
  has,
  onClose,
}: {
  station: string;
  name: string;
  t: T;
  has: (k: string) => boolean;
  onClose: () => void;
}) {
  const phone = useBand() === "phone";
  const [root, setRoot] = useState<HTMLElement | null>(null);
  const close = useModal(phone ? root : null, onClose);
  const closeButton = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (phone || !root) return;
    (closeButton.current ?? root).focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape" && e.target instanceof Node && root.contains(e.target)) close();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [phone, root, close, station]);
  return (
    <section
      ref={setRoot}
      role="dialog"
      aria-modal={phone ? "true" : undefined}
      aria-labelledby="grid-drawer-name"
      tabIndex={-1}
      className="fixed inset-y-0 right-0 z-30 flex w-full max-w-md flex-col overflow-y-auto border-l border-line bg-surface shadow-float"
      data-grid-drawer=""
      data-testid="grid-drawer"
    >
      {has("Grid, drawer, close") && (
        <button
          ref={closeButton}
          type="button"
          className="min-h-11 shrink-0 self-end px-4 text-sm font-medium underline-offset-2 hover:underline"
          onClick={close}
          data-testid="grid-drawer-close"
        >
          {t("Grid, drawer, close")}
        </button>
      )}
      <h2 id="grid-drawer-name" className="px-4 text-lg font-semibold leading-[22px]" data-testid="grid-drawer-name">
        {name}
      </h2>
      <div className="px-4">
        <StationExport station={station} label="Export, button, substation" testid="station-export-card" />
      </div>
      <HeadroomDisplayRegion />
    </section>
  );
}

const nf0 = (v: number, lang: Lang) => new Intl.NumberFormat(lang === "ja" ? "ja-JP" : "en-GB").format(v);

type T = TFunction<"workbench-controls">;

const columnLabel = (c: SortColumn, t: T): string => {
  switch (c) {
    case "station":
      return t("Grid, column, station");
    case "area":
      return t("Grid, column, area");
    case "municipality":
      return t("Grid, column, municipality");
    case "capacity":
      return t("Grid, column, operating capacity");
    case "load":
      return t("Grid, column, headroom, demand side");
    case "generation":
      return t("Grid, column, headroom, generation side");
    case "key":
      return t("Grid, column, station");
  }
};

/** Each headroom side's map state: a cell of a side still loading is a skeleton, of a side that failed is empty (the page's one alert line says why), never "no value". */
type Sides = Record<"load" | "generation", QueryState>;

/** A headroom value with its unit, or the hatched no-value state (the legend's own row, so the grid and the map say it the same way). */
function valueText(v: number | undefined, lang: Lang, t: T, side: QueryState): ReactNode {
  if (side === "pending") return <CellLoading />;
  if (side === "error") return "";
  return v === undefined ? t("Legend, no value") : nf(v, lang, 1, true);
}

const CellLoading = () => (
  <span className="inline-block align-middle" data-testid="grid-value-loading">
    <Skeleton className="h-3 w-12" />
  </span>
);

/**
 * A filter's popover: a disclosure that closes on Escape (focus returns to its button), on a click or a focus outside it (so it never stays open over the grid when a row opens
 * its drawer), and when another popover opens.
 */
function Popover({ testid, children }: { testid: string; children: ReactNode }) {
  const ref = useRef<HTMLDetailsElement>(null);
  useEffect(() => {
    const close = () => {
      if (ref.current?.open) ref.current.open = false;
    };
    const outside = (e: Event) => {
      if (ref.current?.open && e.target instanceof Node && !ref.current.contains(e.target)) close();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape" || !ref.current?.open) return;
      close();
      ref.current.querySelector("summary")?.focus();
    };
    document.addEventListener("pointerdown", outside);
    document.addEventListener("focusin", outside);
    document.addEventListener("keydown", key);
    return () => {
      document.removeEventListener("pointerdown", outside);
      document.removeEventListener("focusin", outside);
      document.removeEventListener("keydown", key);
    };
  }, []);
  return (
    <details ref={ref} className="relative" data-testid={testid}>
      {children}
    </details>
  );
}

function FilterBar({
  state,
  setState,
  areas,
  areaName,
  municipalities,
  muniAreas,
  t,
  has,
}: {
  state: GridState;
  setState: (s: GridState) => void;
  areas: string[];
  areaName: (a: string) => string;
  municipalities: string[];
  /** Every (municipality, area) pair of the register. */
  muniAreas: [string, string][];
  t: T;
  has: (k: string) => boolean;
}) {
  const [muniText, setMuniText] = useState("");
  const muniShown = municipalities.filter((m) => m.includes(muniText.trim())).slice(0, 60);
  const toggle = (list: string[], v: string) => (list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);
  const chip = "min-h-11 rounded-full border border-line px-3 text-sm";
  return (
    <div className="flex flex-wrap items-start gap-2" data-testid="grid-filters">
      {has("Grid, filter, area") && (
        <Popover testid="grid-filter-area">
          <summary className={cn(chip, "flex cursor-pointer list-none items-center")}>
            {t("Grid, filter, area")}
            {state.areas.length > 0 ? ` · ${state.areas.length}` : ""}
          </summary>
          <div className="absolute z-20 mt-1 max-h-[min(28.5rem,calc(100vh-14rem))] w-60 overflow-y-auto rounded-card border border-line bg-surface p-2 shadow-float">
            {areas.map((a) => (
              <label key={a} className="flex min-h-11 items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  className="accent-accent"
                  checked={state.areas.includes(a)}
                  onChange={() => {
                    const areas = toggle(state.areas, a);
                    // A municipality chosen earlier that lies in none of the areas now chosen is dropped with them.
                    const keep = new Set(
                      muniAreas.filter(([, area]) => areas.length === 0 || areas.includes(area)).map(([m]) => m),
                    );
                    setState({ ...state, areas, municipalities: state.municipalities.filter((m) => keep.has(m)) });
                  }}
                  data-testid={`grid-area-${a}`}
                />
                {areaName(a)}
              </label>
            ))}
          </div>
        </Popover>
      )}
      {has("Grid, filter, municipality") && (
        <Popover testid="grid-filter-municipality">
          <summary className={cn(chip, "flex cursor-pointer list-none items-center")}>
            {t("Grid, filter, municipality")}
            {state.municipalities.length > 0 ? ` · ${state.municipalities.length}` : ""}
          </summary>
          <div className="absolute z-20 mt-1 max-h-80 w-64 overflow-y-auto rounded-card border border-line bg-surface p-2 shadow-float">
            <input
              type="search"
              className="mb-1 min-h-11 w-full rounded-md border border-line px-2 text-sm"
              aria-label={t("Grid, filter, municipality")}
              placeholder={t("Grid, filter, municipality")}
              value={muniText}
              onChange={(e) => setMuniText(e.target.value)}
            />
            {[...state.municipalities.filter((m) => !muniShown.includes(m)), ...muniShown].map((m) => (
              <label key={m} className="flex min-h-11 items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={state.municipalities.includes(m)}
                  onChange={() => setState({ ...state, municipalities: toggle(state.municipalities, m) })}
                  data-testid={`grid-muni-${m}`}
                />
                {m}
              </label>
            ))}
          </div>
        </Popover>
      )}
      {has("Grid, filter, reverse-flow value") &&
        has("Grid, filter, reverse-flow value, has a value") &&
        has("Grid, filter, reverse-flow value, no value") && (
          <Popover testid="grid-filter-status">
            <summary className={cn(chip, "flex cursor-pointer list-none items-center")}>
              {t("Grid, filter, reverse-flow value")}
              {state.status
                ? ` · ${t(`Grid, filter, reverse-flow value, ${state.status === "value" ? "has a value" : "no value"}`)}`
                : ""}
            </summary>
            <div className="absolute z-20 mt-1 w-56 rounded-card border border-line bg-surface p-2 shadow-float">
              {(["value", "none"] as Status[]).map((s) => (
                <label key={s} className="flex min-h-11 items-center gap-2 text-sm">
                  <input
                    type="radio"
                    name="grid-status"
                    checked={state.status === s}
                    onChange={() => setState({ ...state, status: s })}
                    data-testid={`grid-status-${s}`}
                  />
                  {t(`Grid, filter, reverse-flow value, ${s === "value" ? "has a value" : "no value"}`)}
                </label>
              ))}
            </div>
          </Popover>
        )}
      {has("Grid, clear all") && isFiltered(state) && (
        <button
          type="button"
          className="min-h-11 px-2 text-sm font-medium underline-offset-2 hover:underline"
          onClick={() => setState({ ...state, areas: [], municipalities: [], status: null, text: "", inView: false })}
          data-testid="grid-clear-all"
        >
          {t("Grid, clear all")}
        </button>
      )}
    </div>
  );
}

/** The desktop grid: a real table, drawing only the rows in view (a fixed row height and the scroll offset), so all of them are reachable and the page stays light. */
export function Table({
  rows,
  total,
  lang,
  t,
  has,
  areaName,
  sortState,
  sortBy,
  orderServed,
  open,
  ticked,
  setTicked,
  showOnMap,
  active,
  sides,
}: {
  rows: Row[];
  sides: Sides;
  total: number;
  lang: Lang;
  t: T;
  has: (k: string) => boolean;
  areaName: (a: string) => string;
  sortState: (c: SortColumn) => "ascending" | "descending" | "none";
  sortBy: (c: SortColumn) => void;
  orderServed: boolean;
  open: (key: string) => void;
  ticked: ReadonlySet<string>;
  setTicked: (s: ReadonlySet<string>) => void;
  showOnMap: (keys: string[]) => void;
  active: string | null;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [top, setTop] = useState(0);
  const [height, setHeight] = useState(600);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const read = () => setHeight(el.clientHeight || 600);
    read();
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const { first, last } = windowRange(top, height, ROW_H, total, OVERSCAN);
  const sortable = (c: SortColumn, label: string) => (
    <th scope="col" className="px-3 py-2 font-medium" aria-sort={sortState(c)}>
      <button
        type="button"
        className="min-h-11 text-left font-medium"
        onClick={() => sortBy(c)}
        data-testid={`grid-sort-${c}`}
      >
        {label}
        {sortState(c) === "ascending" ? " ▲" : sortState(c) === "descending" ? " ▼" : ""}
      </button>
    </th>
  );
  // The two headroom columns: a value or the hatched no-value state, and a sort control (spec-station-grid.md rule 5).
  const headroomHead = (c: SortColumn, label: string) => (
    <th scope="col" className="px-3 py-2 font-medium" aria-sort={orderServed ? sortState(c) : undefined}>
      {orderServed ? (
        <button
          type="button"
          className="min-h-11 text-left font-medium"
          onClick={() => sortBy(c)}
          data-testid={`grid-sort-${c}`}
        >
          {label}
          {sortState(c) === "ascending" ? " ▲" : sortState(c) === "descending" ? " ▼" : ""}
        </button>
      ) : (
        label
      )}
    </th>
  );
  return (
    <div
      ref={box}
      className="min-h-0 flex-1 overflow-auto rounded-card border border-line"
      onScroll={(e) => setTop(e.currentTarget.scrollTop)}
      tabIndex={-1}
      data-drawer-return=""
      data-testid="grid-scroll"
    >
      <table
        className="w-full min-w-[56rem] border-collapse text-left text-sm"
        aria-rowcount={total + 1}
        data-testid="grid-table"
      >
        <thead className="sticky top-0 z-10 bg-surface text-xs text-mute">
          <tr>
            {has("Grid, select all") && (
              <th scope="col" className="w-10 px-3 py-2">
                <input
                  type="checkbox"
                  className="h-5 w-5 accent-accent"
                  aria-label={t("Grid, select all")}
                  checked={rows.length > 0 && rows.every((r) => ticked.has(r.unit.key))}
                  onChange={(e) => setTicked(e.target.checked ? new Set(rows.map((r) => r.unit.key)) : new Set())}
                  data-testid="grid-select-all"
                />
              </th>
            )}
            {sortable("station", t("Grid, column, station"))}
            {sortable("area", t("Grid, column, area"))}
            {sortable("municipality", t("Grid, column, municipality"))}
            <th scope="col" className="px-3 py-2 font-medium" aria-sort={sortState("capacity")}>
              <button
                type="button"
                className="min-h-11 text-left font-medium"
                onClick={() => sortBy("capacity")}
                data-testid="grid-sort-capacity"
              >
                {t("Grid, column, operating capacity")}
                {sortState("capacity") === "ascending" ? " ▲" : sortState("capacity") === "descending" ? " ▼" : ""}
              </button>
            </th>
            {headroomHead("load", t("Grid, column, headroom, demand side"))}
            {headroomHead("generation", t("Grid, column, headroom, generation side"))}
            {has("Grid, column, caveat") && (
              <th scope="col" className="px-3 py-2 font-medium">
                {t("Grid, column, caveat")}
              </th>
            )}
            {has("Grid, show on map") && (
              <th scope="col" className="px-3 py-2 font-medium">
                <span className="sr-only">{t("Grid, show on map")}</span>
              </th>
            )}
          </tr>
        </thead>
        <tbody>
          {first > 0 && (
            <tr aria-hidden="true">
              <td colSpan={9} style={{ height: first * ROW_H }} />
            </tr>
          )}
          {rows.slice(first, last).map((r, i) => (
            <tr
              key={r.unit.key}
              // Rows alternate `surface` and `surface-2` (by the row's place in the list, so the stripe does not move as the window scrolls) with a hairline; hover is an ink overlay at 6% and nothing
              // else; the open row has the 2 px accent bar on its left edge and an accent tint at 12%, which a stripe never has (the bar and the hue).
              className={cn(
                "cursor-pointer border-t border-line hover:bg-ink/[0.06]",
                (first + i) % 2 === 0 ? "bg-surface" : "bg-surface-2",
                active === r.unit.key && "!bg-accent/[0.12] shadow-[inset_2px_0_0_hsl(var(--accent))]",
              )}
              style={{ height: ROW_H }}
              aria-rowindex={first + i + 2}
              onClick={() => open(r.unit.key)}
              data-testid={`grid-row-${r.unit.key}`}
            >
              {has("Grid, select all") && (
                <td className="px-3" onClick={(e) => e.stopPropagation()}>
                  <input
                    type="checkbox"
                    className="h-5 w-5 accent-accent"
                    aria-label={has("Grid, select row") ? t("Grid, select row", { station: r.unit.name }) : r.unit.name}
                    checked={ticked.has(r.unit.key)}
                    onChange={(e) => {
                      const n = new Set(ticked);
                      if (e.target.checked) n.add(r.unit.key);
                      else n.delete(r.unit.key);
                      setTicked(n);
                    }}
                    data-testid={`grid-tick-${r.unit.key}`}
                  />
                </td>
              )}
              <td className="px-3">
                <button
                  type="button"
                  className="block text-left font-medium"
                  onClick={(e) => {
                    e.stopPropagation();
                    open(r.unit.key);
                  }}
                >
                  <PlaceName text={r.unit.name} />
                </button>
                <span className="block text-[11px] text-mute">{r.unit.key}</span>
              </td>
              <td className="px-3">{areaName(r.unit.area)}</td>
              <td className="px-3">{r.unit.municipality ? <PlaceName text={r.unit.municipality} /> : ""}</td>
              <td className="px-3 tabular-nums">
                {r.unit.operatingCapacityMw !== null ? nf(r.unit.operatingCapacityMw, lang, 1, true) : ""}
              </td>
              <td className="px-3 tabular-nums">
                <Value v={r.load} lang={lang} t={t} side={sides.load} />
              </td>
              <td className="px-3 tabular-nums">
                <Value v={r.generation} lang={lang} t={t} side={sides.generation} />
              </td>
              {has("Grid, column, caveat") && (
                <td className="px-3 text-xs text-mute">{has("Card, screening") ? t("Card, screening") : ""}</td>
              )}
              {has("Grid, show on map") && (
                <td className="px-3">
                  <button
                    type="button"
                    className="min-h-11 whitespace-nowrap text-xs font-medium underline-offset-2 hover:underline"
                    onClick={(e) => {
                      e.stopPropagation();
                      showOnMap([r.unit.key]);
                    }}
                    data-testid={`grid-map-${r.unit.key}`}
                  >
                    {t("Grid, show on map")}
                  </button>
                </td>
              )}
            </tr>
          ))}
          {last < total && (
            <tr aria-hidden="true">
              <td colSpan={9} style={{ height: (total - last) * ROW_H }} />
            </tr>
          )}
        </tbody>
      </table>
    </div>
  );
}

function Value({ v, lang, t, side }: { v: number | undefined; lang: Lang; t: T; side: QueryState }) {
  if (side === "pending") return <CellLoading />;
  if (side === "error") return null;
  if (v !== undefined) return <>{nf(v, lang, 1, true)}</>;
  return (
    <span
      className="inline-block rounded px-1.5 text-xs text-mute"
      style={{ backgroundImage: "repeating-linear-gradient(45deg, hsl(var(--line)) 0 2px, transparent 2px 6px)" }}
      data-testid="grid-no-value"
    >
      {t("Legend, no value")}
    </span>
  );
}

/** The phone's list: one card per row, windowed by its fixed slot height so the whole register scrolls and only the cards in view are drawn. */
function CardList({
  rows,
  sides,
  lang,
  t,
  has,
  areaName,
  open,
  ticked,
  setTicked,
  showOnMap,
}: {
  rows: Row[];
  sides: Sides;
  lang: Lang;
  t: T;
  has: (k: string) => boolean;
  areaName: (a: string) => string;
  open: (key: string) => void;
  ticked: ReadonlySet<string>;
  setTicked: (s: ReadonlySet<string>) => void;
  showOnMap: (keys: string[]) => void;
}) {
  const box = useRef<HTMLDivElement>(null);
  const [top, setTop] = useState(0);
  const [height, setHeight] = useState(600);
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const read = () => setHeight(el.clientHeight || 600);
    read();
    const ro = new ResizeObserver(read);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const total = rows.length;
  const { first, last } = windowRange(top, height, CARD_H, total, OVERSCAN);
  return (
    <div
      ref={box}
      className="min-h-0 flex-1 overflow-auto md:hidden"
      onScroll={(e) => setTop(e.currentTarget.scrollTop)}
      tabIndex={-1}
      data-drawer-return=""
      data-testid="grid-cards-scroll"
    >
      <ul data-testid="grid-cards" aria-rowcount={total}>
        {first > 0 && <li aria-hidden="true" style={{ height: first * CARD_H }} />}
        {rows.slice(first, last).map((r, i) => (
          <li key={r.unit.key} className="relative" style={{ height: CARD_H }} aria-rowindex={first + i + 1}>
            {has("Grid, select all") && (
              <input
                type="checkbox"
                className="absolute right-2 top-2 h-6 w-6 accent-accent"
                aria-label={has("Grid, select row") ? t("Grid, select row", { station: r.unit.name }) : r.unit.name}
                checked={ticked.has(r.unit.key)}
                onChange={(e) => {
                  const n = new Set(ticked);
                  if (e.target.checked) n.add(r.unit.key);
                  else n.delete(r.unit.key);
                  setTicked(n);
                }}
                data-testid={`grid-tick-card-${r.unit.key}`}
              />
            )}
            <button
              type="button"
              className="block w-full overflow-hidden rounded-card border border-line p-3 text-left text-sm"
              style={{ height: CARD_BODY }}
              onClick={() => open(r.unit.key)}
              data-testid={`grid-card-${r.unit.key}`}
            >
              <PlaceName className="block truncate pr-8 font-semibold" text={r.unit.name} />
              <span className="block truncate text-xs text-mute">
                {areaName(r.unit.area)}
                {r.unit.municipality && (
                  <>
                    {" · "}
                    <PlaceName text={r.unit.municipality} />
                  </>
                )}
              </span>
              <span className="mt-1 block truncate text-xs">
                {has("Grid, column, operating capacity") && r.unit.operatingCapacityMw !== null && (
                  <>
                    {t("Grid, column, operating capacity")}: {nf(r.unit.operatingCapacityMw, lang, 1, true)}
                  </>
                )}
              </span>
              <span className="block truncate text-xs">
                {has("Grid, column, headroom, demand side") && (
                  <>
                    {t("Grid, column, headroom, demand side")}: {valueText(r.load, lang, t, sides.load)}
                  </>
                )}
              </span>
              <span className="block truncate text-xs">
                {has("Grid, column, headroom, generation side") && (
                  <>
                    {t("Grid, column, headroom, generation side")}: {valueText(r.generation, lang, t, sides.generation)}
                  </>
                )}
              </span>
              {has("Card, screening") && (
                <span className="mt-1 block truncate text-xs text-mute" data-testid="grid-card-screening">
                  {t("Card, screening")}
                </span>
              )}
            </button>
            {has("Grid, show on map") && (
              <button
                type="button"
                className="absolute inset-x-0 flex min-h-11 items-center px-3 text-xs font-medium underline-offset-2 hover:underline"
                style={{ top: CARD_BODY }}
                onClick={() => showOnMap([r.unit.key])}
                data-testid={`grid-map-card-${r.unit.key}`}
              >
                {t("Grid, show on map")}
              </button>
            )}
          </li>
        ))}
        {last < total && <li aria-hidden="true" style={{ height: (total - last) * CARD_H }} />}
      </ul>
    </div>
  );
}
