import { useMemo, type ReactNode } from "react";
import { MousePointerClick, Plus, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { AreaShares } from "@/components/AreaShares";
import { PlaceName } from "@/components/PlaceName";
import { StationSwatch, useSelectedYears } from "@/components/TimeDockChart";
import { useBundle, useOutline } from "@/data/hooks";
import type { Lang, Unit } from "@/data/types";
import { focusInspectorName } from "@/inspector/InspectorFrame";
import { lowestFinite } from "@/lib/lowest";
import { basisChip, sameMunicipality } from "@/lib/nearby";
import { hourParts, nf } from "@/lib/time";
import { MW } from "@/lib/units";
import { cn } from "@/lib/utils";
import { DisplayRegion } from "@/regions/DisplayRegion";
import { useScopeFigures } from "@/regions/NetScope";
import { useDerivedViewsHere, useDockChartHere } from "@/regions/TimeRegion";
import { useBand } from "@/shell/band";
import { InfoPopover } from "@/shell/InfoPopover";
import { useGrid } from "@/state/store";

const SECTION = "border-b border-line px-3 py-2 empty:hidden";
const HEADING = "mb-1 text-[11.5px] font-medium leading-4 text-mute";
/** A value the panel does not have yet, or that the substation does not have: a dash, never zero. */
const DASH = "—";

/**
 * The net-flow page's details panel, which holds the selection only (#349, slice 3; the Designer's proposal of 2026-11-24, section 3). One skeleton in every state, its sections always in the
 * same order: the selected substations, their properties (one table, a column per substation), the series where the time dock has no room for them, and the context (the scope's share bars
 * while nothing is selected; the other substations of the municipality once one is). Before the first selection the sections say what to do and show the properties' labels with dashes,
 * so the first click fills the frame and does not change it. There are no tabs: the map's own tools are under Display in the map toolbar, and each view's method is behind its info button.
 */
export function SelectionSkeleton() {
  // The series stand in the time dock under the map where it has room; below 1100 px or in a short window, the dock's chart and its derived views stand here instead (each drawn once).
  const chartInDock = useDockChartHere();
  const viewsInDock = useDerivedViewsHere();
  const dockHasAll = chartInDock && viewsInDock;
  return (
    <div
      className="min-h-0 flex-1 desk:overflow-auto sm:max-desk:shrink-0"
      data-testid="inspector-body"
      data-skeleton="selection"
    >
      <SelectionSection />
      <PropertiesSection />
      {/* An empty section is hidden; its place in the order stays. */}
      <section id="inspector-series" className="empty:hidden" data-section="series" data-testid="inspector-series">
        {!dockHasAll && <DisplayRegion />}
      </section>
      <ContextSection />
    </div>
  );
}

/** A row with a key in it, the key drawn as a key cap: the word before " + " (Shift + click) or a "/" standing alone between spaces (the search). Other text is left as it is. */
function withKeyCap(text: string): ReactNode {
  const cap = (key: string) => (
    <kbd className="rounded-[3px] border border-line bg-surface-2 px-1 font-sans text-[11px] text-ink">{key}</kbd>
  );
  const plus = text.indexOf(" + ");
  if (plus > 0)
    return (
      <>
        {cap(text.slice(0, plus))}
        {text.slice(plus)}
      </>
    );
  const slash = text.indexOf(" / ");
  if (slash >= 0)
    return (
      <>
        {text.slice(0, slash + 1)}
        {cap("/")}
        {text.slice(slash + 2)}
      </>
    );
  return text;
}

/** One served row of workbench-controls with its key drawn as a key cap; nothing where the row is not served. */
export function KeyCapLine({ row, testId, className }: { row: string; testId: string; className?: string }) {
  const { t, i18n } = useTranslation("workbench-controls");
  if (!i18n.exists(row, { ns: "workbench-controls" })) return null;
  return (
    <p className={cn("text-xs text-mute", className)} data-testid={testId}>
      {withKeyCap(t(row))}
    </p>
  );
}

/**
 * The selected substations: each with its colour (its ring on the map and its lines in the time dock), a button that highlights it and one that removes it, in the order they were added. Under
 * them, how to add another, and what the map does not draw of the highlighted one. Before the first selection the section says what to click (the Designer's mock 1): a click, Shift + click and
 * the "/" search. A phone has neither key, so it gives the first line only.
 */
function SelectionSection() {
  const { t, i18n } = useTranslation("workbench-controls");
  const { t: tw } = useTranslation("workbench");
  const phone = useBand() === "phone";
  const units = useBundle().data?.units;
  const { stations, focus, select, setFocus } = useGrid();
  const outline = useOutline(focus);
  const focused = focus ? units?.find((u) => u.key === focus) : undefined;
  return (
    <section id="inspector-selection" className={SECTION} data-section="selection" data-testid="inspector-selection">
      {i18n.exists("Selection, heading", { ns: "workbench-controls" }) && (
        <h3 className={HEADING}>{t("Selection, heading")}</h3>
      )}
      {stations.length === 0 ? (
        <EmptyPrompt />
      ) : (
        <>
          <ul className="flex flex-col" data-testid="compared">
            {stations.map((k, place) => {
              const name = units?.find((u) => u.key === k)?.name ?? k;
              const lit = k === focus;
              return (
                <li
                  key={k}
                  className={cn("flex items-start rounded-ctl", lit && "bg-ink/[0.06]")}
                  data-testid="selected-row"
                  data-key={k}
                >
                  <button
                    type="button"
                    className="flex min-h-8 min-w-0 flex-1 items-start gap-2 px-2 py-1.5 text-left text-sm focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent max-desk:min-h-11 max-desk:py-3"
                    aria-pressed={lit}
                    onClick={() => setFocus(k)}
                    data-testid="station-name"
                  >
                    <span className="flex h-5 shrink-0 items-center" aria-hidden="true">
                      <StationSwatch place={place} />
                    </span>
                    <PlaceName
                      className={cn("min-w-0 break-words whitespace-normal", lit && "font-semibold")}
                      text={name}
                    />
                  </button>
                  <button
                    type="button"
                    className="inline-flex h-8 w-8 shrink-0 items-center justify-center rounded-ctl text-mute hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent max-desk:h-11 max-desk:w-11"
                    aria-label={`${t("Compare, remove")}: ${name}`}
                    onClick={() => select(k, true)}
                    data-testid="station-remove"
                  >
                    <X className="h-3.5 w-3.5" aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
          {!phone && <KeyCapLine row="Inspector, empty, shift-click" testId="compare-hint" className="mt-1 px-2" />}
          {outline === "point" && i18n.exists("Station, no service area", { ns: "workbench-controls" }) && (
            <p className="mt-1 px-2 text-xs" data-testid="no-outline">
              {t("Station, no service area")}
            </p>
          )}
          {outline === "none" && (
            <p className="mt-1 px-2 text-xs" data-testid="not-drawn">
              {t("Station, not drawn")}
            </p>
          )}
          {focused && !focused.hasSeries && i18n.exists("Scope bar, station, no series", { ns: "workbench" }) && (
            <p className="mt-1 px-2 text-xs text-mute" data-testid="no-series">
              {tw("Scope bar, station, no series")}
            </p>
          )}
        </>
      )}
    </section>
  );
}

/** What to do while nothing is selected: click a substation on the map, Shift + click to compare, or "/" to search. It goes with the first selection. */
function EmptyPrompt() {
  const { t, i18n } = useTranslation("workbench-controls");
  const phone = useBand() === "phone";
  if (!i18n.exists("Inspector, empty, click", { ns: "workbench-controls" })) return null;
  return (
    <div
      className="flex flex-col items-center gap-1.5 rounded-card border border-dashed border-line px-3 py-4 text-center"
      data-testid="inspector-empty-state"
    >
      <MousePointerClick className="h-5 w-5 text-accent" aria-hidden="true" />
      <p className="text-sm font-semibold" data-testid="inspector-empty-click">
        {t("Inspector, empty, click")}
      </p>
      {!phone && <KeyCapLine row="Inspector, empty, shift-click" testId="inspector-empty-shift" />}
      {!phone && <KeyCapLine row="Inspector, empty, search" testId="inspector-empty-search" />}
    </div>
  );
}

interface PropertyRow {
  id: "area" | "municipality" | "basis" | "capacity" | "lowest";
  label: string;
  value: (u: Unit) => ReactNode;
}

/**
 * The selection's properties as one table: a row per property and a value column per selected substation, in the selection's order, headed by its colour and name once two or more are selected.
 * Before the first selection it is the labels with a dash for each value. The lowest net flow of the year is the substation's own, over its whole year, whatever window or variable the dock
 * shows. A label whose row is not served is left out with its values. Whether a substation is counted is not a property here: that mark and its reason are the KPI strip's alone
 * (docs/design/spec-one-fact-one-place.md).
 */
function PropertiesSection() {
  const { t, i18n } = useTranslation("workbench-controls");
  const { t: tw } = useTranslation("workbench");
  const { t: th } = useTranslation("headroom");
  const { t: ts } = useTranslation("shell");
  const lang = i18n.language as Lang;
  const bundle = useBundle().data;
  const stations = useGrid((s) => s.stations);
  const years = useSelectedYears();
  const lowest = new Map(years.map(({ key, year }) => [key, lowestFinite(year.net)]));
  const has = (row: string, ns: string): boolean => i18n.exists(row, { ns });
  const columns = stations.flatMap((k, place) => {
    const u = bundle?.units.find((x) => x.key === k);
    return u ? [{ u, place }] : [];
  });

  const candidates: (PropertyRow | null)[] = [
    has("Inspector, data, area", "workbench")
      ? {
          id: "area",
          label: tw("Inspector, data, area"),
          value: (u) => bundle?.areaNames[u.area]?.[lang] ?? u.area,
        }
      : null,
    has("Panel, details, municipality", "shell")
      ? { id: "municipality", label: ts("Panel, details, municipality"), value: (u) => u.municipality ?? DASH }
      : null,
    has("Inspector, data, built on", "workbench")
      ? {
          id: "basis",
          label: tw("Inspector, data, built on"),
          value: (u) => {
            const chip = basisChip(u.basis);
            const row = chip === "model estimate" ? "Basis marker, model estimate" : "Basis marker, published flow";
            return chip && has(row, "headroom") ? (
              // The badge takes the cell's width and its lines are balanced (as the nearby list's note is), so a wrapped marker never leaves one character alone on a line.
              <span
                className="block rounded-[3px] border border-line bg-surface-2 px-1.5 py-0.5 text-balance text-[11px] leading-tight"
                data-testid="property-basis-badge"
              >
                {th(row)}
              </span>
            ) : (
              DASH
            );
          },
        }
      : null,
    has("Card label, capacity", "headroom")
      ? {
          id: "capacity",
          label: th("Card label, capacity"),
          value: (u) =>
            u.operatingCapacityMw === null ? (
              DASH
            ) : (
              <span className="whitespace-nowrap tabular-nums">
                {nf(u.operatingCapacityMw, lang)} <span className="text-[11px] text-mute">{MW}</span>
              </span>
            ),
        }
      : null,
    has("Profile, station, lowest net flow", "workbench") && has("Profile, station, lowest net flow, hour", "workbench")
      ? {
          id: "lowest",
          label: tw("Profile, station, lowest net flow"),
          value: (u) => {
            const low = lowest.get(u.key);
            if (!low) return DASH;
            const at = hourParts(low.hour, lang);
            return (
              // The hour stands beside the value where the column has room for both, and under it where it has not; it always names the year (its long form).
              <span className="flex flex-wrap items-baseline gap-x-1">
                <span className="whitespace-nowrap tabular-nums">
                  {nf(low.value, lang, 1, true)} <span className="text-[11px] text-mute">{MW}</span>
                </span>
                <span className="text-[11px] leading-4 text-mute" data-testid="property-lowest-hour">
                  {tw("Profile, station, lowest net flow, hour", { hour: `${at.date} ${at.hh}:00` })}
                </span>
              </span>
            );
          },
        }
      : null,
  ];
  const rows = candidates.filter((r): r is PropertyRow => r !== null);
  const heading = has("Inspector, section, properties", "workbench-controls");
  const comparing = columns.length >= 2;
  // A fixed layout. With one substation (or none) a label stands beside its value. With two or more each label has a row of its own above its values, so the values get the whole width
  // and share it equally, each at least 80 px: three fit the 280 px panel, and more scroll sideways inside the section.
  const minWidth = comparing ? `${columns.length * 5}rem` : undefined;
  const value = (r: PropertyRow, u: Unit) => (
    <td key={u.key} className="px-1.5 py-1.5 align-top break-words" data-testid="property-value" data-key={u.key}>
      {r.value(u)}
    </td>
  );
  return (
    <section id="inspector-properties" className={SECTION} data-section="properties" data-testid="inspector-properties">
      {heading && <h3 className={HEADING}>{t("Inspector, section, properties")}</h3>}
      {rows.length > 0 && (
        // Many columns scroll sideways inside the section; the page itself never scrolls sideways.
        <div className="-mx-1 overflow-x-auto px-1">
          <table
            className="w-full table-fixed border-collapse text-left text-xs"
            style={minWidth ? { minWidth } : undefined}
            data-testid="properties"
            data-columns={columns.length}
          >
            {comparing ? (
              <>
                <thead>
                  <tr>
                    {columns.map(({ u, place }) => (
                      <th
                        key={u.key}
                        scope="col"
                        className="px-1.5 pb-1 align-bottom font-medium"
                        data-testid="property-column"
                        data-key={u.key}
                      >
                        {/* A name is never broken inside a word: it is cut with an ellipsis, as in the list above, and the whole name is its title (and its text for a screen reader). */}
                        <span className="flex min-w-0 items-center gap-1.5" title={u.name}>
                          <StationSwatch place={place} />
                          <span className="min-w-0 truncate" data-testid="property-column-name">
                            <PlaceName text={u.name} />
                          </span>
                        </span>
                      </th>
                    ))}
                  </tr>
                </thead>
                {rows.map((r) => (
                  <tbody key={r.id} className="border-t border-line" data-testid={`property-${r.id}`}>
                    <tr>
                      <th scope="rowgroup" colSpan={columns.length} className="px-1.5 pt-1.5 font-normal text-mute">
                        {r.label}
                      </th>
                    </tr>
                    <tr>{columns.map(({ u }) => value(r, u))}</tr>
                  </tbody>
                ))}
              </>
            ) : (
              <>
                <colgroup>
                  <col style={{ width: "7.5rem" }} />
                </colgroup>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.id} className="border-t border-line first:border-t-0" data-testid={`property-${r.id}`}>
                      <th scope="row" className="py-1.5 pr-2 align-top font-normal text-mute [overflow-wrap:anywhere]">
                        {r.label}
                      </th>
                      {columns.length === 0 ? (
                        <td className="px-1.5 py-1.5 align-top text-mute" data-testid="property-value">
                          {DASH}
                        </td>
                      ) : (
                        columns.map(({ u }) => value(r, u))
                      )}
                    </tr>
                  ))}
                </tbody>
              </>
            )}
          </table>
        </div>
      )}
    </section>
  );
}

/**
 * The context of the selection. While nothing is selected it is the scope (Japan, or the chosen areas): its name, the line that says what its figures count, and its share bars. Once a
 * substation is selected it is the other substations of the highlighted one's municipality, in the register's order and with no value, each a button that adds it to the comparison.
 */
function ContextSection() {
  const { focus, place } = useGrid();
  return (
    <section id="inspector-context" className={SECTION} data-section="context" data-testid="inspector-context">
      {focus ? <SameMunicipality focus={focus} /> : place ? null : <ScopeContext />}
    </section>
  );
}

function ScopeContext() {
  const { scopeName } = useScopeFigures();
  return (
    <>
      <h3 className={HEADING} data-testid="context-scope">
        {scopeName}
      </h3>
      <ProfileHead />
      <div className="pt-2" data-testid="profile-bars">
        <AreaShares />
      </div>
    </>
  );
}

function SameMunicipality({ focus }: { focus: string }) {
  const { t, i18n } = useTranslation("workbench-controls");
  const units = useBundle().data?.units;
  const { stations, select } = useGrid();
  const others = useMemo(() => (units ? sameMunicipality(units, focus) : []), [units, focus]);
  const list = others.filter((u) => !stations.includes(u.key));
  if (
    list.length === 0 ||
    !i18n.exists("Inspector, section, nearby", { ns: "workbench-controls" }) ||
    !i18n.exists("Compare, add", { ns: "workbench-controls" })
  )
    return null;
  return (
    <>
      <h3 className={HEADING}>{t("Inspector, section, nearby")}</h3>
      <ul className="flex flex-col" data-testid="same-municipality">
        {list.map((u) => (
          <li key={u.key}>
            <button
              type="button"
              className="flex min-h-8 w-full items-start justify-between gap-2 rounded-ctl px-2 py-1.5 text-left text-sm hover:bg-ink/[0.06] focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent max-desk:min-h-11 max-desk:py-3"
              aria-label={`${t("Compare, add")}: ${u.name}`}
              title={t("Compare, add")}
              onClick={() => {
                select(u.key, true);
                focusInspectorName();
              }}
              data-testid="same-municipality-add"
              data-key={u.key}
            >
              <PlaceName className="min-w-0 break-words whitespace-normal" text={u.name} />
              <span className="flex h-5 shrink-0 items-center" aria-hidden="true">
                <Plus className="h-3.5 w-3.5 text-mute" />
              </span>
            </button>
          </li>
        ))}
      </ul>
    </>
  );
}

/**
 * The line under the scope's name (docs/design/spec-one-fact-one-place.md, section 3): it states the counted set, with an info button that opens the basis of the scope and names the register
 * coverage as the wider base. One row key, counted once.
 */
function ProfileHead() {
  const { t, i18n } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  const { areas } = useGrid();
  const { scopeName, m, registered, frame } = useScopeFigures();
  if (!frame) return null;
  const national = areas.length === 0;
  const short = t(national ? "Inspector, head, Japan, short" : "Inspector, head, utility area, short", {
    m: nf(m, lang, 0),
    total: nf(registered, lang, 0),
  });
  const params = { k: nf(frame.areas.length, lang, 0), m: nf(m, lang, 0), total: nf(registered, lang, 0) };
  return (
    <p className="flex items-center gap-0.5 text-[11.5px] leading-4 text-mute" data-testid="profile-head">
      <span>{short}</span>
      <InfoPopover name={t("Inspector, head, about")} side="bottom" align="end" testId="profile-head-info">
        <p>{t(national ? "Inspector, head, Japan" : "Inspector, head, utility area", params)}</p>
        <p>
          {national
            ? t("Scope bar, sums, Japan", { m: nf(m, lang, 0), k: frame.areas.length })
            : t("Scope bar, sums, utility area", { m: nf(m, lang, 0), area: scopeName })}
        </p>
      </InfoPopover>
    </p>
  );
}
