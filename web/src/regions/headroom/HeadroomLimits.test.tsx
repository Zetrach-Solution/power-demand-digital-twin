import type { ComponentType } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { I18nextProvider } from "react-i18next";
import { describe, expect, it, vi } from "vitest";
import { SERVED_COPY } from "@/data/strings.served";
import { createI18n } from "@/i18n";
import { HeadroomLimits } from "./HeadroomLimits";

// No build: the limits show the claim's text, not the caveat with the build's date.
vi.mock("@/data/hooks", () => ({ useBuild: () => ({ data: undefined }) }));

// The reproducer runs before the component takes the prop: the cast keeps the typecheck green until then.
const Limits = HeadroomLimits as unknown as ComponentType<{ claimId: string }>;

const TEST_CLAIM = "headroom-test-claim";
const COPY = {
  ...SERVED_COPY,
  claims: {
    en: { ...SERVED_COPY.claims?.en, [`${TEST_CLAIM}.text`]: "The test claim's text." },
    ja: { ...SERVED_COPY.claims?.ja, [`${TEST_CLAIM}.text`]: "試験用の主張の本文。" }, // cjk-ok: ja-ui
  },
};

const escape = (s: string) =>
  s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");

const render = (claimId: string, lang: "en" | "ja") => {
  const i18n = createI18n(COPY, {}, lang);
  const html = renderToStaticMarkup(
    <I18nextProvider i18n={i18n}>
      <Limits claimId={claimId} />
    </I18nextProvider>,
  );
  const t = i18n.getFixedT(lang, "claims");
  // The markup escapes the text as React does, so an apostrophe in the copy is compared as the page writes it.
  const text = (key: string) => escape(t(key));
  return { html, text };
};

describe("the headroom limits", () => {
  it.fails.each(["en", "ja"] as const)("cite the claim the served map names, in %s", (lang) => {
    const { html, text } = render(TEST_CLAIM, lang);
    expect(html).toContain(text(`${TEST_CLAIM}.text`));
    expect(html).not.toContain(text("headroom-indicative.text"));
  });
});
