import { useLayoutEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { ExternalLink } from "@/components/ExternalLink";
import type { Lang, RegisterSource } from "@/data/types";

/** The cells' headings come from one served row, its five names joined by a dot (the PM's "Sources, columns"). */
const splitColumns = (row: string) => row.split(/\s*[·\u30fb]\s*/).filter(Boolean);

/**
 * The Sources and terms tab (docs/product/copy/register-sources.md): every source the register's values rest on, public or not, in the file's order, in the page's language. The rows
 * are the product manager's, placed as given: nothing is summarised, ranked or filled in here, and a source with no address shows its name and its own words, with no link. The
 * table's heading, column names and terms note are served rows; no row, no line.
 */
export function SourcesPage({ rows, lang }: { rows: RegisterSource[]; lang: Lang }) {
  const { t, i18n } = useTranslation("workbench");
  const has = (k: string, ns = "workbench") => i18n.exists(k, { ns });
  const columns = has("Sources, columns", "register")
    ? splitColumns(i18n.t("Sources, columns", { ns: "register" }))
    : [];
  const labelled = columns.length === 5;
  return (
    <div className="mx-auto w-full max-w-5xl space-y-3 overflow-auto p-4 md:p-6" data-testid="sources-page">
      {has("Documentation, sources and terms, heading") && (
        <h2 className="text-lg font-semibold">{t("Documentation, sources and terms, heading")}</h2>
      )}
      {has("Documentation, sources and terms, scope") && (
        <p className="text-sm text-mute" data-testid="sources-scope">
          {t("Documentation, sources and terms, scope")}
        </p>
      )}
      <div className="overflow-x-auto rounded-card border border-line max-md:hidden">
        <table className="w-full min-w-[56rem] border-collapse text-left text-sm" data-testid="sources-table">
          {labelled && (
            <thead className="bg-surface text-xs text-mute">
              <tr>
                {columns.map((c) => (
                  <th key={c} scope="col" className="px-3 py-2 font-medium">
                    {c}
                  </th>
                ))}
              </tr>
            </thead>
          )}
          <tbody>
            {rows.map((r) => {
              const x = r[lang];
              return (
                <tr key={r.key} className="border-t border-line align-top" data-testid="sources-row">
                  <td className="px-3 py-2">
                    <SourceLinks x={x} />
                  </td>
                  <td className="px-3 py-2">{x.publisher}</td>
                  <td className="px-3 py-2">{x.provides}</td>
                  <td className="px-3 py-2">
                    <TermsText text={x.terms} id={`sources-terms-${r.key}`} />
                  </td>
                  <td className="whitespace-nowrap px-3 py-2">{x.dateRead}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <ul className="space-y-2 md:hidden" data-testid="sources-cards">
        {rows.map((r) => {
          const x = r[lang];
          return (
            <li key={r.key} className="space-y-1 rounded-card border border-line p-3 text-sm" data-testid="sources-row">
              <div className="font-semibold">
                <SourceLinks x={x} />
              </div>
              <div className="text-xs text-mute">{x.publisher}</div>
              <div>{x.provides}</div>
              <div className="text-xs">
                <TermsText text={x.terms} id={`sources-terms-card-${r.key}`} />
              </div>
              <div className="text-xs text-mute">
                {labelled ? `${columns[4]}: ` : ""}
                {x.dateRead}
              </div>
            </li>
          );
        })}
      </ul>
      {has("Sources, terms note", "register") && (
        <p className="text-xs text-mute" data-testid="sources-terms-note">
          {i18n.t("Sources, terms note", { ns: "register" })}
        </p>
      )}
      {/* The licence text of each open-source package in these pages (the build writes the file beside the page). A plain link in the same tab, drawn only where its row is served. */}
      {has("Documentation, sources and terms, notices link") && (
        <p className="text-xs" data-testid="sources-notices">
          <a
            href={`${import.meta.env.BASE_URL}THIRD_PARTY_NOTICES.txt`}
            className="inline-flex min-h-11 items-center text-accent-text underline md:min-h-0"
          >
            {t("Documentation, sources and terms, notices link")}
          </a>
        </p>
      )}
    </div>
  );
}

/**
 * A terms cell (docs/product/copy/shell.md, "grid-0.5.1: long terms cells"): at most three lines, and a control under a text that runs longer, which opens the full text and
 * closes it again. Whether the text runs longer is measured in the page, so a cell that fits has no control; with either control row missing, the full text is shown.
 */
function TermsText({ text, id }: { text: string; id: string }) {
  const { t, i18n } = useTranslation("shell");
  const rows =
    i18n.exists("Sources, terms, more", { ns: "shell" }) && i18n.exists("Sources, terms, less", { ns: "shell" });
  const ref = useRef<HTMLDivElement>(null);
  const [open, setOpen] = useState(false);
  const [long, setLong] = useState(false);
  useLayoutEffect(() => {
    const el = ref.current;
    // While open the text is not clamped, so it cannot be measured against three lines: the control stays as it was.
    if (!el || !rows || open) return;
    const read = () => setLong(el.scrollHeight > el.clientHeight + 1);
    read();
    const watch = new ResizeObserver(read);
    watch.observe(el);
    return () => watch.disconnect();
  }, [rows, open, text]);
  if (!rows) return <>{text}</>;
  return (
    <>
      <div ref={ref} id={id} className={open ? undefined : "line-clamp-3"} data-testid="sources-terms">
        {text}
      </div>
      {long && (
        <button
          type="button"
          className="inline-flex min-h-11 items-center text-accent-text underline md:min-h-0"
          aria-expanded={open}
          aria-controls={id}
          onClick={() => setOpen((o) => !o)}
          data-testid="sources-terms-toggle"
        >
          {open ? t("Sources, terms, less") : t("Sources, terms, more")}
        </button>
      )}
    </>
  );
}

/** The Source cell: the source's name as a link to its page, and the other links after it; a source with no address is its name only. */
function SourceLinks({ x }: { x: RegisterSource["en"] }) {
  if (x.links.length === 0) return <span>{x.source}</span>;
  return (
    <span className="inline-flex flex-wrap items-baseline gap-x-2">
      {x.links.map((l, i) => (
        <span key={l.url} className="inline-flex items-baseline gap-x-2">
          {i > 0 && <span aria-hidden="true">·</span>}
          <ExternalLink
            href={l.url}
            className="inline-flex min-h-11 items-center text-accent-text underline md:min-h-0"
          >
            {l.label}
          </ExternalLink>
        </span>
      ))}
    </span>
  );
}
