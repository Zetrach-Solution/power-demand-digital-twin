// Layer: web (presentation). The route tab row of Documentation, Data and Monitoring; the key rule is src/lib/tabKeys.ts, shared with the inspector's tab row.
import { useEffect, type KeyboardEvent } from "react";
import { NavLink, useLocation, useNavigate, type To } from "react-router-dom";
import { nextTab } from "@/lib/tabKeys";
import { cn } from "@/lib/utils";

export interface RouteTab {
  /** The tab's element id, which its panel's `aria-labelledby` names. */
  id: string;
  label: string;
  to: To;
  selected: boolean;
  testId: string;
}

const TAB = "relative inline-flex h-9 items-center border-b-2 px-2.5 text-xs";
/**
 * How a row meets the 44 px target: `reach` draws the tab 36 px high and grows its tap area downward (a row that fits its width), `scroll` draws it 44 px high below 1100 px (a row
 * that scrolls sideways on a phone, where a tap area outside the tab would be clipped).
 */
const FIT = {
  reach: {
    row: "",
    tab: "before:absolute before:inset-x-0 before:top-0 before:-bottom-2.5 before:content-['']",
  },
  scroll: { row: "overflow-x-auto", tab: "shrink-0 whitespace-nowrap max-desk:h-11" },
} as const;

/**
 * A row of tabs that are routes (the WAI-ARIA Tabs pattern with automatic activation): a link opens on its tab, the row is one Tab stop (the selected tab), Arrow Left and Right,
 * Home and End go to another tab's route and keep the focus on it, and every tab names the one panel under the row. A page that remounts the row on a route change keeps the focus,
 * because the key's navigation asks the row to focus its selected tab when it is drawn.
 */
export function RouteTabs({
  tabs,
  panelId,
  testId,
  fit = "reach",
  className,
}: {
  tabs: RouteTab[];
  panelId: string;
  testId: string;
  fit?: keyof typeof FIT;
  className?: string;
}) {
  const navigate = useNavigate();
  const location = useLocation();
  const selected = tabs.find((x) => x.selected)?.id;
  const focusTab = (location.state as { focusTab?: boolean } | null)?.focusTab === true;
  useEffect(() => {
    if (focusTab && selected) document.getElementById(selected)?.focus();
  }, [focusTab, selected, location.key]);
  const onKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const next = nextTab(
      e.key,
      tabs.findIndex((x) => x.selected),
      tabs.length,
    );
    if (next === null) return;
    e.preventDefault();
    navigate(tabs[next]!.to, { state: { focusTab: true } });
  };
  return (
    <div
      role="tablist"
      className={cn("flex shrink-0 gap-1 border-b border-line px-4 md:px-6", FIT[fit].row, className)}
      onKeyDown={onKey}
      data-testid={testId}
    >
      {tabs.map((x) => (
        <NavLink
          key={x.id}
          id={x.id}
          to={x.to}
          end
          role="tab"
          aria-selected={x.selected}
          aria-controls={panelId}
          tabIndex={x.selected || (!selected && x === tabs[0]) ? 0 : -1}
          className={cn(
            TAB,
            FIT[fit].tab,
            x.selected ? "border-mute font-semibold text-ink" : "border-transparent text-mute",
          )}
          data-testid={x.testId}
        >
          {x.label}
        </NavLink>
      ))}
    </div>
  );
}
