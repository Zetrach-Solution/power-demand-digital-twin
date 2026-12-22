import { describe, expect, it } from "vitest";
import { creditParts } from "./credit";

describe("the map credit", () => {
  it("turns a markdown link into a link part and keeps the rest as literal text", () => {
    // cjk-ok-begin: ja-ui (the Japanese credit the map shows)
    expect(creditParts("[地理院タイル](https://maps.gsi.go.jp/x)・境界 <b>")).toEqual([
      { text: "地理院タイル", href: "https://maps.gsi.go.jp/x" },
      { text: "・境界 <b>" },
    ]);
    // cjk-ok-end
  });
  it("keeps text on both sides of several links", () => {
    expect(creditParts("a [P](https://p.example) © [O](https://o.example) z")).toEqual([
      { text: "a " },
      { text: "P", href: "https://p.example" },
      { text: " © " },
      { text: "O", href: "https://o.example" },
      { text: " z" },
    ]);
  });
  it("leaves a link that is not https as plain text", () => {
    expect(creditParts("[x](javascript:alert(1))")).toEqual([{ text: "[x](javascript:alert(1))" }]);
    expect(creditParts("[x](http://example.org)")).toEqual([{ text: "[x](http://example.org)" }]);
  });
  it("has no parts for an empty row", () => {
    expect(creditParts("")).toEqual([]);
  });
});
