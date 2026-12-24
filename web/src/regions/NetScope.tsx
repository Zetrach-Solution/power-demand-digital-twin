import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router-dom";
import { useAggregate, useAreaFrame, useBundle, useYear } from "@/data/hooks";
import type { Lang, Variable } from "@/data/types";
import { langFromSearch } from "@/i18n";
import { Skeleton } from "@/components/Skeleton";
import { queryState, type QueryState } from "@/lib/queryState";
import { cn } from "@/lib/utils";
import { registerCount } from "@/lib/registerCount";
import { nf } from "@/lib/time";
import { useTimeLabel } from "@/lib/useTimeLabel";
import { layerOf } from "@/shell/layerOf";
import { useGrid } from "@/state/store";
import { InfoPopover } from "@/shell/InfoPopover";
import { useHeadroomCell } from "@/regions/headroom/useHeadroomCell";

/** The rows the KPI strip needs; without them the strip is closed. */
const ROWS = [
  ["Scope bar, cell, net flow", "workbench"],
  ["Scope bar, cell, PV", "workbench"],
  ["Scope bar, cell, total demand", "workbench"],
  ["Scope bar, unit, MW", "workbench"],
  ["KPI strip, hint", "workbench"],
  ["KPI strip, no selection", "workbench"],
  ["KPI strip, not counted", "workbench"],
  ["KPI strip, not counted, about", "workbench"],
  ["Top bar, path, root", "workbench"],
] as const;

const CELLS = [
  { id: "net", key: "Scope bar, cell, net flow", to: "/map?layer=net&series=net" },
  { id: "pv", key: "Scope bar, cell, PV", to: "/map?layer=pv&series=pv" },
  { id: "demand", key: "Scope bar, cell, total demand", to: "/map?layer=demand&series=demand" },
] as const;

export function useNetScopeBar(): boolean {
  const { i18n } = useTranslation();
  return ROWS.every(([k, ns]) => i18n.exists(k, { ns }));
}

/**
 * The scope bar's figures and the inspector's key figures are one set (docs/design/spec-inspector-structure.md): the served hourly sums at the cursor hour, one station's own series
 * at station scope, the scope's name and the headroom cell. The counts and the share below zero are the area frame's.
 */
export function useScopeFigures() {
  const { t, i18n } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  const { cursor, areas, focus } = useGrid();
  const time = useTimeLabel();
  const bundle = useBundle().data;
  const scope = useMemo(() => ({ areas }), [areas]);
  const agg = {
    net: useAggregate(scope, "net").data,
    pv: useAggregate(scope, "pv").data,
    demand: useAggregate(scope, "demand").data,
  };
  const headroom = useHeadroomCell();
  const frame = useAreaFrame(cursor, "net").data;
  const yearQuery = useYear(focus);
  const year = yearQuery.data;
  const unit = focus ? bundle?.units.find((u) => u.key === focus) : undefined;

  const inScope = (a: string) => areas.length === 0 || areas.includes(a);
  const rows = frame?.areas.filter((r) => inScope(r.area)) ?? [];
  const m = rows.reduce((s, r) => s + r.stations, 0);
  const below = rows.reduce((s, r) => s + (r.shareBelowZero ?? 0) * r.stations, 0);
  const share = m > 0 ? Math.round((below / m) * 1000) / 10 : null;
  const names = areas.map((a) => bundle?.areaNames[a]?.[lang] ?? a);
  const scopeName =
    names.length === 0
      ? t("Top bar, path, root")
      : new Intl.ListFormat(lang, { style: "long", type: "conjunction" }).format(names);

  // The register's count for the scope: the served units of the chosen areas, counted here (the ten areas sum to the published headline; see the build test).
  const registered = bundle ? registerCount(bundle.units, areas) : 0;
  const stationScope = Boolean(focus && unit);
  // A station's year still loading or failed to load is never drawn as "no value"; above station scope there is no year to wait for.
  const yearState: QueryState = stationScope ? queryState(yearQuery) : "none";
  const value = (v: Variable) => {
    const arr = stationScope ? (year ? (v === "demand" ? year.gross : year[v]) : undefined) : agg[v];
    if (!arr) return undefined;
    const x = arr[cursor];
    return x === undefined || !Number.isFinite(x) ? undefined : x;
  };
  // GW at Japan and area scope, MW below it (a station).
  const figure = (x: number | undefined) => {
    if (x === undefined) return { n: "—", u: "" };
    return stationScope
      ? { n: nf(x, lang, 1), u: t("Scope bar, unit, MW") }
      : { n: nf(x / 1000, lang, 1), u: t("Scope bar, unit, GW") };
  };
  return { unit, stationScope, yearState, scopeName, m, registered, share, frame, headroom, time, value, figure };
}

/**
 * The KPI strip (docs/design/spec-one-fact-one-place.md, section 3): Net flow, PV and Total demand as three cells that are also the layer switch. With nothing selected every value is "—" and one
 * short hint says why; with a station selected the cells show that station's values at the time bar's hour, in MW. A station that is not counted shows its values, and beside them the mark and
 * its reason. The strip names no scope, no count and no hour, and it draws no national or area sum. `compact` is the phone's KPI row: the same three cells in equal width.
 */
export function NetScope({ compact = false }: { compact?: boolean }) {
  const { t, i18n } = useTranslation("workbench");
  const { t: tg } = useTranslation("grid-web");
  const { search } = useLocation();
  const { series } = useGrid();
  const layer = layerOf(new URLSearchParams(search), series);
  const { unit, stationScope, yearState, value, figure } = useScopeFigures();
  const pending = yearState === "pending";
  const flagged = unit && !unit.rankingEligible ? unit : undefined;
  const reason =
    flagged?.flagReason && i18n.exists(`notCounted.${flagged.flagReason}`, { ns: "grid-web" })
      ? tg(`notCounted.${flagged.flagReason}`)
      : tg("Card, not counted");
  const lead = (to: string) => {
    const [path, q = ""] = to.split("?");
    const p = new URLSearchParams(q);
    p.set("lang", langFromSearch(search));
    return { pathname: path, search: p.toString() };
  };
  const shown = (id: (typeof CELLS)[number]["id"]) => (stationScope ? figure(value(id)) : { n: "—", u: "" });
  // The hint slot: with nothing selected the hint; with a station whose year failed to load, that failure as an alert, which wraps and is never cut.
  const hint =
    (!stationScope && <span data-testid="strip-hint">{t("KPI strip, hint")}</span>) ||
    (yearState === "error" && (
      <span role="alert" className="text-ink" data-testid="strip-could-not-load">
        {t("Panel, details could not load", { ns: "shell" })}
      </span>
    ));
  const notCounted = flagged && (
    <span className="flex min-w-0 items-center gap-1 px-2 text-xs" data-testid="strip-not-counted">
      <span className="shrink-0 rounded-ctl border border-line px-1.5 py-0.5 font-medium">
        {t("KPI strip, not counted")}
      </span>
      <span className="hidden min-w-0 truncate text-mute min-[1280px]:inline" data-testid="strip-not-counted-reason">
        {reason}
      </span>
      <InfoPopover name={t("KPI strip, not counted, about")} side="bottom" testId="strip-not-counted-info">
        <p>{reason}</p>
      </InfoPopover>
    </span>
  );
  const cell = (c: (typeof CELLS)[number]) => {
    const f = shown(c.id);
    return (
      <Link
        key={c.id}
        to={lead(c.to)}
        aria-current={layer === c.id ? "true" : undefined}
        className={cn(
          compact
            ? "flex min-h-11 min-w-0 flex-col justify-center border-b-2 px-2 leading-tight"
            : "flex min-h-11 min-w-0 cursor-pointer flex-col desk:min-h-10 justify-center border-b-2 px-3 leading-tight hover:bg-ink/[0.06] focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent",
          layer === c.id ? "border-accent" : "border-transparent",
        )}
        data-testid={`scope-cell-${c.id}`}
      >
        <span className={compact ? "line-clamp-2 text-[11px] leading-[1.15] text-mute" : "text-[11px] text-mute"}>
          {t(c.key)}
        </span>
        <span className="tabular-nums" data-testid={`scope-figure-${c.id}`}>
          {pending ? (
            // A first load shows the figure's shape (components/Skeleton.tsx), never "—"; the strip says it is busy.
            <span className="block" data-testid="scope-figure-loading">
              <Skeleton className={compact ? "h-4 w-12" : "h-[17px] w-14"} />
            </span>
          ) : (
            <>
              <span className={cn("font-mono font-medium leading-none", compact ? "text-base" : "text-[17px]")}>
                {f.n}
              </span>
              {f.u && <span className="ml-1 text-[11px] text-mute">{f.u}</span>}
            </>
          )}
        </span>
      </Link>
    );
  };
  if (compact)
    return (
      <div
        className="border-b border-line"
        data-testid="scope-bar"
        data-compact="true"
        aria-busy={pending || undefined}
        aria-label={stationScope ? undefined : t("KPI strip, no selection")}
      >
        <div className="grid grid-cols-3">{CELLS.map(cell)}</div>
        {(hint || notCounted) && <div className="px-3 pb-1.5 pt-0.5 text-[11px] text-mute">{hint || notCounted}</div>}
      </div>
    );
  return (
    <div
      className="flex min-w-0 flex-1 items-center gap-x-1 px-2"
      data-testid="scope-bar"
      role="group"
      aria-busy={pending || undefined}
      aria-label={stationScope ? undefined : t("KPI strip, no selection")}
    >
      {CELLS.map(cell)}
      <div className="ml-2 min-w-0 text-xs text-mute">{hint || notCounted}</div>
    </div>
  );
}
