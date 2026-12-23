import { Search } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { PlaceName } from "@/components/PlaceName";
import { useBundle } from "@/data/hooks";
import { useBand } from "@/shell/band";
import type { Unit } from "@/data/types";
import { useToolbarBox } from "@/state/toolbarBox";
import { cn } from "@/lib/utils";
import { nextActive, searchMunicipalities, searchOptions, searchUnits, type SearchOption } from "@/lib/search";

/**
 * The map's search box: substation name, register key or municipality, matched in the browser over the bundle's units. A result selects the
 * unit and focuses it, whether it has a polygon or only a position. Where the map is under 560 px wide (`stack`) it sits under the legend, across the map; wider, it
 * is top right, or between the legend and the Function switch where that switch is on the map (tablet widths).
 */
export function MapSearch({
  units,
  onPick,
  onPickMunicipality,
  notOnMap,
  stack,
  bar = false,
}: {
  units: Unit[];
  onPick: (unit: Unit) => void;
  /** Where given, a municipality the text names is offered as a result of its own, and choosing it hands over the units in it. */
  onPickMunicipality?: (units: Unit[]) => void;
  /** Whether the map draws nothing for this unit (no service area, or no recorded location): its result carries the "not on the map" tag. */
  notOnMap?: (unit: Unit) => boolean;
  stack: boolean;
  /** Drawn in the frame's top bar (30 px, a "/" hint, results below it) rather than floating over the map. */
  bar?: boolean;
}) {
  const { t } = useTranslation("shell");
  const [text, setText] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const listId = useId();
  const field = useRef<HTMLInputElement>(null);
  // "/" reaches the field from anywhere on the page that is not already a text field.
  useEffect(() => {
    if (!bar) return;
    const key = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return;
      if (t && (t.tagName === "INPUT" || t.tagName === "TEXTAREA" || t.tagName === "SELECT" || t.isContentEditable))
        return;
      e.preventDefault();
      field.current?.focus();
    };
    document.addEventListener("keydown", key);
    return () => document.removeEventListener("keydown", key);
  }, [bar]);
  // Where the map holds a toolbar, a stacked search starts below it (and below the strip a mark draws under it); without one it sits at its own place.
  const toolbarBottom = useToolbarBox((s) => s.bottom);
  const { i18n } = useTranslation();
  // On a phone the top bar's field is about 215 px wide, so the long placeholder is cut mid-word; a short row is used there, where the build serves one.
  const phone = useBand() === "phone";
  const shortPlaceholder = bar && phone && i18n.exists("Search, placeholder, short", { ns: "register" });
  const areaNames = useBundle().data?.areaNames;
  const lang = i18n.language === "ja" ? "ja" : "en";
  // A result's second line names where the station is: the served area name (it carries the area word) and the municipality. The register key is never shown.
  const place = (u: Unit) => {
    const area = areaNames?.[u.area]?.[lang] ?? "";
    if (!u.municipality) return area;
    return i18n.exists("Search, result, place", { ns: "workbench-controls" })
      ? t("Search, result, place", { ns: "workbench-controls", area, municipality: u.municipality })
      : area;
  };
  // The tag is drawn only where its row is served (no row, no line).
  const tagged = i18n.exists("Search, tag, not on the map", { ns: "workbench-controls" });
  const hits = searchUnits(units, text);
  const towns = onPickMunicipality ? searchMunicipalities(units, text) : [];
  // One list of what is drawn, municipalities then stations: the arrows, the highlight and Enter all index it (the APG combobox).
  const options = searchOptions(towns, hits);
  const shown = open && text.trim() !== "";
  const optionId = (o: SearchOption) => `${listId}-${o.id}`;
  const current = shown ? options[active] : undefined;
  const pick = (unit: Unit) => {
    onPick(unit);
    setText("");
    setOpen(false);
  };
  const pickTown = (units: Unit[]) => {
    onPickMunicipality?.(units);
    setText("");
    setOpen(false);
  };
  return (
    <div
      className={cn(
        bar ? "relative w-full max-w-[400px] text-sm" : "absolute z-10 text-sm",
        !bar &&
          (stack
            ? cn("left-2 right-2", toolbarBottom === 0 && "top-14")
            : "right-2 top-2 w-96 max-w-[calc(100%-1rem)] md:max-desk:left-[17rem] [[data-look=control]_&]:md:max-desk:left-2 md:max-desk:right-[7.5rem] md:max-desk:w-auto max-md:[@media(max-height:520px)]:left-[7.5rem] max-md:[@media(max-height:520px)]:top-2"),
      )}
      style={!bar && stack && toolbarBottom > 0 ? { top: toolbarBottom + 8 } : undefined}
      data-testid="map-search"
    >
      {bar && (
        <Search
          className="pointer-events-none absolute left-2.5 top-1/2 h-3.5 w-3.5 -translate-y-1/2 text-mute"
          aria-hidden="true"
        />
      )}
      <input
        ref={field}
        type="search"
        role="combobox"
        aria-expanded={shown}
        aria-controls={listId}
        aria-autocomplete="list"
        aria-activedescendant={current ? optionId(current) : undefined}
        aria-label={t("Search, label", { ns: "workbench-controls" })}
        placeholder={t(shortPlaceholder ? "Search, placeholder, short" : "Search, placeholder", { ns: "register" })}
        value={text}
        className={
          bar
            ? "h-[30px] w-full rounded-ctl border border-line bg-surface-2 pl-8 pr-8 text-[13px] text-ellipsis max-sm:h-9 max-sm:text-base"
            : "min-h-11 w-full text-ellipsis rounded-md border border-line bg-surface/95 px-3 shadow-float"
        }
        data-testid="map-search-input"
        onChange={(e) => {
          setText(e.target.value);
          setActive(0);
          setOpen(true);
        }}
        onKeyDown={(e) => {
          const next = shown ? nextActive(e.key, active, options.length) : null;
          if (next !== null) {
            e.preventDefault();
            setActive(next);
          } else if (e.key === "Enter" && current) {
            e.preventDefault();
            if (current.kind === "municipality") pickTown(current.municipality.units);
            else pick(current.hit.unit);
          } else if (e.key === "Escape") {
            setText("");
            setOpen(false);
          }
        }}
      />
      {bar && text === "" && (
        <kbd
          className="pointer-events-none absolute right-2 top-1/2 -translate-y-1/2 rounded border border-line px-1.5 font-mono text-[10px] text-mute max-sm:hidden"
          aria-hidden="true"
        >
          /
        </kbd>
      )}
      <ul
        id={listId}
        role="listbox"
        className={cn(
          "mt-1 overflow-hidden rounded-md border border-line bg-surface shadow-float empty:hidden",
          bar && "absolute left-0 right-0 top-full z-50 max-h-[60vh] overflow-y-auto",
        )}
        data-testid="map-search-results"
        hidden={!open || text.trim() === ""}
      >
        {options.map((o, k) =>
          o.kind === "municipality" ? (
            <li
              key={`m:${o.municipality.name}`}
              id={optionId(o)}
              role="option"
              aria-selected={k === active}
              data-testid="map-search-municipality"
              data-municipality={o.municipality.name}
              className={cn(
                "flex min-h-11 cursor-pointer flex-col justify-center border-b border-line px-3 py-1 font-medium",
                k === active && "bg-surface-2",
              )}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => pickTown(o.municipality.units)}
            >
              <PlaceName className="whitespace-normal break-words" text={o.municipality.name} />
            </li>
          ) : (
            <li
              key={o.hit.unit.key}
              id={optionId(o)}
              role="option"
              aria-selected={k === active}
              data-testid="map-search-result"
              data-key={o.hit.unit.key}
              className={cn(
                "flex min-h-11 cursor-pointer flex-col justify-center px-3 py-1",
                k === active && "bg-surface-2",
              )}
              onMouseDown={(e) => e.preventDefault()}
              onClick={() => pick(o.hit.unit)}
            >
              {/* The name wraps: two names that share a long prefix must read differently before the pick. The place line may stay one line; the inspector shows it in full. */}
              <PlaceName className="whitespace-normal break-words" text={o.hit.unit.name} />
              <span className="truncate text-[11px] text-mute">{place(o.hit.unit)}</span>
              {notOnMap?.(o.hit.unit) && tagged && (
                <span className="truncate text-[11px] text-mute" data-testid="map-search-not-on-map">
                  {t("Search, tag, not on the map", { ns: "workbench-controls" })}
                </span>
              )}
            </li>
          ),
        )}
      </ul>
      {/* A listbox holds options only: the no-match line is a polite status beside it, in the DOM from the first paint so its text change is announced (WCAG 4.1.3). */}
      <div role="status" aria-live="polite" className={cn(bar && "absolute left-0 right-0 top-full z-50")}>
        {shown && options.length === 0 && (
          <p
            className="mt-1 overflow-hidden rounded-md border border-line bg-surface px-3 py-2 text-mute shadow-float"
            data-testid="map-search-none"
          >
            {t("Search, no result, name, code or municipality", { ns: "workbench-controls" })}
          </p>
        )}
      </div>
    </div>
  );
}
