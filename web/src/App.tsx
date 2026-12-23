import { lazy, Suspense, useEffect, useMemo, useState, type ReactNode } from "react";
import { I18nextProvider, useTranslation } from "react-i18next";
import { BrowserRouter, Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { PUBLISHED_COPY } from "virtual:published-copy";
import { FiscalYearContext, resolveYear, setRequestedYear, type ServedYear } from "@/data/fiscalYear";
import { useBundle, useFiscalYears, useKeyNumbers } from "@/data/hooks";
import { withYear, yearOf } from "@/state/url";
import { BUILD_TIME_COPY } from "@/data/strings.buildtime";
import { createI18n, langFromSearch } from "@/i18n";
import { loadMapPage, prefetchWhenIdle } from "@/lib/prefetch";
import { REDIRECTS } from "@/modules";
import DataModule from "@/pages/DataModule";
import DatasetsPage from "@/pages/DatasetsPage";
import DocsModule from "@/pages/DocsModule";
import MonitoringModule from "@/pages/MonitoringModule";
import Overview from "@/pages/Overview";
import { ControlPage } from "@/shell/ControlPage";
import { FrameSkeleton } from "@/shell/FrameSkeleton";
import { Boundary } from "@/shell/SlotFrame";

// The map page is loaded on demand (with its map libraries); it is fetched ahead when the browser is idle and when the Map rail item is approached (lib/prefetch.ts).
const MapPage = lazy(loadMapPage);

// The slot mechanism's development harness: present only where Vite's development flag is on, so a production build carries neither the page nor its test doubles.
const SlotsHarness = import.meta.env.DEV ? lazy(() => import("@/shell/Harness")) : null;

/** A route that used to be an entry: it goes to where its content is now, keeping the language, the fiscal year and the rest of the query. */
function Moved({ to }: { to: string }) {
  const { search } = useLocation();
  const [path, own = ""] = to.split("?");
  const q = new URLSearchParams(own);
  new URLSearchParams(search).forEach((v, k) => q.set(k, v));
  return <Navigate to={{ pathname: path, search: q.toString() }} replace />;
}

function Shell() {
  const { i18n } = useTranslation("shell");
  const { search } = useLocation();
  const lang = langFromSearch(search);
  useEffect(() => {
    if (i18n.language !== lang) void i18n.changeLanguage(lang);
    document.documentElement.lang = lang;
  }, [lang, i18n]);

  useEffect(() => prefetchWhenIdle(), []);

  // Every page is drawn in the Control frame: a map page brings its own, and the others take the page frame.
  return (
    <div className="h-full" data-testid="control-host">
      <Suspense fallback={<FrameSkeleton />}>
        <Routes>
          <Route path="/" element={<Page title="Navigation, overview" page={<Overview />} />} />
          <Route path="/map" element={<MapRoute />} />
          {SlotsHarness && (
            <Route
              path="/__slots"
              element={
                <Suspense fallback={null}>
                  <SlotsHarness />
                </Suspense>
              }
            />
          )}
          {/* The Data entry: the published datasets, each with its download. The station grid, which browses the register, is the section's second page. */}
          <Route path="/data" element={<Page title="Navigation, data" page={<DatasetsPage />} />} />
          <Route path="/data/stations" element={<Page title="Navigation, data" page={<DataModule />} />} />
          {/* Monitoring's views are its own routes; one it does not draw goes to the Status view. */}
          <Route path="/monitoring/*" element={<Page title="Rail, monitoring" page={<MonitoringModule />} />} />
          {["about", "method", "sources"].map((tab) => (
            <Route
              key={tab}
              path={`/docs/${tab}`}
              element={<Page title="Navigation, documentation" page={<DocsModule />} />}
            />
          ))}
          {Object.entries(REDIRECTS).map(([from, to]) => (
            <Route key={from} path={from} element={<Moved to={to} />} />
          ))}
          <Route path="*" element={<Moved to="/" />} />
        </Routes>
      </Suspense>
    </div>
  );
}

/** The route's own sentence when its page fails to load (a rejected import) or throws while drawing: the frame stays, so the member can navigate away or reload. */
function LoadFailed() {
  const { t } = useTranslation("shell");
  return (
    <p role="alert" data-testid="route-load-failed" className="p-4 text-sm">
      {t("Shell, load failed")}
    </p>
  );
}

/** A route's error boundary, keyed by the path so that leaving the route clears the failure. It does not reload: the sentence says to. */
function RouteBoundary({ fallback, children }: { fallback: ReactNode; children: ReactNode }) {
  const { pathname } = useLocation();
  return (
    <Boundary
      key={pathname}
      fallback={fallback}
      onError={(e) => console.error(`route ${pathname} failed: ${e instanceof Error ? e.message : String(e)}`)}
    >
      {children}
    </Boundary>
  );
}

const Page = ({ title, page }: { title: string; page: ReactNode }) => (
  <ControlPage title={title}>
    <RouteBoundary fallback={<LoadFailed />}>{page}</RouteBoundary>
  </ControlPage>
);

/** The map route: its page is loaded on demand, so a failed load is reported in the page frame, under the title the map page gives the address (MapPage's layer). */
function MapRoute() {
  const { search } = useLocation();
  const headroom = new URLSearchParams(search).get("layer") === "headroom";
  const title = headroom ? "Scope bar, cell, headroom" : "Navigation, net-flow analysis";
  return (
    <RouteBoundary fallback={<Page title={title} page={<LoadFailed />} />}>
      <MapPage />
    </RouteBoundary>
  );
}

/**
 * The fiscal year, resolved before anything asks for data: the address's `fy` when the list holds it, else the list's default, and no `fy` is sent. An `fy` the list does not hold is
 * dropped from the address without a history entry. A load without `fy` waits for nothing: its requests go at once and the API's default year answers them.
 */
function Gate() {
  const years = useFiscalYears();
  const { search, pathname } = useLocation();
  const navigate = useNavigate();
  const pinned = yearOf(new URLSearchParams(search));
  const rows = years.data;
  const served = useMemo(() => resolveYear(rows ?? [], pinned), [rows, pinned]);
  // Set while rendering, so every request of the tree below, its first included, carries the year its query key names.
  setRequestedYear(served.requested);
  const unlisted = years.isSuccess && pinned !== null && served.requested === null;
  useEffect(() => {
    if (unlisted)
      navigate({ pathname, search: withYear(new URLSearchParams(search), null).toString() }, { replace: true });
  }, [unlisted, navigate, pathname, search]);
  if (pinned !== null && years.isPending) return <FrameSkeleton />;
  return (
    <FiscalYearContext.Provider value={served}>
      <Words served={served} listSettled={!years.isPending} />
    </FiscalYearContext.Provider>
  );
}

/** The page's words, for the resolved year; the queries here are keyed by it (the context above). */
function Words({ served, listSettled }: { served: ServedYear; listSettled: boolean }) {
  const { search, pathname } = useLocation();
  const lang = langFromSearch(search);
  const kn = useKeyNumbers();
  // The year the copy names: the list's, or the bundle's where the list failed or is not yet in (the same year: no `fy` was sent).
  const bundle = useBundle();
  const shown = served.shown ?? bundle.data?.year.fiscalYear ?? null;
  const yearless = shown === null && listSettled && bundle.isError;
  // The page's words are the published copy the build carries (issue #323). The served copy (GET /v1/copy) neither removes, adds nor overrides a row: an override needs a copy
  // stamp that the served load does not record yet (the Validator's ruling of 2026-11-17), so a served row can never hide an element or bring back an older wording.
  // The instance is built once per data load and year; the language changes through changeLanguage in the shell. It outlives the load: once a session ends the query cache is
  // purged and a refetch without a token can fail, and the page must keep its words, so the top bar still says the session has expired and offers to sign in again.
  const [built, setBuilt] = useState<{
    data: unknown;
    fy: number | null;
    i18n: ReturnType<typeof createI18n>;
  } | null>(null);
  if (kn.data !== undefined && (shown !== null || yearless) && (kn.data !== built?.data || shown !== built?.fy))
    setBuilt({ data: kn.data, fy: shown, i18n: createI18n(PUBLISHED_COPY, kn.data, lang, shown ?? undefined) });
  const i18n = built?.i18n ?? null;
  const year = useMemo(() => ({ ...served, shown: built?.fy ?? null }), [served, built?.fy]);
  if (kn.isError && !i18n) return <p className="p-4 text-sm">{BUILD_TIME_COPY[lang]}</p>; // the one row embedded at build time: the page's figures did not load
  // A canvas page paints its frame before the copy arrives (no word, no number); every other page keeps its plain wait.
  if (!i18n) return pathname.startsWith("/__slots") ? <p className="p-4 text-sm text-mute">…</p> : <FrameSkeleton />;
  return (
    <FiscalYearContext.Provider value={year}>
      <I18nextProvider i18n={i18n}>
        <Shell />
      </I18nextProvider>
    </FiscalYearContext.Provider>
  );
}

export default function App() {
  return (
    // A location change is applied at once, as before react-router 7, which wraps it in a transition by default: a control whose state lives in the address (a filter
    // checkbox) would otherwise show its old state until the transition commits.
    <BrowserRouter useTransitions={false}>
      <Gate />
    </BrowserRouter>
  );
}
