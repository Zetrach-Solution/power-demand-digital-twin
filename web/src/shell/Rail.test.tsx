import { House, Map, Table2 } from "lucide-react";
import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";
import { Rail, type RailItem } from "./Rail";

const ITEMS: RailItem[] = [
  { path: "/", label: "Overview", icon: House, group: "work" },
  { path: "/map", label: "Map", icon: Map, group: "work" },
  { path: "/data", label: "Stations", icon: Table2, group: "lookup" },
];
const html = (at: string) =>
  renderToStaticMarkup(
    <MemoryRouter initialEntries={[at]}>
      <Rail items={ITEMS} label="Navigation" search="?lang=en" />
    </MemoryRouter>,
  );

describe("the rail", () => {
  it("draws the items in the order given, each with its label, and keeps the language in the link", () => {
    const h = html("/map");
    expect(h.indexOf("Overview")).toBeLessThan(h.indexOf(">Map<"));
    expect(h.indexOf(">Map<")).toBeLessThan(h.indexOf("Stations"));
    expect(h).toContain('href="/map?lang=en"');
    expect(h).toContain('aria-label="Navigation"');
  });

  it("marks only the active item with the bar", () => {
    const h = html("/map");
    expect(h.match(/data-testid="rail-active-bar"/g)).toHaveLength(1);
    expect(h.indexOf("rail-active-bar")).toBeGreaterThan(h.indexOf('data-testid="rail-/map"'));
    expect(h.indexOf("rail-active-bar")).toBeLessThan(h.indexOf('data-testid="rail-/data"'));
  });

  it("is active on the root only at the root, and a nested path keeps its section active", () => {
    expect(html("/map")).not.toContain(
      'aria-current="page"><span aria-hidden="true" data-testid="rail-active-bar"></span><svg',
    );
    expect(html("/").match(/aria-current="page"/g)).toHaveLength(1);
    expect(html("/data/download").match(/aria-current="page"/g)).toHaveLength(1);
  });

  it("on a phone moves the items marked for it into More, which is active while one of them is the page; from a tablet up they stay in the rail", () => {
    const items: RailItem[] = [ITEMS[0]!, ITEMS[1]!, { ...ITEMS[2]!, phoneMore: true }];
    const at = (path: string, more?: string) =>
      renderToStaticMarkup(
        <MemoryRouter initialEntries={[path]}>
          <Rail items={items} label="Navigation" search="?lang=en" more={more} />
        </MemoryRouter>,
      );
    const link = (h: string, id: string) => h.match(new RegExp(`<a[^>]*data-testid="rail-${id}"[^>]*>`))![0];
    const h = at("/", "More");
    // The marked item is still drawn, hidden on a phone only; More is drawn on a phone only.
    expect(link(h, "/data")).toContain("max-sm:hidden");
    expect(link(h, "/map")).not.toContain("max-sm:hidden");
    const button = h.match(/<button[^>]*data-testid="rail-more"[^>]*>/)![0];
    expect(button).toContain("sm:hidden");
    expect(button).toContain('aria-haspopup="dialog"');
    expect(button).not.toContain("data-active");
    expect(button).not.toContain("aria-current");
    expect(h).toContain(">More<");
    // While one of its entries is the page, More is active and the bar's current item (Designer, Zetrach-Solution/power-grid-dt-history#1542).
    const activeMore = at("/data", "More").match(/<button[^>]*data-testid="rail-more"[^>]*>/)![0];
    expect(activeMore).toContain('data-active="true"');
    expect(activeMore).toContain('aria-current="page"');
    // Without the row for More, every item stays in the bar.
    const plain = at("/");
    expect(plain).not.toContain("rail-more");
    expect(link(plain, "/data")).not.toContain("max-sm:hidden");
  });

  it("draws no item that is not in the list: a reserved slot is not drawn", () => {
    const h = html("/");
    for (const reserved of ["Scenario", "Siting", "3D", "Assistant"]) expect(h).not.toContain(reserved);
  });
});
