import { renderToStaticMarkup } from "react-dom/server";
import { I18nextProvider } from "react-i18next";
import { describe, expect, it } from "vitest";
import { SERVED_COPY } from "@/data/strings.served";
import type { Copy, RegisterSource } from "@/data/types";
import { createI18n } from "@/i18n";
import { SourcesPage } from "./SourcesPage";

const ROW = "Documentation, sources and terms, notices link";
const withRow: Copy = {
  ...SERVED_COPY,
  workbench: {
    ...SERVED_COPY["workbench"]!,
    en: { ...SERVED_COPY["workbench"]!.en, [ROW]: "Licences of the open-source software in these pages" },
  },
};
// Missing in both languages: a row missing in one takes the other's text.
const without: Copy = {
  ...SERVED_COPY,
  workbench: {
    en: Object.fromEntries(Object.entries(SERVED_COPY["workbench"]!.en).filter(([k]) => k !== ROW)),
    ja: Object.fromEntries(Object.entries(SERVED_COPY["workbench"]!.ja).filter(([k]) => k !== ROW)),
  },
};
const render = (c: Copy) =>
  renderToStaticMarkup(
    <I18nextProvider i18n={createI18n(c, {}, "en")}>
      <SourcesPage rows={[]} lang="en" />
    </I18nextProvider>,
  );

describe("the Sources and terms tab's notices link", () => {
  it("is a plain link to THIRD_PARTY_NOTICES.txt in the same tab, in the row's words", () => {
    const html = render(withRow);
    expect(html).toContain('href="/THIRD_PARTY_NOTICES.txt"');
    expect(html).toContain("Licences of the open-source software in these pages");
    expect(html).not.toContain("target=");
  });
  it("is not drawn without its row", () => {
    expect(render(without)).not.toContain("THIRD_PARTY_NOTICES");
  });
});

// The terms cells (docs/product/copy/shell.md, "grid-0.5.1: long terms cells"). The render here is the server's, before the page measures a cell, so it holds the clamp and
// no control yet; the control is drawn only once the page finds the text runs past three lines.
const TERMS = "Long terms, invented for the test.";
const side = {
  source: "Source A",
  links: [],
  publisher: "Publisher A",
  provides: "Values",
  terms: TERMS,
  dateRead: "2026-01-01",
};
const SOURCE: RegisterSource = { key: "A", group: "utility", pageUrl: null, termsUrl: null, en: side, ja: side };
const CONTROLS = ["Sources, terms, more", "Sources, terms, less"];
const only = (rows: Record<string, string>, keep: (k: string) => boolean) =>
  Object.fromEntries(Object.entries(rows).filter(([k]) => keep(k)));
// Missing in both languages: a row missing in one takes the other's text.
const shellWith = (keep: (k: string) => boolean): Copy => ({
  ...SERVED_COPY,
  shell: {
    en: only({ ...SERVED_COPY["shell"]!.en, [CONTROLS[0]!]: "More", [CONTROLS[1]!]: "Less" }, keep),
    ja: only(SERVED_COPY["shell"]!.ja, keep),
  },
});
const renderTerms = (c: Copy) =>
  renderToStaticMarkup(
    <I18nextProvider i18n={createI18n(c, {}, "en")}>
      <SourcesPage rows={[SOURCE]} lang="en" />
    </I18nextProvider>,
  );

describe("a terms cell of the Sources and terms tab", () => {
  it("shows at most three lines with both control rows, in the table and on the card", () => {
    const html = renderTerms(shellWith(() => true));
    expect(html.match(/class="line-clamp-3"[^>]*data-testid="sources-terms"/g)).toHaveLength(2);
    expect(html).toContain('id="sources-terms-A"');
    expect(html).toContain('id="sources-terms-card-A"');
    expect(html).toContain(TERMS);
    expect(html).not.toContain("sources-terms-toggle");
  });
  it("shows its full text, unclamped, when either control row is missing", () => {
    for (const gone of CONTROLS) {
      const html = renderTerms(shellWith((k) => k !== gone));
      expect(html).toContain(TERMS);
      expect(html).not.toContain("line-clamp-3");
      expect(html).not.toContain('data-testid="sources-terms"');
    }
  });
});
