/** Any character of a Japanese script: Han (kanji), Hiragana or Katakana. */
const JAPANESE = /[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}]/u;

/**
 * The language a name from the build is written in, for its `lang` attribute (WCAG 2.2 SC 3.1.2, Language of Parts): "ja" when it holds a Japanese script, otherwise nothing,
 * so a romanised or empty name is read in the page's language.
 */
export function nameLang(text: string): "ja" | undefined {
  return JAPANESE.test(text) ? "ja" : undefined;
}
