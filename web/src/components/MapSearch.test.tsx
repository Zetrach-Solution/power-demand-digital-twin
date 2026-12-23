import { renderToStaticMarkup } from "react-dom/server";
import { I18nextProvider } from "react-i18next";
import { describe, expect, it, vi } from "vitest";
import { SERVED_COPY } from "@/data/strings.served";
import type { Copy } from "@/data/types";
import { createI18n } from "@/i18n";
import { MapSearch } from "./MapSearch";

vi.mock("@/data/hooks", () => ({ useBundle: () => ({ data: undefined }) }));
vi.mock("@/shell/band", () => ({ useBand: () => "desktop" }));
vi.mock("@/state/toolbarBox", () => ({
  useToolbarBox: (select: (s: { bottom: number }) => unknown) => select({ bottom: 0 }),
}));

const html = (bar: boolean) =>
  renderToStaticMarkup(
    <I18nextProvider i18n={createI18n(SERVED_COPY as unknown as Copy, {}, "en")}>
      <MapSearch units={[]} onPick={() => undefined} stack={!bar} bar={bar} />
    </I18nextProvider>,
  );

// The no-match line is a polite status beside the listbox, in the DOM and empty from the first paint, so its later text is announced (WCAG 2.2 SC 4.1.3, 1.3.1).
describe("the map search's status", () => {
  for (const bar of [true, false])
    it(`is rendered empty on the first paint, outside the listbox: ${bar ? "top bar" : "on the map"}`, () => {
      const h = html(bar);
      const listbox = h.match(/<ul[^>]*role="listbox"[^>]*>(.*?)<\/ul>/);
      expect(listbox, "the listbox").not.toBeNull();
      expect(listbox![1]).toBe("");
      const status = h.match(/<div role="status" aria-live="polite"[^>]*>(.*?)<\/div>/);
      expect(status, "the status element").not.toBeNull();
      expect(status![1]).toBe("");
      expect(h.indexOf('role="status"')).toBeGreaterThan(h.indexOf("</ul>"));
      expect(h).not.toContain("map-search-none");
    });
});
