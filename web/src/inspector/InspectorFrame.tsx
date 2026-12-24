import { useEffect, useRef, useSyncExternalStore, type KeyboardEvent, type ReactNode } from "react";
import { X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { PlaceName } from "@/components/PlaceName";
import { StationSwatch } from "@/components/TimeDockChart";
import { KeyCapLine, SelectionSkeleton } from "@/inspector/SelectionSkeleton";
import { HeadroomDisplayRegion } from "@/regions/headroom/HeadroomDisplay";
import { useScopeFigures } from "@/regions/NetScope";
import { useBundle, useOutline } from "@/data/hooks";
import type { Lang } from "@/data/types";
import { useBand } from "@/shell/band";
import { nextTab } from "@/lib/tabKeys";
import { cn } from "@/lib/utils";
import { INSPECTOR_TABS, NO_ORGANISATION_TABS, useGrid, type InspectorTab } from "@/state/store";
import { getSignedIn, subscribeSignedIn } from "@/auth/session";
import { WhatIfTab } from "@/regions/whatif/WhatIfTab";

const NAME_ID = "inspector-name";

/**
 * Moves the focus to the inspector's station name once React has drawn the new station (WCAG 2.2 SC 2.4.3). For a pick from one of the inspector's own lists, whose button leaves
 * the page in the same render; never for a pick on the map, whose keys keep the focus there. A phone's sheet at its peek is closed, so the focus is not moved into it.
 */
export function focusInspectorName() {
  requestAnimationFrame(() => {
    const name = document.getElementById(NAME_ID);
    if (!name || name.closest('[data-snap="peek"]')) return;
    name.focus();
  });
}

/**
 * The inspector's one frame at every scope (docs/design/spec-inspector-structure.md): a fixed header (the scope type and its parent, the name, one close button) and under it the body.
 * - On the net-flow page the body holds the selection only (#349, slice 3; the Designer's proposal, section 3): one skeleton in every state and no tab row (`SelectionSkeleton`). The map's
 *   own tools are under Display in the map toolbar, and each view's method is behind its info button.
 * - On the headroom page the body is a row of line tabs (Headroom, Data and Method) and the tab body, the only part that scrolls; its function controls are a block at the head of the Data tab.
 */
export function InspectorFrame({
  controls,
  layer,
  onClose,
}: {
  /** The headroom page's function region (the area filter, the side and the export): the Data tab's first block. The net-flow page has none: its tools are in the map toolbar. */
  controls?: ReactNode;
  layer: "net" | "headroom";
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  const bundle = useBundle().data;
  const { focus, place, areas } = useGrid();
  const { unit, scopeName } = useScopeFigures();

  const areaOf = (key: string) => {
    const u = bundle?.units.find((x) => x.key === key);
    return u ? (bundle?.areaNames[u.area]?.[lang] ?? u.area) : "";
  };
  const scopeType = unit ? "substation" : place ? "municipality" : areas.length > 0 ? "utility area" : "Japan";
  const labelKey = `Inspector, label, ${scopeType}`;
  const label = i18n.exists(labelKey, { ns: "workbench" })
    ? t(labelKey, { municipality: unit?.municipality ?? "", area: place ? areaOf(place.keys[0] ?? "") : "" })
    : "";
  const name = unit ? unit.name : place ? place.name : scopeName;
  const closable = focus !== null || place !== null;

  return (
    <div
      className="flex min-h-0 flex-col max-sm:block sm:h-full sm:max-desk:overflow-y-auto"
      data-testid="inspector-frame"
      data-scope={scopeType}
    >
      <header className="shrink-0 border-b border-line px-3 py-2" data-testid="inspector-header" data-peek-end="">
        <div className="flex items-start justify-between gap-2">
          <div className="min-w-0">
            {label && (
              <p className="truncate text-[11.5px] leading-4 text-mute" data-testid="inspector-label">
                {label}
              </p>
            )}
            {/* The name is what tells a member they have the right station: a long one wraps, never cut by an ellipsis. */}
            <h2
              id={NAME_ID}
              tabIndex={-1}
              className="break-words text-lg font-semibold leading-[22px] focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
              data-testid="inspector-name"
            >
              {unit || place ? <PlaceName text={name} /> : name}
            </h2>
          </div>
          {closable && (
            <button
              type="button"
              className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-ctl text-mute hover:bg-ink/[0.06] hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent max-desk:h-11 max-desk:w-11"
              aria-label={t("Inspector, close")}
              onClick={onClose}
              data-testid="inspector-close"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          )}
        </div>
      </header>
      {layer === "net" ? <SelectionSkeleton /> : <HeadroomTabs controls={controls} />}
    </div>
  );
}

/** The headroom page's tab row and tab body (docs/design/spec-one-fact-one-place.md, section 4). */
function HeadroomTabs({ controls }: { controls: ReactNode }) {
  const { t, i18n } = useTranslation("workbench");
  const { t: tc } = useTranslation("workbench-controls");
  const phone = useBand() === "phone";
  const bundle = useBundle().data;
  const { focus, stations, tab: chosen, setTab, select, setFocus } = useGrid();
  // What-if is drawn only for an account whose token names one organisation; an address naming it for any other opens on Headroom.
  const organisation = useSyncExternalStore(subscribeSignedIn, getSignedIn)?.organisation;
  const tabs = organisation ? INSPECTOR_TABS : NO_ORGANISATION_TABS;
  const tab = tabs.includes(chosen) ? chosen : "headroom";
  const outline = useOutline(focus);

  // The headroom page opens on the Headroom tab unless the address names a tab (the store outlives the page, so a tab chosen on an earlier visit is not kept).
  const opened = useRef(false);
  useEffect(() => {
    if (opened.current) return;
    opened.current = true;
    if (!new URLSearchParams(window.location.search).has("tab")) setTab("headroom");
  }, [setTab]);

  // A long label never hides a tab: the active one is brought into view in the strip.
  useEffect(() => {
    // Only the strip itself scrolls (never the sheet or the drawer around it).
    const el = document.getElementById(`inspector-tab-${tab}`);
    const strip = el?.parentElement;
    if (el && strip) strip.scrollLeft = Math.max(0, el.offsetLeft - (strip.clientWidth - el.offsetWidth) / 2);
  }, [tab]);

  // Why a station is not counted is the KPI strip's, beside its values; the inspector does not repeat it.
  const hasNotes =
    stations.length >= 2 || (stations.length === 1 && !phone) || outline === "point" || outline === "none";

  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const next = nextTab(e.key, tabs.indexOf(tab), tabs.length);
    if (next === null) return;
    e.preventDefault();
    setTab(tabs[next]!);
    document.getElementById(`inspector-tab-${tabs[next]}`)?.focus();
  };

  return (
    <>
      <div
        role="tablist"
        className="flex h-9 shrink-0 gap-4 overflow-x-auto border-b border-line px-3 max-desk:h-11"
        onKeyDown={onKey}
        data-testid="inspector-tabs"
      >
        {tabs.map((id) => (
          <button
            key={id}
            id={`inspector-tab-${id}`}
            role="tab"
            type="button"
            aria-selected={tab === id}
            aria-controls="inspector-panel"
            tabIndex={tab === id ? 0 : -1}
            className={cn(
              "shrink-0 whitespace-nowrap border-b-2 text-sm max-desk:min-h-11 max-desk:min-w-11 max-desk:px-1 focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent",
              tab === id ? "border-accent text-ink" : "border-transparent text-mute hover:text-ink",
            )}
            onClick={() => setTab(id)}
            data-testid={`inspector-tab-${id}`}
          >
            {t(`Inspector, tab, ${id}`)}
          </button>
        ))}
      </div>
      <div
        id="inspector-panel"
        role="tabpanel"
        aria-labelledby={`inspector-tab-${tab}`}
        className="min-h-0 flex-1 desk:overflow-auto sm:max-desk:shrink-0"
        data-testid="inspector-body"
        data-tab={tab}
      >
        {/* What qualifies the scope (the compared stations, the outline notes, why a station is not counted) is the first row of the body, so the header is the same two lines at every scope. */}
        {hasNotes && (
          <div className="shrink-0 border-b border-line px-3 py-2" data-testid="scope-notes">
            {stations.length >= 2 && (
              <ul className="mt-1 flex flex-wrap gap-1" data-testid="compared">
                {stations.map((k, place) => {
                  const u = bundle?.units.find((x) => x.key === k);
                  return (
                    <li key={k} className="flex items-center rounded-ctl border border-line">
                      <button
                        className={cn(
                          "inline-flex min-h-7 items-center gap-1.5 px-2 text-xs",
                          k === focus && "font-semibold",
                        )}
                        aria-pressed={k === focus}
                        onClick={() => setFocus(k)}
                        data-testid="station-name"
                      >
                        {/* The station's colour: its ring on the map. */}
                        <StationSwatch place={place} />
                        <PlaceName text={u?.name ?? k} />
                      </button>
                      <button
                        className="inline-flex h-7 w-7 items-center justify-center text-mute hover:text-ink"
                        aria-label={`${tc("Compare, remove")}: ${u?.name ?? k}`}
                        onClick={() => select(k, true)}
                        data-testid="station-remove"
                      >
                        <X className="h-3.5 w-3.5" aria-hidden="true" />
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
            {stations.length === 1 && !phone && (
              <KeyCapLine row="Inspector, empty, shift-click" testId="compare-hint" className="mt-0.5" />
            )}
            {outline === "point" && i18n.exists("Station, no service area", { ns: "workbench-controls" }) && (
              <p className="mt-0.5 text-xs" data-testid="no-outline">
                {tc("Station, no service area")}
              </p>
            )}
            {outline === "none" && (
              <p className="mt-0.5 text-xs" data-testid="not-drawn">
                {tc("Station, not drawn")}
              </p>
            )}
          </div>
        )}
        <TabBody tab={tab} controls={controls} />
      </div>
    </>
  );
}

function TabBody({ tab, controls }: { tab: InspectorTab; controls: ReactNode }) {
  const { t, i18n } = useTranslation("workbench");
  if (tab === "headroom") return <HeadroomDisplayRegion />;
  if (tab === "data") return <>{controls}</>;
  if (tab === "whatif") return <WhatIfTab />;
  return (
    <p className="p-3 text-sm text-mute" data-testid="inspector-empty">
      {i18n.exists("Inspector, tab, empty", { ns: "workbench" }) ? t("Inspector, tab, empty") : ""}
    </p>
  );
}
