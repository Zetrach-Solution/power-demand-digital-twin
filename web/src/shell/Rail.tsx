import { MoreHorizontal, type LucideIcon } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { prefetchRoute } from "@/lib/prefetch";
import { cn } from "@/lib/utils";

/** One rail item: a route, a label and an icon. The label is served copy; a reserved item is simply not in the list, so it is not drawn. */
export interface RailItem {
  path: string;
  label: string;
  /** The rail's own shorter text, where the label clips at the rail's width (served copy too). Where the rail draws its text, it writes this, and the link's accessible name is this
   * text, so a name spoken from the screen reaches the link (WCAG 2.5.3; the Designer, #318). Where the rail draws no text (640 to 1099 px), the name is the label. The label stays the
   * title, the More sheet's row and the page title. */
  shortLabel?: string;
  icon: LucideIcon;
  /** Items of one group sit together; a hairline separates groups (work, look up, foot). */
  group: "work" | "lookup" | "foot";
  /** Where the route is only the start of a section (a nested path keeps the item active). */
  end?: boolean;
  /** A path prefix that keeps the item active, where the item's own route is only the section's first page (Documentation: /docs/*). */
  section?: string;
  /** Two items can share one route and differ in what the address says (the map's layer): the query the link carries, and the test of the address that makes the item the active one. */
  query?: string;
  match?: (params: URLSearchParams) => boolean;
  /** On a phone the item is a row of the More sheet, not an item of the bottom bar (Designer, Zetrach-Solution/power-grid-dt-history#1542). A tablet and a desktop keep it in the rail. */
  phoneMore?: boolean;
}

/** The link's query: the item's own (layer=headroom) first, then the language and whatever else the frame carries. */
const linkSearch = (item: RailItem, search: string) => {
  const q = new URLSearchParams(item.query ?? "");
  new URLSearchParams(search).forEach((v, k) => q.set(k, v));
  return q.toString();
};

const itemId = (item: RailItem) => `${item.path}${item.query ? `?${item.query}` : ""}`;

/** The 2 px accent bar of the active item: along the bottom bar's upper edge on a phone, on the rail's left edge from a tablet up. */
const ActiveBar = () => (
  <span
    aria-hidden="true"
    data-testid="rail-active-bar"
    className="absolute bg-accent max-sm:inset-x-0 max-sm:top-0 max-sm:h-0.5 sm:inset-y-0 sm:left-0 sm:w-0.5"
  />
);

const ITEM =
  "relative flex min-h-11 flex-col items-center justify-center gap-0.5 px-0.5 py-1.5 text-mute hover:text-ink focus-visible:outline focus-visible:outline-2";
const LABEL = "line-clamp-2 max-w-full text-balance text-center text-[9.5px] leading-3 sm:max-desk:sr-only";
// An item with a short label writes it where the rail draws text and is named by it there; from 640 to 1099 px the rail draws none, and a hidden full label names the item instead.
const SHORT = "line-clamp-2 max-w-full text-balance text-center text-[9.5px] leading-3 sm:max-desk:hidden";
const FULL_UNDRAWN = "hidden sm:max-desk:block sm:max-desk:sr-only";

/**
 * The rail (docs/design/spec-shell-control.md section 2): 56 px wide, an icon above a 9.5 px label, labels always visible. The active item has the surface-2 fill and a 2 px accent bar
 * on its left edge. On a tablet it is icons only (48 px) and on a phone the bottom bar. The order is the order of `items`, which is the spec's order; nothing here reorders it.
 *
 * On a phone, where `more` is given, the items marked `phoneMore` leave the bottom bar for a sheet of 44 px rows that the bar's last item, More, opens (Designer, Zetrach-Solution/power-grid-dt-history#1542). Without the
 * row for More every item stays in the bar.
 */
export function Rail({
  items,
  label,
  search,
  more,
}: {
  items: readonly RailItem[];
  label: string;
  search: string;
  more?: string;
}) {
  const { pathname, search: here } = useLocation();
  const params = new URLSearchParams(here);
  const on = (item: RailItem) =>
    (item.match ? item.match(params) : true) &&
    (item.section
      ? pathname === item.section || pathname.startsWith(`${item.section}/`)
      : (item.end ?? item.path === "/")
        ? pathname === item.path
        : pathname === item.path || pathname.startsWith(`${item.path}/`));
  const sheetItems = more ? items.filter((i) => i.phoneMore) : [];
  return (
    <nav
      aria-label={label}
      className="flex min-w-0 grow border-line bg-surface max-sm:flex-row max-sm:justify-around max-sm:border-t sm:flex-col sm:items-stretch sm:border-r sm:py-2"
      data-testid="rail"
    >
      {items.map((item, i) => {
        const Icon = item.icon;
        const startsGroup = i > 0 && items[i - 1]!.group !== item.group;
        return (
          <Link
            key={itemId(item)}
            to={{ pathname: item.path, search: linkSearch(item, search) }}
            title={item.label}
            aria-current={on(item) ? "page" : undefined}
            onPointerEnter={() => prefetchRoute(item.path)}
            onFocus={() => prefetchRoute(item.path)}
            data-testid={`rail-${itemId(item)}`}
            className={cn(
              ITEM,
              "min-w-0 max-sm:flex-1 sm:w-full",
              startsGroup && "sm:mt-2 sm:border-t sm:border-line sm:pt-3",
              sheetItems.includes(item) && "max-sm:hidden",
              on(item) && "bg-surface-2 text-ink",
            )}
          >
            {on(item) && <ActiveBar />}
            <Icon className="h-5 w-5" aria-hidden="true" />
            {item.shortLabel ? (
              <>
                <span className={SHORT} data-testid="rail-label">
                  {item.shortLabel}
                </span>
                <span className={FULL_UNDRAWN} data-testid="rail-label-undrawn">
                  {item.label}
                </span>
              </>
            ) : (
              <span className={LABEL} data-testid="rail-label">
                {item.label}
              </span>
            )}
          </Link>
        );
      })}
      {more && sheetItems.length > 0 && <MoreItem label={more} items={sheetItems} on={on} search={search} />}
    </nav>
  );
}

/**
 * The phone bar's More item and its sheet: a sheet of 44 px rows, one per item, each the rail's icon and label. The sheet and its backdrop sit above the bar, their lower edge at the
 * bar's upper edge, so the bar stays in view and More stays the toggle that closes it (Designer, Zetrach-Solution/power-grid-dt-history#1542). While one of its rows is the page in view, More is the bar's current item
 * (`aria-current="page"`) and that row is marked the current page. Escape, the backdrop, More and a row close the sheet; Escape and the backdrop give the focus back to More.
 */
function MoreItem({
  label,
  items,
  on,
  search,
}: {
  label: string;
  items: readonly RailItem[];
  on: (item: RailItem) => boolean;
  search: string;
}) {
  const [open, setOpen] = useState(false);
  // The distance from the viewport's lower edge to the bar's upper edge, measured while the sheet is open, so the sheet and its backdrop end where the bar begins.
  const [above, setAbove] = useState(0);
  const button = useRef<HTMLButtonElement>(null);
  const first = useRef<HTMLAnchorElement>(null);
  const active = items.some(on);
  const measure = useCallback(() => {
    const bar = button.current?.closest("nav");
    if (bar) setAbove(Math.max(0, window.innerHeight - bar.getBoundingClientRect().top));
  }, []);
  useEffect(() => {
    if (!open) return;
    first.current?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    document.addEventListener("keydown", key);
    window.addEventListener("resize", measure);
    return () => {
      document.removeEventListener("keydown", key);
      window.removeEventListener("resize", measure);
    };
  }, [open, measure]);
  // Another bar item stays in use under the sheet: moving to its page closes the sheet. The page is the path and the map's layer; the rest of the address (the hour, the
  // selection) changes while a map plays and does not close it.
  const { pathname, search: here } = useLocation();
  const layer = new URLSearchParams(here).get("layer");
  const page = JSON.stringify([pathname, layer]);
  const [lastPage, setLastPage] = useState(page);
  if (lastPage !== page) {
    setLastPage(page);
    setOpen(false);
  }
  return (
    <>
      <button
        ref={button}
        type="button"
        title={label}
        aria-haspopup="dialog"
        aria-expanded={open}
        aria-current={active ? "page" : undefined}
        onClick={() => {
          // Measured as it opens, so the sheet's first frame is already above the bar.
          if (!open) measure();
          setOpen(!open);
        }}
        data-testid="rail-more"
        data-active={active ? "true" : undefined}
        className={cn(ITEM, "min-w-0 flex-1 sm:hidden", active && "bg-surface-2 text-ink")}
      >
        {active && <ActiveBar />}
        <MoreHorizontal className="h-5 w-5" aria-hidden="true" />
        <span className={LABEL}>{label}</span>
      </button>
      {open && (
        <>
          <div
            className="fixed inset-x-0 top-0 z-40 bg-scrim sm:hidden"
            style={{ bottom: above }}
            aria-hidden="true"
            onClick={() => {
              setOpen(false);
              button.current?.focus();
            }}
            data-testid="rail-more-backdrop"
          />
          {/* Not modal: the bar under it stays in use, and More closes the sheet. */}
          <div
            role="dialog"
            aria-label={label}
            className="fixed inset-x-0 z-50 rounded-t-card border-t border-line bg-surface shadow-float sm:hidden"
            style={{ bottom: above }}
            data-testid="rail-more-sheet"
          >
            <ul className="divide-y divide-line py-1">
              {items.map((item, i) => {
                const Icon = item.icon;
                return (
                  <li key={itemId(item)}>
                    <Link
                      ref={i === 0 ? first : undefined}
                      to={{ pathname: item.path, search: linkSearch(item, search) }}
                      aria-current={on(item) ? "page" : undefined}
                      onClick={() => setOpen(false)}
                      data-testid={`rail-more-${itemId(item)}`}
                      className={cn(
                        "flex min-h-11 items-center gap-3 px-4 text-sm hover:bg-surface-2 focus-visible:outline focus-visible:outline-2",
                        on(item) ? "font-semibold text-ink" : "text-ink",
                      )}
                    >
                      <Icon className="h-5 w-5 shrink-0 text-mute" aria-hidden="true" />
                      {item.label}
                    </Link>
                  </li>
                );
              })}
            </ul>
          </div>
        </>
      )}
    </>
  );
}
