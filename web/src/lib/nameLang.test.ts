import { describe, expect, it } from "vitest";
import { nameLang } from "./nameLang";

// cjk-ok-begin: data (names as the register writes them)
describe("the language of a name", () => {
  it.each([
    ["kanji", "新宿変電所", "ja"],
    ["kana", "ひがしかわぐち", "ja"],
    ["katakana", "カワグチ", "ja"],
    ["Latin and kanji", "Substation 新宿", "ja"],
    ["Latin only", "Substation A-01", undefined],
    ["the empty string", "", undefined],
    ["full-width digits only", "１２３", undefined],
  ])("%s", (_case, text, lang) => {
    expect(nameLang(text)).toBe(lang);
  });
});
// cjk-ok-end
