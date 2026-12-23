import { expect, test } from "./base";
import { clipped, show } from "./helpers";

// Reflow at a tablet width (768) and at 200 percent browser zoom on a 1440 desktop (a 720 x 450 CSS viewport): nothing is clipped, the page needs no horizontal
// scroll (the map pans inside itself), and every main control can be reached (scrolled into view and inside the viewport).
const SIZES = [
  { name: "tablet 768", width: 768, height: 1024 },
  { name: "200% zoom", width: 720, height: 450 },
] as const;

const CONTROLS: Record<string, string[]> = {
  "/map": ["lang-switch", "map-search-input", "cursor-slider", "area-all", "series-net", "layer-service-areas"],
  "/map?layer=headroom": ["lang-switch", "map-search-input", "cursor-slider", "area-all", "export"],
};

for (const size of SIZES)
  for (const lang of ["en", "ja"] as const)
    for (const path of ["/", "/map", "/map?layer=headroom"]) {
      test(`reflow: ${path}, ${lang}, ${size.name}`, async ({ page }, info) => {
        test.skip(info.project.name !== "desktop", "the size is set here");
        await page.setViewportSize({ width: size.width, height: size.height });
        await page.goto(`${path}${path.includes("?") ? "&" : "?"}lang=${lang}`);
        if (path === "/") await expect(page.getByTestId("overview")).toBeVisible();
        else {
          // Both maps open at the national scope with nothing selected.
          await expect(page.getByTestId("map-region")).toBeVisible();
          await page.waitForTimeout(500);
        }
        const regions = path === "/" ? [null] : ([null, "function", "time", "display"] as const);
        for (const r of regions) {
          if (r) await show(page, r);
          // No horizontal page scroll.
          const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth);
          expect(overflow, `${path} ${r ?? ""} ${lang} ${size.name}: horizontal overflow`).toBeLessThanOrEqual(1);
          expect(await clipped(page), `${path} ${r ?? ""} ${lang} ${size.name}: clipped text`).toEqual([]);
        }
        // Every main control can be reached: scrolled into view, it lies inside the viewport.
        for (const id of CONTROLS[path] ?? ["lang-switch"]) {
          const owner = (
            { "map-search-input": "map", "cursor-slider": "time", export: "function" } as Record<
              string,
              "map" | "time" | "function"
            >
          )[id];
          if (owner) await show(page, owner);
          else if (id.startsWith("series-")) await show(page, "display");
          else if (id.startsWith("area-") || id.startsWith("layer-")) await show(page, "function");
          const el = page.getByTestId(id).first();
          if ((await el.count()) === 0) continue;
          await el.scrollIntoViewIfNeeded();
          const box = await el.boundingBox();
          expect(box, `${id} has a box`).not.toBeNull();
          expect(box!.x, `${id} inside the viewport (left)`).toBeGreaterThanOrEqual(-1);
          expect(box!.x + box!.width, `${id} inside the viewport (right)`).toBeLessThanOrEqual(size.width + 1);
        }
      });
    }
