import i18next, { type i18n } from "i18next";
import { initReactI18next } from "react-i18next";
import type { Copy, Lang } from "@/data/types";
import { resolveKn } from "./kn";

export const LANGS: Lang[] = ["ja", "en"];
export const DEFAULT_LANG: Lang = "ja";

/** Language from the URL: ?lang= wins, and the default is Japanese. */
export function langFromSearch(search: string): Lang {
  const v = new URLSearchParams(search).get("lang");
  return v === "en" || v === "ja" ? v : DEFAULT_LANG;
}

/**
 * Namespaces are the copy files' stems; a key is a copy row's key, kept as written (commas, spaces and colons included),
 * so separators are off. {name} placeholders interpolate; {kn:path} figures are resolved once, here, from the key numbers. {fy} is the served fiscal year (`fiscalYear`), resolved once
 * here as every row's default value: a row that states the served year reads it, and a call that names another year (the selector's option) passes its own `fy`.
 * A row missing in the page's language takes the other language's text, and only a row missing in both shows a visible placeholder, so no element loses its words.
 */
export function createI18n(copy: Copy, keyNumbers: unknown, lang: Lang, fiscalYear?: number): i18n {
  const resources: Record<string, Record<string, Record<string, string>>> = { en: {}, ja: {} };
  for (const [stem, byLang] of Object.entries(copy)) {
    for (const l of LANGS) {
      resources[l]![stem] = Object.fromEntries(
        Object.entries(byLang[l] ?? {}).map(([k, text]) => [
          k,
          resolveKn(text, keyNumbers, l === "ja" ? "ja-JP" : "en-GB"),
        ]),
      );
    }
  }
  const instance = i18next.createInstance();
  void instance.use(initReactI18next).init({
    resources,
    lng: lang,
    fallbackLng: { en: ["ja"], ja: ["en"], default: ["en"] },
    ns: Object.keys(copy),
    defaultNS: Object.keys(copy)[0] ?? "shell",
    keySeparator: false,
    nsSeparator: false,
    interpolation: {
      prefix: "{",
      suffix: "}",
      escapeValue: false,
      ...(fiscalYear === undefined ? {} : { defaultVariables: { fy: fiscalYear } }),
    },
    returnNull: false,
    saveMissing: false,
    parseMissingKeyHandler: (key) => `[missing copy: ${key}]`,
    initAsync: false,
  });
  return instance;
}
