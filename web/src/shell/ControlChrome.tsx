import { Activity, BookOpen, ChevronRight, Database, House, ListChecks, Map } from "lucide-react";
import { useContext, useEffect, useId, useSyncExternalStore } from "react";
import { useTranslation } from "react-i18next";
import { useLocation, useNavigate } from "react-router-dom";
import { getExpired, getSignedIn, subscribeExpired, subscribeSignedIn } from "@/auth/session";
import { PlaceName } from "@/components/PlaceName";
import { FiscalYearContext } from "@/data/fiscalYear";
import { useBuild, useBundle } from "@/data/hooks";
import { useGrid } from "@/state/store";
import { withYear } from "@/state/url";
import { CommandSearch } from "./CommandSearch";
import { InfoButton } from "./InfoButton";
import { Mark } from "./Mark";
import { documentTitle } from "./documentTitle";
import { langFromSearch } from "@/i18n";
import type { RailItem } from "./Rail";
import { useBand } from "./band";
import { StatusBar, statusBarServed } from "./StatusBar";

/**
 * The rail's entries, in the spec's order: Overview, Headroom map, Net-flow analysis, Data, Monitoring, Documentation (spec-shell-control.md section 3, spec-monitoring.md). The short name is
 * used where its row is served; otherwise the page's own name. Monitoring has no page name of its own, so its rail row is its name. On a phone, Monitoring and Documentation are the rows of
 * the More sheet, and the bottom bar has five items (the Designer, Zetrach-Solution/power-grid-dt-history#1542).
 */
export function useRailItems(): RailItem[] {
  const { t: tw, i18n } = useTranslation("workbench");
  const label = (short: string, name: string) => tw(i18n.exists(short, { ns: "workbench" }) ? short : name);
  return [
    {
      path: "/",
      label: label("Rail, overview", "Navigation, overview"),
      icon: House,
      group: "work" as const,
    },
    {
      path: "/map",
      query: "layer=headroom",
      match: (p: URLSearchParams) => p.get("layer") === "headroom",
      label: label("Rail, headroom map", "Navigation, headroom map"),
      icon: Map,
      group: "work" as const,
    },
    {
      path: "/map",
      query: "layer=net",
      match: (p: URLSearchParams) => p.get("layer") !== "headroom",
      label: label("Rail, net-flow analysis", "Navigation, net-flow analysis"),
      icon: Activity,
      group: "work" as const,
    },
    { path: "/data", label: label("Rail, data", "Navigation, data"), icon: Database, group: "lookup" as const },
    {
      path: "/monitoring",
      label: tw("Rail, monitoring"),
      // "Monitoring" clips at the rail's 56 px, so the rail writes the PM's short row (the Designer, Zetrach-Solution/power-grid-dt-history#1542), named by it where it is drawn (#318); the full row stays its title, its More sheet row and the page title.
      shortLabel: i18n.exists("Rail, monitoring, short", { ns: "workbench" })
        ? tw("Rail, monitoring, short")
        : undefined,
      icon: ListChecks,
      group: "lookup" as const,
      phoneMore: true,
    },
    {
      path: "/docs/about",
      label: label("Rail, docs", "Navigation, documentation"),
      icon: BookOpen,
      group: "foot" as const,
      section: "/docs",
      phoneMore: true,
    },
  ];
}

/** The phone bar's fifth item, "Rail, more", which opens the sheet holding Docs and Monitoring (the Designer, Zetrach-Solution/power-grid-dt-history#1542; the slot `nav.more`). */
export function useRailMore(): string | undefined {
  const { t: tw, i18n } = useTranslation("workbench");
  return i18n.exists("Rail, more", { ns: "workbench" }) ? tw("Rail, more") : undefined;
}

/** The product mark: an accent square with a bolt, and the name. */
/**
 * The breadcrumb (docs/design/spec-shell-control.md section 3): Japan, then the utility area when one is chosen, then the station; every earlier segment is a link that selects that scope,
 * the last is the selection, bold, not a link. Layer, lens and hour are kept (the state is the store's; only the selection changes).
 */
function Breadcrumb() {
  const { t } = useTranslation("workbench");
  const { i18n } = useTranslation();
  const lang = i18n.language as "en" | "ja";
  const bundle = useBundle().data;
  const { areas, focus, select, clearAreas, toggleArea } = useGrid();
  const root = t("Top bar, path, root");
  const unit = focus ? bundle?.units.find((u) => u.key === focus) : undefined;
  const areaCode = areas.length === 1 ? areas[0] : areas.length === 0 && unit ? unit.area : undefined;
  const areaName = areaCode ? (bundle?.areaNames[areaCode]?.[lang] ?? areaCode) : null;
  // `name`: the segment is a unit's name from the build (its own language); Japan and the area names are copy rows in the page's language.
  const segments: { label: string; go?: () => void; name?: boolean }[] = [];
  const last = unit ? unit.name : areaName ? areaName : root;
  segments.push({
    label: root,
    go:
      areas.length === 0 && !unit
        ? undefined
        : () => {
            clearAreas();
            select(null);
          },
  });
  if (areaName)
    segments.push({
      label: areaName,
      go: unit
        ? () => {
            select(null);
            if (areas.length === 0 && areaCode) toggleArea(areaCode);
          }
        : undefined,
    });
  if (unit) segments.push({ label: unit.name, name: true });
  void last;
  return (
    <nav
      aria-label={t("Top bar, path, name")}
      className="flex min-w-0 items-center gap-1 text-xs max-md:hidden"
      data-testid="breadcrumb"
    >
      {segments.map((s, i) => {
        const isLast = i === segments.length - 1;
        return (
          <span key={`${i}:${s.label}`} className="flex min-w-0 items-center gap-1">
            {i > 0 && <ChevronRight className="h-3 w-3 shrink-0 text-mute" aria-hidden="true" />}
            {isLast || !s.go ? (
              <span
                className={isLast ? "truncate font-semibold" : "truncate text-mute"}
                aria-current={isLast ? "page" : undefined}
              >
                {s.name ? <PlaceName text={s.label} /> : s.label}
              </span>
            ) : (
              <button
                type="button"
                className="inline-flex min-h-6 items-center truncate px-1 text-mute hover:text-ink"
                onClick={s.go}
              >
                {s.label}
              </button>
            )}
          </span>
        );
      })}
    </nav>
  );
}

/**
 * The fiscal-year selector: the published years (GET /v1/fiscal-years), the one served selected. A pick writes `fy` to the address, the latest year's too, so a shared link stays on its
 * year, and keeps every other key. With one year listed, or no list, it is the year as text and no control.
 */
function FiscalYearSelector() {
  const { t, i18n } = useTranslation("shell");
  const { rows, shown } = useContext(FiscalYearContext);
  const bundleYear = useBundle().data?.year?.fiscalYear;
  const { search, pathname } = useLocation();
  const navigate = useNavigate();
  const id = useId();
  const year = shown ?? bundleYear;
  if (year === undefined || !i18n.exists("Shell, fiscal year, year", { ns: "shell" })) return null;
  const named = (fy: number) => t("Shell, fiscal year, year", { fy });
  if (rows.length < 2)
    return (
      <span
        className="inline-flex min-h-11 items-center whitespace-nowrap px-2 text-mute desk:min-h-10"
        data-testid="fiscal-year"
      >
        {named(year)}
      </span>
    );
  return (
    <>
      <label htmlFor={id} className="sr-only">
        {t("Shell, fiscal year, label")}
      </label>
      <select
        id={id}
        className="min-h-11 rounded border border-line bg-surface px-1 font-medium text-ink desk:min-h-10"
        data-testid="fiscal-year"
        value={year}
        onChange={(e) =>
          navigate({ pathname, search: withYear(new URLSearchParams(search), Number(e.target.value)).toString() })
        }
      >
        {rows.map((r) => (
          <option key={r.fiscalYear} value={r.fiscalYear}>
            {named(r.fiscalYear)}
          </option>
        ))}
      </select>
    </>
  );
}

/**
 * The top bar: the product mark, then either the breadcrumb and the command search (the map's pages: `map`) or the page's name, an internal build's release, a lapsed session, who
 * is signed in with the sign-out control, and the language switch.
 */
export function ControlTopBar({ title, map = false }: { title: string; map?: boolean }) {
  const { t } = useTranslation("shell");
  const { t: tw } = useTranslation("workbench");
  const { t: ta } = useTranslation("account");
  const { search, pathname } = useLocation();
  const navigate = useNavigate();
  const lang = langFromSearch(search);
  // The third getter serves a server render (bars.test.tsx) the same snapshot.
  const signedIn = useSyncExternalStore(subscribeSignedIn, getSignedIn, getSignedIn);
  const expired = useSyncExternalStore(subscribeExpired, getExpired, getExpired);
  const internal = useBundle().data?.audience === "internal";
  const build = useBuild().data;
  // The one writer of the tab's title: every page passes its name here, and the title follows the route and the language (WCAG 2.2 SC 2.4.2).
  useEffect(() => {
    document.title = documentTitle(tw(title));
  }, [title, lang, tw]);
  const switchTo = () => {
    const p = new URLSearchParams(search);
    p.set("lang", lang === "ja" ? "en" : "ja");
    navigate({ pathname, search: p.toString() }, { replace: true });
  };
  return (
    <div className="flex min-w-0 flex-1 items-center gap-3 px-3 text-xs">
      <Mark />
      {map ? (
        <>
          {/* The map's name is shown by the canvas only: its level-1 heading is for a screen reader alone (WCAG 2.2 SC 1.3.1, SC 2.4.6). */}
          <h1 className="sr-only" data-testid="page-heading">
            {tw(title)}
          </h1>
          <Breadcrumb />
          <div className="mx-auto flex min-w-0 flex-1 items-center justify-center">
            <CommandSearch />
          </div>
        </>
      ) : (
        // The page's one level-1 heading, named as the tab is (technique G141): no page or region writes another.
        <h1 className="truncate text-sm font-semibold" data-testid="page-title">
          {tw(title)}
        </h1>
      )}
      {/* Internal only: a member's top bar names no release or run. The value is an English build label, so the Japanese bar leaves the line out. */}
      {internal && lang === "en" && build?.estimateVersion && (
        <span className="whitespace-nowrap text-mute max-md:hidden" data-testid="release">
          {tw("Top bar, estimate release")}: {build.estimateVersion}
        </span>
      )}
      <span className={map ? "flex shrink-0 items-center gap-1" : "ml-auto flex shrink-0 items-center gap-1"}>
        {/* Under md the bar has no room for the sentence: the notice and its control take a strip of their own under the 46 px bar, where the sentence wraps. */}
        {expired && (
          <span
            className="flex items-center gap-1 max-md:fixed max-md:inset-x-0 max-md:top-[46px] max-md:z-50 max-md:justify-between max-md:border-b max-md:border-line max-md:bg-surface max-md:pl-3"
            data-testid="session-expired-strip"
          >
            <span className="font-medium" role="alert" data-testid="session-expired">
              {ta("Session expired")}
            </span>
            <button
              className="inline-flex min-h-11 shrink-0 items-center px-2 font-medium text-ink desk:min-h-10"
              onClick={() => void expired.signIn()}
              data-testid="session-sign-in"
            >
              {ta("Header, sign in again")}
            </button>
          </span>
        )}
        {signedIn && (
          <span className="flex items-center gap-1 text-mute" data-testid="signed-in">
            {signedIn.account && (
              <span className="max-w-[7rem] truncate md:max-w-[14rem]" data-testid="signed-in-account">
                {ta("Header, signed in", { account: signedIn.account })}
              </span>
            )}
            <button
              className="inline-flex min-h-11 items-center px-2 font-medium text-ink desk:min-h-10"
              onClick={() => void signedIn.signOut()}
              data-testid="sign-out"
            >
              {ta("Header, sign out")}
            </button>
          </span>
        )}
        <FiscalYearSelector />
        <InfoButton search={search} />
        <button
          className="inline-flex min-h-11 min-w-11 items-center justify-center px-2 font-medium desk:min-h-10"
          onClick={switchTo}
          data-testid="lang-switch"
        >
          {t("Shell, language switch")}
        </button>
      </span>
    </div>
  );
}

/** The status bar, drawn where its rows are served, on a desktop only: under 1100 the sheet or the drawer carries the claim once. Null where it is not drawn, so the frame closes its row. */
export function useStatusBar(search: string) {
  const { i18n } = useTranslation("workbench");
  const desktop = useBand() === "desktop";
  return desktop && statusBarServed(i18n) ? <StatusBar search={search} /> : null;
}
