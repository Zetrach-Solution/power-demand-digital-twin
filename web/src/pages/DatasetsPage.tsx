// Layer: web (presentation). Single source: the dataset catalogue the API serves (GET /v1/datasets, generated from dbt's manifest); the words are copy rows.
import { Download, Search } from "lucide-react";
import { useState, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { Link, Navigate, useLocation, useSearchParams } from "react-router-dom";
import { PanelSkeleton } from "@/components/Skeleton";
import { gridData } from "@/data";
import { useDatasets } from "@/data/hooks";
import { langFromSearch } from "@/i18n";
import type { Dataset, DatasetFormat, Lang } from "@/data/types";
import { copyKeys, fileOf, fold, GRAIN_ROW, GROUP_ROW, groupsOf, matches, sizeLabel } from "@/lib/datasets";
import { downloadBlob } from "@/lib/export";
import { longDate } from "@/lib/time";
import { cn } from "@/lib/utils";
import { DataTabs, dataPanel } from "./DataTabs";

const FORMATS: { id: DatasetFormat; label: string }[] = [
  { id: "parquet", label: "Parquet" },
  { id: "csv", label: "CSV" },
];

/** The search's words marked where they occur in a line (only where folding keeps the line's length, so the marks fall on the right letters). */
function Marked({ text, words }: { text: string; words: string }): ReactNode {
  const terms = fold(words).split(/\s+/).filter(Boolean);
  const folded = fold(text);
  if (terms.length === 0 || folded.length !== text.length) return text;
  const hit = new Array<boolean>(text.length).fill(false);
  for (const t of terms)
    for (let i = folded.indexOf(t); i >= 0; i = folded.indexOf(t, i + 1)) hit.fill(true, i, i + t.length);
  const parts: ReactNode[] = [];
  for (let i = 0; i < text.length;) {
    let j = i;
    while (j < text.length && hit[j] === hit[i]) j++;
    parts.push(
      hit[i] ? (
        <mark key={i} className="rounded-xs bg-accent/35 text-ink">
          {text.slice(i, j)}
        </mark>
      ) : (
        text.slice(i, j)
      ),
    );
    i = j;
  }
  return parts;
}

/**
 * The Data page (docs/design proposal "Data page v3", slice 1): one table of the published datasets, grouped, with a search, group chips and a format switch, and one download per
 * row that saves the dataset's whole-year file as the data side made it. Every row is the catalogue route's: the page holds no dataset of its own, and a dataset the route does not
 * list (not published, or its files not ready) is not drawn. A phone shows the same rows as a list, and offers no file packed as a ZIP (the hourly CSV files run to a few hundred
 * megabytes, which the browser holds while it saves them). No version and no run id: the catalogue carries neither. The page is never blank or a dead end: the Data tabs keep the
 * station grid one press away, the grid opens here where the page's own rows are not served, and where the catalogue is not served the page says so beside a link to the grid.
 */
export default function DatasetsPage() {
  const { t, i18n } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  // A row is drawn only where it is served in the page's language (decision 0044): no fallback to the other language, no missing-copy text.
  const served = (key: string, ns = "workbench") => i18n.getResource(lang, ns, key) !== undefined;
  const catalogue = useDatasets();
  const [params, setParams] = useSearchParams();
  const grid = {
    pathname: "/data/stations",
    search: new URLSearchParams({ lang: langFromSearch(useLocation().search) }).toString(),
  };
  const text = params.get("q") ?? "";
  const format: DatasetFormat = params.get("format") === "csv" ? "csv" : "parquet";
  const set = (key: string, value: string | null) => {
    const next = new URLSearchParams(params);
    if (value) next.set(key, value);
    else next.delete(key);
    setParams(next, { replace: true });
  };
  const [busy, setBusy] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  if (!served("Datasets, count")) return <Navigate to={grid} replace />;
  // The series download's row, drawn only where it is served.
  const preparing = i18n.exists("Series download, preparing", { ns: "workbench-controls", lng: lang })
    ? t("Series download, preparing", { ns: "workbench-controls" })
    : null;

  const words = (ds: Dataset) => {
    const k = copyKeys(ds);
    return served(k.title, k.ns) && served(k.summary, k.ns)
      ? { title: t(k.title, { ns: k.ns }), summary: t(k.summary, { ns: k.ns }) }
      : null;
  };
  const rows = (catalogue.data?.datasets ?? []).filter(
    (ds) => words(ds) !== null && fileOf(ds, format) !== undefined && served(GROUP_ROW[ds.group]),
  );
  const groups = groupsOf(rows);
  const found = rows.filter((ds) => matches(ds, text, words(ds)!.title, words(ds)!.summary));
  const chosen = groups.some((g) => g.group === params.get("group")) ? (params.get("group") as Dataset["group"]) : null;
  const shown = groups.filter((g) => chosen === null || g.group === chosen);
  const hits = (g: Dataset["group"]) => found.filter((ds) => ds.group === g);

  const download = async (ds: Dataset) => {
    // The pressed button stays focusable while its file is made (aria-disabled, not disabled, which would drop focus to the page: WCAG 2.2 SC 2.4.3).
    if (busy !== null) return;
    setBusy(ds.id);
    setFailed(false);
    try {
      const file = await gridData.getDatasetFile(ds.id, format);
      downloadBlob(file.filename, file.blob);
    } catch {
      setFailed(true);
    } finally {
      setBusy(null);
    }
  };

  const facts = (ds: Dataset) => {
    const file = fileOf(ds, format)!;
    const period =
      ds.period.fiscalYear != null
        ? t("Datasets, period, fiscal year", { year: ds.period.fiscalYear })
        : ds.period.asOf
          ? t("Datasets, period, as of", { date: longDate(ds.period.asOf, lang) })
          : "";
    const button = t(ds.period.fiscalYear != null ? "Datasets, download, whole year" : "Datasets, download, all rows");
    const named = {
      dataset: words(ds)!.title,
      format: FORMATS.find((f) => f.id === format)!.label,
      size: sizeLabel(file.bytes, lang),
    };
    return {
      unit: ds.unit ?? "—",
      grain: t(GRAIN_ROW[ds.grain]),
      period,
      areas: t("Datasets, areas", { n: ds.areas }),
      size: sizeLabel(file.bytes, lang),
      zip: file.packaging === "zip",
      button,
      // The phone's icon-only button.
      name: t("Datasets, download, name", named),
      // The table's button shows its words: its name starts with them (WCAG 2.2 SC 2.5.3, label in name).
      labelled: t("Datasets, download, name, labelled", { ...named, label: button }),
    };
  };

  const chip = (id: string, label: string, count: number, on: boolean, value: string | null) => (
    <button
      key={id}
      type="button"
      aria-pressed={on}
      onClick={() => set("group", value)}
      className={cn(
        "inline-flex min-h-11 items-center gap-1.5 whitespace-nowrap rounded-full border px-3 text-sm",
        on ? "border-ink bg-surface-2 font-medium" : "border-line",
        count === 0 && !on && "text-mute",
      )}
      data-testid={`datasets-chip-${id}`}
    >
      {label}
      <span className="font-mono text-xs text-mute">{count}</span>
    </button>
  );

  const button = (ds: Dataset, phone: boolean) => {
    const f = facts(ds);
    const working = busy === ds.id;
    return (
      <button
        type="button"
        onClick={() => void download(ds)}
        disabled={busy !== null && !working}
        aria-disabled={working || undefined}
        aria-label={phone ? f.name : f.labelled}
        className={cn(
          "inline-flex min-h-11 items-center justify-center gap-1.5 whitespace-nowrap rounded-md border border-line text-sm font-medium hover:border-ink disabled:opacity-60 aria-disabled:opacity-60",
          phone ? "min-w-11 text-accent" : "px-3",
        )}
        data-testid={`dataset-download-${phone ? "list-" : ""}${ds.id}`}
      >
        <Download aria-hidden className={cn("h-4 w-4", working && "animate-pulse")} />
        {!phone && <span>{f.button}</span>}
      </button>
    );
  };

  return (
    <div className="flex min-h-0 flex-1 flex-col">
      <DataTabs />
      <div
        {...dataPanel("download")}
        className="flex min-h-0 flex-1 flex-col gap-3 overflow-auto p-4 md:p-6"
        data-testid="datasets-page"
      >
        <div className="flex flex-wrap items-baseline gap-x-3">
          <h2 className="text-xl font-semibold">{t("Navigation, data")}</h2>
          {catalogue.data && rows.length > 0 && (
            <p className="text-xs text-mute" data-testid="datasets-count">
              {t("Datasets, count", { n: rows.length })}
            </p>
          )}
        </div>
        {catalogue.isError || (catalogue.data && rows.length === 0) ? (
          <p className="text-sm" role="status" data-testid="datasets-unavailable">
            {t("Datasets, unavailable")}{" "}
            {served("Shell, navigation, register", "shell") && (
              <Link
                to={grid}
                className="inline-flex min-h-11 items-center text-accent-text underline md:min-h-0"
                data-testid="datasets-to-grid"
              >
                {t("Shell, navigation, register", { ns: "shell" })}
              </Link>
            )}
          </p>
        ) : catalogue.data ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <label className="relative w-full md:w-96">
                <Search
                  aria-hidden
                  className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-mute"
                />
                <input
                  type="search"
                  className="min-h-11 w-full rounded-md border border-line bg-surface pl-9 pr-3 text-sm"
                  placeholder={t("Datasets, search")}
                  aria-label={t("Datasets, search")}
                  value={text}
                  onChange={(e) => set("q", e.target.value || null)}
                  data-testid="datasets-search"
                />
              </label>
              <div className="flex flex-wrap gap-2" data-testid="datasets-chips">
                {chip("all", t("Datasets, group, all"), found.length, chosen === null, null)}
                {groups.map((g) =>
                  chip(g.group, t(GROUP_ROW[g.group]), hits(g.group).length, chosen === g.group, g.group),
                )}
              </div>
              <div className="flex items-center gap-2 md:ml-auto" role="group" aria-label={t("Datasets, format")}>
                <span className="text-xs text-mute">{t("Datasets, format")}</span>
                <div className="inline-flex rounded-md border border-line">
                  {FORMATS.map((f) => (
                    <button
                      key={f.id}
                      type="button"
                      aria-pressed={format === f.id}
                      onClick={() => set("format", f.id === "parquet" ? null : f.id)}
                      className={cn(
                        "min-h-11 px-3 text-sm",
                        format === f.id ? "bg-surface-2 font-medium" : "text-mute",
                      )}
                      data-testid={`datasets-format-${f.id}`}
                    >
                      {f.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>
            {/* A download's state line, in the DOM from the first render so a screen reader announces its text (WCAG 4.1.3), as the other downloads do. */}
            <div role="status" aria-live="polite" className="text-sm" data-testid="datasets-download-state">
              {busy !== null && preparing}
              {failed && <span data-testid="datasets-download-failed">{t("Datasets, download, failed")}</span>}
            </div>
            {/* The status line is in the DOM from the first render (out of the flow while empty), so a screen reader announces the change of its text (WCAG 4.1.3). */}
            <div className={cn("text-xs text-mute", !text.trim() && "sr-only")}>
              <p role="status" aria-live="polite" className="inline" data-testid="datasets-result">
                {!text.trim()
                  ? ""
                  : found.length === 0
                    ? t("Datasets, no match", { text: text.trim() })
                    : t("Datasets, result", { shown: found.length, total: rows.length })}
              </p>
              {text.trim() && (
                <>
                  {" "}
                  <button
                    type="button"
                    className="min-h-11 text-accent-text underline md:min-h-0"
                    onClick={() => set("q", null)}
                    data-testid="datasets-clear"
                  >
                    {t("Datasets, clear search")}
                  </button>
                </>
              )}
            </div>

            {/* Tablet and desktop: the table. */}
            <table className="hidden w-full border-collapse text-sm md:table" data-testid="datasets-table">
              <thead>
                <tr className="border-b border-line text-left text-xs text-mute">
                  <th className="py-2 pl-2 pr-3 font-normal">{t("Datasets, column, dataset")}</th>
                  <th className="whitespace-nowrap px-3 py-2 font-normal">{t("Datasets, column, unit")}</th>
                  <th className="whitespace-nowrap px-3 py-2 font-normal">{t("Datasets, column, grain")}</th>
                  <th className="whitespace-nowrap px-3 py-2 font-normal">{t("Datasets, column, period")}</th>
                  <th className="whitespace-nowrap px-3 py-2 font-normal">{t("Datasets, column, areas")}</th>
                  <th className="whitespace-nowrap px-3 py-2 text-right font-normal">{t("Datasets, column, size")}</th>
                  <th className="whitespace-nowrap px-3 py-2 text-right font-normal">
                    {t("Datasets, column, download")}
                  </th>
                </tr>
              </thead>
              {shown.map((g) => {
                const mine = hits(g.group);
                return (
                  <tbody key={g.group} data-testid={`datasets-group-${g.group}`}>
                    <tr className="border-b border-line">
                      <th colSpan={7} scope="rowgroup" className="py-2 pl-2 text-left text-xs font-normal text-mute">
                        <span className="font-semibold text-ink">{t(GROUP_ROW[g.group])}</span>{" "}
                        <span className="font-mono">
                          {text.trim() ? `${mine.length} / ${g.rows.length}` : g.rows.length}
                        </span>
                        {served(`${GROUP_ROW[g.group]}, line`) && <> · {t(`${GROUP_ROW[g.group]}, line`)}</>}
                      </th>
                    </tr>
                    {mine.map((ds) => {
                      const w = words(ds)!;
                      const f = facts(ds);
                      return (
                        <tr
                          key={ds.id}
                          className="border-b border-line hover:bg-ink/[0.06]"
                          data-testid={`dataset-row-${ds.id}`}
                        >
                          <td className="py-2 pl-2 pr-3">
                            <div className="font-medium" data-testid="dataset-title">
                              <Marked text={w.title} words={text} />
                            </div>
                            <div className="text-xs text-mute">
                              <Marked text={w.summary} words={text} />
                            </div>
                          </td>
                          <td className="whitespace-nowrap px-3 py-2 text-mute">{f.unit}</td>
                          <td className="whitespace-nowrap px-3 py-2">{f.grain}</td>
                          <td className="whitespace-nowrap px-3 py-2">{f.period}</td>
                          <td className="whitespace-nowrap px-3 py-2">{f.areas}</td>
                          <td
                            className="whitespace-nowrap px-3 py-2 text-right font-mono text-xs"
                            data-testid="dataset-size"
                          >
                            {f.size}
                            {f.zip && <div className="font-sans text-mute">{t("Datasets, packaging, zip")}</div>}
                          </td>
                          <td className="py-2 pl-3 pr-2 text-right">{button(ds, false)}</td>
                        </tr>
                      );
                    })}
                  </tbody>
                );
              })}
            </table>

            {/* A phone: the same rows as a list, one download button each. */}
            <div className="md:hidden" data-testid="datasets-list">
              {shown.map((g) => {
                const mine = hits(g.group);
                return (
                  <section key={g.group} data-testid={`datasets-list-group-${g.group}`}>
                    <h3 className="border-b border-line py-2 text-sm font-semibold">
                      {t(GROUP_ROW[g.group])}{" "}
                      <span className="font-mono text-xs font-normal text-mute">
                        {text.trim() ? `${mine.length} / ${g.rows.length}` : g.rows.length}
                      </span>
                    </h3>
                    <ul>
                      {mine.map((ds) => {
                        const w = words(ds)!;
                        const f = facts(ds);
                        return (
                          <li
                            key={ds.id}
                            className="flex items-center gap-3 border-b border-line py-2"
                            data-testid={`dataset-item-${ds.id}`}
                          >
                            <div className="min-w-0 flex-1">
                              <div className="font-medium">
                                <Marked text={w.title} words={text} />
                              </div>
                              <div className="text-xs text-mute">
                                {[ds.unit, f.grain, f.period, f.size, ...(f.zip ? [t("Datasets, packaging, zip")] : [])]
                                  .filter(Boolean)
                                  .join(" · ")}
                              </div>
                              {f.zip && (
                                <div className="text-xs" data-testid={`dataset-phone-zip-${ds.id}`}>
                                  {t("Datasets, packaging, zip, phone")}
                                </div>
                              )}
                            </div>
                            {!f.zip && button(ds, true)}
                          </li>
                        );
                      })}
                    </ul>
                  </section>
                );
              })}
            </div>
          </>
        ) : (
          // The list has not arrived yet: the shared loading pattern, a busy status region with the loading words for a screen reader, never an empty area (WCAG 2.2 SC 4.1.3).
          <PanelSkeleton lines={6} />
        )}
      </div>
    </div>
  );
}
