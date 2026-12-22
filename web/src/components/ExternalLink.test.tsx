import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { ExternalLink } from "./ExternalLink";

const html = (href: string) => renderToStaticMarkup(<ExternalLink href={href}>label</ExternalLink>);

describe("ExternalLink", () => {
  it.each(["https://example.org/a?b=c", "http://example.org/"])(
    "links %s in a new tab with no opener or referrer",
    (href) => {
      expect(html(href)).toBe(`<a href="${href}" target="_blank" rel="noopener noreferrer">label</a>`);
    },
  );
  it.each([
    "javascript:alert(1)",
    "JavaScript:alert(1)",
    " \tjavascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "vbscript:msgbox(1)",
    "/docs/sources",
    "docs/sources",
    "//example.org/a",
    "https://",
    "",
  ])("shows %j as its label only, with no anchor", (href) => {
    expect(html(href)).toBe("label");
  });
});
