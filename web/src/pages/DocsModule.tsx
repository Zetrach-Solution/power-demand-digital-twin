import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { NavLink, useLocation, useMatch } from "react-router-dom";
import { useBuild, useKeyNumbers } from "@/data/hooks";
import { builtDate } from "@/lib/caveat";
import { AboutPage } from "@/pages/AboutPage";
import { useDocsTabs } from "@/pages/docsTabs";
import { SourcesPage } from "@/pages/SourcesPage";
import { langFromSearch } from "@/i18n";
import { reachedShare } from "@/lib/reachedShare";
import { longDate } from "@/lib/time";
import { methodPdfName, pageFooterCss } from "@/lib/methodPdf";
import { trustFigures, trustRows } from "@/lib/trustFigures";
import { cn } from "@/lib/utils";
import { MapColoursSection } from "./MapColoursSection";

/**
 * Documentation. Its tabs are URL segments, so a link opens on its tab; only a tab with content is drawn (Sources and terms, About and Validation wait for their rows). Today
 * that is the Method tab. Nothing in the rail opens an unfinished page.
 */
export default function DocsModule() {
  const { t, i18n } = useTranslation("workbench");
  const { search } = useLocation();
  const lang = langFromSearch(search);
  const to = { pathname: "/docs/method", search: new URLSearchParams({ lang }).toString() };
  const toAbout = { pathname: "/docs/about", search: to.search };
  // About is the first tab and the landing one; which tabs are drawn is one rule, shared with the Overview's links.
  const { about, method, validation, sources, sourceRows } = useDocsTabs();
  const onAboutRoute = useMatch("/docs/about") !== null;
  // The tab is selected when the route is its own, not because it is the only tab.
  const onMethodRoute = useMatch("/docs/method") !== null;
  const onSourcesRoute = useMatch("/docs/sources") !== null;
  const onSources = sources && onSourcesRoute;
  const onAbout = about && onAboutRoute && !onSources;
  const onMethod = !onSources && !onAbout && onMethodRoute;
  const toSources = { pathname: "/docs/sources", search: to.search };
  // The line shown after a redirect from the old validation route: the validation account is not published, and the Method tab says what is checked. Never in the rail.
  const pending =
    new URLSearchParams(search).get("note") === "validation-pending" &&
    i18n.exists("Documentation, validation pending", { ns: "workbench" });
  return (
    <div className="flex min-h-0 flex-1 flex-col overflow-auto print:block print:overflow-visible" data-testid="docs">
      <div
        role="tablist"
        className="flex shrink-0 gap-1 border-b border-line px-4 md:px-6 print:hidden"
        data-testid="docs-tabs"
      >
        {about && (
          <NavLink
            to={toAbout}
            role="tab"
            aria-selected={onAbout}
            className={({ isActive }) =>
              cn(
                "relative inline-flex h-9 items-center border-b-2 px-2.5 text-xs before:absolute before:inset-x-0 before:top-0 before:-bottom-2.5 before:content-['']",
                isActive ? "border-mute font-semibold text-ink" : "border-transparent text-mute",
              )
            }
            data-testid="docs-tab-about"
          >
            {t("Shell, navigation, about", { ns: "shell" })}
          </NavLink>
        )}
        {method && (
          <NavLink
            to={to}
            role="tab"
            aria-selected={onMethod}
            className={({ isActive }) =>
              cn(
                "relative inline-flex h-9 items-center border-b-2 px-2.5 text-xs before:absolute before:inset-x-0 before:top-0 before:-bottom-2.5 before:content-['']",
                isActive ? "border-mute font-semibold text-ink" : "border-transparent text-mute",
              )
            }
            data-testid="docs-tab-method"
          >
            {t("Documentation, tab, method")}
          </NavLink>
        )}
        {sources && (
          <NavLink
            to={toSources}
            role="tab"
            aria-selected={onSources}
            className={({ isActive }) =>
              cn(
                "relative inline-flex h-9 items-center border-b-2 px-2.5 text-xs before:absolute before:inset-x-0 before:top-0 before:-bottom-2.5 before:content-['']",
                isActive ? "border-mute font-semibold text-ink" : "border-transparent text-mute",
              )
            }
            data-testid="docs-tab-sources"
          >
            {t("Documentation, tab, sources and terms")}
          </NavLink>
        )}
      </div>
      {pending && (
        <p className="px-4 pt-3 text-sm text-mute md:px-6" data-testid="docs-validation-pending">
          {t("Documentation, validation pending")}
        </p>
      )}
      {onSources ? (
        <SourcesPage rows={sourceRows!} lang={lang} />
      ) : onAbout ? (
        <AboutPage sourcesTab={sources} validationTab={validation} />
      ) : (
        <MethodPage sourcesTab={sources} />
      )}
    </div>
  );
}

/** The Method row that points to the Sources and terms tab: drawn only where that tab is, so the pointer never leads nowhere. */
const POINTS_TO_SOURCES = "Method, inputs, sources";

interface Row {
  key: string;
  vars?: Record<string, unknown>;
}

/**
 * The Method tab (docs/design/spec-method-page.md): one readable column, in the spec's order. The words are the PM's and the Validator's; the page draws a section only when
 * its heading row and a body row are in the served copy (no row, no line), so section 7, which has no rows yet, is absent, and 9 and 10 are not drawn.
 * The share of hours is the key numbers' `headroom.share_of_hours`, filled into the row; no figure is typed here.
 */
function MethodPage({ sourcesTab }: { sourcesTab: boolean }) {
  const { t, i18n } = useTranslation("workbench");
  const { t: th } = useTranslation("headroom");
  const kn = useKeyNumbers().data;
  const location = useLocation();
  const lang = langFromSearch(location.search);
  // The build date, from the version route (`builtAt`), not from the member bundle: the page, its PDF button and its footer need no more than this one small answer, where the bundle takes
  // seconds on a cold link. It is the date the finding strip and the card name.
  const builtAt = useBuild().data?.builtAt;
  const asOf = builtAt ? builtDate(builtAt) : undefined;
  const built = asOf ? longDate(asOf, lang) : undefined;
  const share = reachedShare(kn);
  const trust = trustFigures(kn, lang);
  const has = (k: string) => i18n.exists(k, { ns: "workbench" });
  // A link to a section (the legend's "How to read this map") scrolls to it once the page has drawn it.
  useEffect(() => {
    if (location.hash) document.getElementById(location.hash.slice(1))?.scrollIntoView();
  }, [location.hash, i18n.language]);
  const section = (id: string, heading: string, rows: Row[]) => {
    // A row that needs a figure the build has not published is left out, not drawn with a hole.
    const drawn = rows.filter(
      (r) =>
        has(r.key) && !(r.key === POINTS_TO_SOURCES && !sourcesTab) && !Object.values(r.vars ?? {}).includes(undefined),
    );
    if (!has(heading) || drawn.length === 0) return null;
    return (
      <section key={id} className="space-y-2" data-testid={`method-${id}`}>
        <h3 className="text-base font-semibold">{t(heading)}</h3>
        {drawn.map((r) => (
          <p key={r.key} className="text-sm leading-relaxed" data-testid="method-row">
            {t(r.key, r.vars ?? {})}
          </p>
        ))}
      </section>
    );
  };
  // Section 5: two lists, one row per item, never collapsed. A list with no items, or a heading that is not served, is not drawn.
  const list = (id: string, heading: string, keys: string[]) => {
    const drawn = keys.filter(has);
    if (!has(heading) || drawn.length === 0) return null;
    return (
      <div key={id} data-testid={`method-criteria-${id}`}>
        <h4 className="text-sm font-semibold">{t(heading)}</h4>
        <ul className="list-disc space-y-1 pl-5 text-sm leading-relaxed">
          {drawn.map((k) => (
            <li key={k}>{t(k)}</li>
          ))}
        </ul>
      </div>
    );
  };
  const criteria = () => {
    const lists = [
      list("included", "Method, criteria, included, heading", ["Method, criteria, included, transformer"]),
      list("excluded", "Method, criteria, excluded, heading", [
        "Method, criteria, excluded, lines",
        "Method, criteria, excluded, feeder",
        "Method, criteria, excluded, voltage",
        "Method, criteria, excluded, protection",
        "Method, criteria, excluded, fault level",
        "Method, criteria, excluded, N-1",
        "Method, criteria, excluded, upstream",
        "Method, criteria, excluded, queue",
      ]),
    ].filter(Boolean);
    if (!has("Method, criteria, heading") || lists.length === 0) return null;
    return (
      <section className="space-y-3" data-testid="method-criteria">
        <h3 className="text-base font-semibold">{t("Method, criteria, heading")}</h3>
        {lists}
      </section>
    );
  };
  const caveat = i18n.exists("Headroom, caveat, member, lead", { ns: "headroom" });
  // The versioned file: whenever this page is printed or saved as PDF (the button, or the browser's own print), the document is named for the build date and every page carries the
  // footer row, which holds the build date. Neither carries a release or a run id.
  const pdfName = asOf ? methodPdfName(asOf) : undefined;
  const footerRow =
    built && has("Method, PDF, footer")
      ? t("Method, PDF, footer", { built, page: "{page}", pages: "{pages}" })
      : undefined;
  useEffect(() => {
    if (!pdfName) return;
    let before = document.title;
    const start = () => {
      before = document.title;
      document.title = pdfName;
    };
    const end = () => {
      document.title = before;
    };
    window.addEventListener("beforeprint", start);
    window.addEventListener("afterprint", end);
    return () => {
      window.removeEventListener("beforeprint", start);
      window.removeEventListener("afterprint", end);
    };
  }, [pdfName]);
  return (
    <article className="mx-auto w-full max-w-3xl space-y-6 p-4 md:p-6" data-testid="method-page">
      {footerRow && <style data-testid="method-pdf-footer">{pageFooterCss(footerRow)}</style>}
      <div className="flex items-start justify-between gap-3">
        {has("Documentation, tab, method") && (
          <h2 className="text-xl font-semibold">{t("Documentation, tab, method")}</h2>
        )}
        {pdfName && has("Method, PDF, download") && (
          <button
            type="button"
            className="min-h-11 shrink-0 rounded-md border border-line px-3 text-sm font-medium hover:bg-surface-2 print:hidden"
            onClick={() => window.print()}
            data-testid="method-pdf-download"
          >
            {t("Method, PDF, download")}
          </button>
        )}
      </div>
      {/* 1. What this value is: the card's caveat line, one source, set apart at the top. */}
      {caveat && (
        <p
          className="rounded-card border border-line bg-surface-2 p-3 text-sm font-medium"
          data-testid="method-screening"
        >
          {th("Headroom, caveat, member, lead")}
        </p>
      )}
      {section("formula", "Method, formula, heading", [
        { key: "Method, formula" },
        { key: "Method, formula, worked line" },
      ])}
      {section("inputs", "Method, inputs, heading", [
        { key: "Method, inputs, capacity" },
        { key: "Method, inputs, net flow", vars: { built } },
        { key: "Method, inputs, map" },
        { key: "Method, inputs, sources" },
      ])}
      <MapColoursSection />
      {section("statistic", "Method, statistic, heading", [
        { key: "Method, statistic, share of hours", vars: { share } },
        { key: "Method, statistic, sides" },
        { key: "Method, statistic, floor" },
        { key: "Method, statistic, whole year" },
      ])}
      {criteria()}
      {section("use", "Method, use, heading", [{ key: "Method, data centre sentence" }])}
      {/* 7. How far it can be trusted: the Validator's rows. A row whose figure the build has not published is left out; no accuracy figure is claimed here. */}
      {section("trust", "Method, trust, heading", trustRows(trust))}
      {section("currency", "Method, freshness, heading", [{ key: "Method, freshness", vars: { built } }])}
    </article>
  );
}
