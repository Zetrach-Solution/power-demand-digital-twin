import { describe, expect, it } from "vitest";
import { nameLang } from "./nameLang";

// The samples are built from code points: the language rule keeps Japanese characters out of the source (tests/unit/test_english_only_markers.py).
const s = (...cps: number[]) => String.fromCodePoint(...cps);
const KANJI = s(0x65b0, 0x5bbf); // Shinjuku
const HIRAGANA = s(0x3057, 0x3093, 0x3058, 0x3085, 0x304f); // shinjuku
const KATAKANA = s(0x30b7, 0x30f3, 0x30b8, 0x30e5, 0x30af); // shinjuku
const FULL_WIDTH_DIGITS = s(0xff11, 0xff12, 0xff13); // 123

describe("the language of a name", () => {
  it.each([
    ["kanji", KANJI, "ja"],
    ["hiragana", HIRAGANA, "ja"],
    ["katakana", KATAKANA, "ja"],
    ["Latin and kanji", `Substation ${KANJI}`, "ja"],
    ["Latin only", "Substation A-01", undefined],
    ["the empty string", "", undefined],
    ["full-width digits only", FULL_WIDTH_DIGITS, undefined],
  ])("%s", (_case, text, lang) => {
    expect(nameLang(text)).toBe(lang);
  });
});
