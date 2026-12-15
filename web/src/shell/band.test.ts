import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { currentBand, DESKTOP_FROM, DESKTOP_QUERY, isShortWindow, TABLET_FROM, TABLET_QUERY } from "./band";

// The frame's bands have no gap: the classes and the code decide by the same media queries, and each max form is the exact complement of its min form, so a CSS width between two
// whole pixels (a 125% display) is in one band, the same one for the page's styles and for the code.

/** A window whose CSS width is `width`, which may be fractional: a `(min-width: N px)` query holds from N up, as a browser evaluates it. */
const windowAt = (width: number) => ({
  innerWidth: Math.round(width),
  matchMedia: (q: string) => {
    const m = /^\(min-width: (\d+)px\)$/.exec(q);
    if (!m) throw new Error(`an unexpected query: ${q}`);
    return { matches: width >= Number(m[1]) };
  },
});

afterEach(() => vi.unstubAllGlobals());

describe("the frame's bands", () => {
  it("the Tailwind screens are the band's edges: `sm` the tablet's, `desk` the desktop's", () => {
    const theme = readFileSync(join(__dirname, "../styles/index.css"), "utf8");
    expect(theme).toContain(`--breakpoint-sm: ${TABLET_FROM}px;`);
    expect(theme).toContain(`--breakpoint-desk: ${DESKTOP_FROM}px;`);
    expect(TABLET_QUERY).toBe(`(min-width: ${TABLET_FROM}px)`);
    expect(DESKTOP_QUERY).toBe(`(min-width: ${DESKTOP_FROM}px)`);
  });

  for (const [width, band] of [
    [639, "phone"],
    [639.2, "phone"],
    [639.8, "phone"],
    [640, "tablet"],
    [1099, "tablet"],
    [1099.2, "tablet"],
    [1099.8, "tablet"],
    [1100, "desktop"],
  ] as const)
    it(`a CSS width of ${width} px is the ${band}, whatever innerWidth rounds it to`, () => {
      vi.stubGlobal("window", windowAt(width));
      expect(currentBand()).toBe(band);
    });

  it("a short window is decided by the band, not by a width", () => {
    expect(isShortWindow("tablet", 700)).toBe(true);
    expect(isShortWindow("desktop", 700)).toBe(false);
    expect(isShortWindow("phone", 700)).toBe(false);
    expect(isShortWindow("desktop", 559)).toBe(true);
  });

  // An arbitrary max-width variant, `max-[1099px]:`, is written as `(max-width: 1099px)`, which leaves the widths between 1099 and 1100 in neither band; a screen's max form does not.
  it("no source uses an arbitrary max-width variant", () => {
    const sources = (dir: string): string[] =>
      readdirSync(dir).flatMap((f) => {
        const p = join(dir, f);
        if (statSync(p).isDirectory()) return sources(p);
        return /\.(tsx?|css)$/.test(f) && !/\.test\./.test(f) ? [p] : [];
      });
    const files = sources(join(__dirname, ".."));
    expect(files.length).toBeGreaterThan(50);
    for (const f of files) {
      const text = readFileSync(f, "utf8");
      expect(text, `${f} uses max-[Npx]:`).not.toMatch(/max-\[\d+(\.\d+)?px\]:/);
      expect(text, `${f} uses a raw max-width media query`).not.toMatch(/\(max-width:\s*\d/);
    }
  });
});
