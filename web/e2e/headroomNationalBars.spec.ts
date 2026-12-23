import type { Page } from "@playwright/test";
import { expect, test } from "./base";
import { show } from "./helpers";

// The Headroom tab's area bars (docs/design/spec-one-fact-one-place.md acceptance 7(b); WCAG 2.2 SC 1.4.11 and 1.3.1): each bar prints its count over its base beside it, so the share reads
// without hover, and the track's edge reaches 3:1 against the dock in both themes. At 1366 the dock is at its 280 px default; at 360 it is the phone's sheet, lifted to full.

/** WCAG relative luminance of a computed `rgb(...)` or `rgba(...)` colour. */
const luminance = (css: string) => {
  const [r, g, b] = css
    .match(/[\d.]+/g)!
    .slice(0, 3)
    .map(Number)
    .map((v) => v / 255)
    .map((c) => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4));
  return 0.2126 * r! + 0.7152 * g! + 0.0722 * b!;
};
const contrast = (a: string, b: string) => {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi! + 0.05) / (lo! + 0.05);
};

const open = async (page: Page, lang: "en" | "ja", width: number, theme: "light" | "dark") => {
  // The frame's theme is the member's choice, kept in the browser (web/src/shell/theme.ts); the system scheme is emulated to match it.
  await page.addInitScript((t) => localStorage.setItem("pgdt.theme", t), theme);
  await page.emulateMedia({ colorScheme: theme });
  await page.setViewportSize({ width, height: 800 });
  await page.goto(`/map?layer=headroom&lang=${lang}`);
  await expect(page.getByTestId("map-region")).toBeVisible();
  await show(page, "display");
  await expect(page.getByTestId("headroom-bars")).toBeVisible();
};

for (const width of [1366, 360])
  for (const lang of ["en", "ja"] as const)
    test(`each area bar prints its count over its base, hidden from assistive technology, and the dock holds it at ${width}: ${lang}`, async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "desktop", "the width is set here");
      await open(page, lang, width, "dark");
      const rows = page.getByTestId("headroom-bars").locator("li");
      const n = await rows.count();
      expect(n).toBeGreaterThan(0);
      for (let i = 0; i < n; i++) {
        const figure = rows.nth(i).getByTestId("headroom-bar-figure");
        await expect(figure, `row ${i}`).toBeVisible();
        await expect(figure, `row ${i}`).toHaveAttribute("aria-hidden", "true");
        const text = (await figure.innerText()).trim();
        expect(text, `row ${i}`).toMatch(/^[\d,]+ \/ [\d,]+$/);
        // The two numbers are the bar's own: its name carries them ("{n} of {m}" in en, "{m} ... {n}" in ja).
        const [shownN, shownM] = text.split(" / ");
        const label = (await rows.nth(i).getByTestId("headroom-bar").getAttribute("aria-label"))!;
        const inLabel = label.match(/[\d,]+/g)!;
        expect(inLabel, `row ${i}: ${label}`).toContain(shownN);
        expect(inLabel, `row ${i}: ${label}`).toContain(shownM);
        expect(lang === "en" ? `${inLabel[0]} / ${inLabel[1]}` : `${inLabel[1]} / ${inLabel[0]}`).toBe(text);
      }
      const fit = await page.getByTestId("dock-inspector").evaluate((dock) => {
        const d = dock.getBoundingClientRect();
        const over: string[] = [];
        for (const el of Array.from(dock.querySelectorAll("*"))) {
          const r = el.getBoundingClientRect();
          if (r.width > 0 && (r.right > d.right + 1 || r.left < d.left - 1))
            over.push(`${el.tagName} ${el.getAttribute("data-testid") ?? ""} ${Math.round(r.right - d.right)}`);
        }
        // No figure or area name is cut: each shows all of its text.
        const cut = Array.from(dock.querySelectorAll<HTMLElement>("[data-testid=headroom-bars] li > span:not([role])"))
          .filter((s) => s.scrollWidth > s.clientWidth + 1)
          .map((s) => s.textContent);
        return { width: Math.round(d.width), over, cut };
      });
      if (width === 1366) expect(fit.width).toBe(280);
      expect(fit.over).toEqual([]);
      expect(fit.cut).toEqual([]);
    });

for (const theme of ["light", "dark"] as const)
  test(`the bar's track has an edge of at least 3:1 against the dock: ${theme}`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "the width is set here");
    await open(page, "en", 1366, theme);
    const { edge, ground, widthPx } = await page
      .getByTestId("headroom-bar")
      .first()
      .evaluate((bar) => {
        const s = getComputedStyle(bar);
        let el: Element | null = bar;
        // The ground is the first ancestor that paints a background: the dock's surface.
        let bg = "rgba(0, 0, 0, 0)";
        while (el && /rgba\(0, 0, 0, 0\)|transparent/.test(bg)) {
          el = el.parentElement;
          if (el) bg = getComputedStyle(el).backgroundColor;
        }
        return { edge: s.borderTopColor, ground: bg, widthPx: parseFloat(s.borderTopWidth) };
      });
    expect(widthPx).toBeGreaterThanOrEqual(1);
    expect(contrast(edge, ground), `${edge} on ${ground}`).toBeGreaterThanOrEqual(3);
  });
