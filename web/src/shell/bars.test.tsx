import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderToStaticMarkup } from "react-dom/server";
import { I18nextProvider } from "react-i18next";
import { MemoryRouter } from "react-router-dom";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { SERVED_COPY } from "@/data/strings.served";
import type { Copy } from "@/data/types";
import { createI18n } from "@/i18n";
import { HeadroomStrip, useHeadroomStrip } from "@/regions/headroom/HeadroomStrip";
import { ControlTopBar } from "./ControlChrome";
import { StatusBar } from "./StatusBar";

// The data module reads the address at load; the test runs without a window.
const grid = vi.hoisted(() => {
  (globalThis as { window?: unknown }).window = { location: { search: "", origin: "http://localhost" } };
  // The grid store, as a server render sees it: the areas chosen and the direction.
  return { areas: [] as string[], direction: "reverse", focus: null as string | null, setDirection: () => {} };
});
vi.mock("@/state/store", () => ({
  useGrid: (select?: (s: typeof grid) => unknown) => (select ? select(grid) : grid),
}));

// The headroom strip and the status bar of the Control frame: each drawn only where its rows are served; the strip names no count and draws no sum.
const ROWS = {
  "Top bar, path, root": "Japan",
  "Scope bar, cell, headroom": "Indicative headroom",
  "Scope bar, headroom count": "{n} of {m} substations with a value",
  "Scope bar, headroom count_one": "{n} of {m} substation with a value",
  "Footer, method link": "How the estimates are made",
};
const ASOF = { "Finding, as of": "Estimate built {date}" };
const copyWith = (rows: Record<string, string>, drop: string[] = []): Copy => {
  const keep = (o: Record<string, string>) => Object.fromEntries(Object.entries(o).filter(([k]) => !drop.includes(k)));
  return {
    ...SERVED_COPY,
    // A dropped row is dropped in both languages: a row missing in one takes the other's text.
    workbench: { en: keep({ ...SERVED_COPY["workbench"]!.en, ...rows }), ja: keep(SERVED_COPY["workbench"]!.ja) },
    "workbench-controls": {
      en: keep({ ...SERVED_COPY["workbench-controls"]!.en, ...ASOF }),
      ja: keep(SERVED_COPY["workbench-controls"]!.ja),
    },
  } as Copy;
};

// Five units: two in area A (one without a value), two in area B (both with), one in area C.
const UNITS = [
  { key: "A/1", area: "A" },
  { key: "A/2", area: "A" },
  { key: "B/1", area: "B" },
  { key: "B/2", area: "B" },
  { key: "C/1", area: "C" },
];
const bundle = {
  audience: "member",
  headroomKinds: ["reverse", "load"],
  units: UNITS,
  areaNames: { A: { en: "Area A", ja: "A" }, B: { en: "Area B", ja: "B" }, C: { en: "Area C", ja: "C" } },
  opening: { asOf: "2026-04-01T00:00:00Z" },
};
const map = {
  kind: "reverse",
  values: Float32Array.from([5, Number.NaN, 7, 9, 3]),
  scale: 12,
  counts: { units: 5, withValue: 4, withoutValue: 1, byReason: {} },
  reasons: [null, "no-capacity", null, null, null],
};
const loadMap = {
  ...map,
  kind: "load",
  values: Float32Array.from([2, 4, Number.NaN, 1, 1]),
  reasons: [null, null, "no-published-flow", null, null],
};

const render = (copy: Copy, node: React.ReactElement, kn: unknown = { stations: { headline: 5968 } }) => {
  const qc = new QueryClient();
  qc.setQueryData(["bundle"], bundle);
  qc.setQueryData(["headroom-map", "reverse"], map);
  qc.setQueryData(["headroom-map", "load"], loadMap);
  return renderToStaticMarkup(
    <QueryClientProvider client={qc}>
      <I18nextProvider i18n={createI18n(copy, kn, "en")}>
        <MemoryRouter>{node}</MemoryRouter>
      </I18nextProvider>
    </QueryClientProvider>,
  );
};
const Gate = () => (useHeadroomStrip() ? <span data-testid="open" /> : <span data-testid="closed" />);

beforeEach(() => {
  grid.focus = null;
});

describe("the headroom strip", () => {
  it("is open where a side is served", () => {
    expect(render(copyWith(ROWS), <Gate />)).toContain('data-testid="open"');
  });
  it("draws one cell for each side served, empty with a hint until a substation is selected, and names no count", () => {
    const html = render(copyWith(ROWS), <HeadroomStrip />);
    expect(html).toContain('data-testid="strip-cell-reverse"');
    expect(html).toContain('data-testid="strip-cell-load"');
    expect(html.match(/—/g)?.length).toBe(2);
    expect(html).toContain('data-testid="strip-hint"');
    expect(html).not.toMatch(/with a value|of 5|Japan/);
    expect(html).not.toContain("MW");
  });
  it("shows the selected substation's own MW with its label, and the short reason where it has none", () => {
    grid.focus = "A/1";
    const own = render(copyWith(ROWS), <HeadroomStrip />);
    expect(own).toContain("Added generation, this substation");
    expect(own).toMatch(/>5(.0)?</);
    expect(own).toContain("MW");
    expect(own).not.toContain('data-testid="strip-hint"');
    grid.focus = "A/2";
    const none = render(copyWith(ROWS), <HeadroomStrip />);
    expect(none).toContain("No operating capacity");
    expect(none).toContain('class="sr-only"');
  });
  it("carries the caveat's link whether or not a substation is selected, and the line behind an info button where narrow", () => {
    for (const focus of [null, "A/1"]) {
      grid.focus = focus;
      const html = render(copyWith(ROWS), <HeadroomStrip />);
      expect(html).toContain('data-testid="strip-caveat-link"');
      expect(html).toContain('data-testid="strip-caveat-line"');
      expect(html).toContain('data-testid="strip-caveat-info');
    }
  });
});

describe("the status bar", () => {
  it("stands on its own row: the claim is drawn without the info button or the Method link, each of which needs only its own rows", () => {
    expect(render(copyWith(ROWS), <StatusBar search="" />)).toContain('data-testid="status-bar"');
    expect(render(copyWith(ROWS, ["Status bar, claim"]), <StatusBar search="" />)).toBe("");
    for (const row of ["Status bar, claim, about", "Status bar, claim, detail"]) {
      const html = render(copyWith(ROWS, [row]), <StatusBar search="" />);
      expect(html, row).toContain("Estimates · hourly values are not validated");
      expect(html, row).not.toContain("About the estimates");
      expect(html, row).toContain("/docs/method");
    }
    const noLink = render(copyWith(ROWS, ["Footer, method link"]), <StatusBar search="" />);
    expect(noLink).toContain("Estimates · hourly values are not validated");
    expect(noLink).not.toContain("/docs/method");
  });
  it("says the claim once and names the info button that opens its explanation", () => {
    const html = render(copyWith(ROWS), <StatusBar search="" />);
    expect(html.split("Estimates · hourly values are not validated").length - 1).toBe(1);
    expect(html).toContain('aria-label="About the estimates"');
    // The explanation opens on a tap, so it is not in the closed markup.
    expect(html).not.toContain("this project&#x27;s estimates from public data");
  });
  it("carries no count, no build date and no screening line", () => {
    const html = render(copyWith(ROWS), <StatusBar search="" />);
    expect(html).not.toContain("Estimates for");
    expect(html).not.toContain("Estimate built");
    expect(html).not.toContain("screening");
  });
  it("links the Method page", () => {
    expect(render(copyWith(ROWS), <StatusBar search="?lang=en" />)).toContain('href="/docs/method?lang=en"');
  });
});

describe("the top bar", () => {
  it("writes the page's one level-1 heading, its name, on a page and on a map page", () => {
    for (const map of [false, true]) {
      const html = render(copyWith(ROWS), <ControlTopBar title="Scope bar, cell, headroom" map={map} />);
      const h1 = html.match(/<h1[^>]*>([^<]*)<\/h1>/g) ?? [];
      expect(h1, `map=${map}`).toHaveLength(1);
      expect(h1[0], `map=${map}`).toContain(">Indicative headroom</h1>");
    }
  });
});
