import { expect, test } from "./base";

// The frame's bands have no gap (docs/design/spec-shell-control.md section 8: the desktop from 1100 px, the tablet from 640, the phone below). On a 125% display the CSS width can lie
// between two whole pixels; there the page's styles and the code must still pick one and the same band. A zoomed iframe gives its document such a width: its CSS width is a whole
// number of the iframe's layout pixels divided by the zoom (1209 / 1.1 = 1099.09, 3299 / 3 = 1099.67). Each case checks that the width is the one meant, then that the rail's
// geometry, its label and the band the code reports (the inspector dock's data-band, from useBand) agree.

type Band = "desktop" | "tablet" | "phone";
const CASES: { zoom: number; width: number; low: number; high: number; band: Band }[] = [
  // Between 1099 and 1100: under the desktop's edge, so the tablet.
  { zoom: 1.1, width: 1099.2, low: 1099, high: 1100, band: "tablet" },
  { zoom: 3, width: 1099.67, low: 1099.5, high: 1100, band: "tablet" },
  // Between 639 and 640: under the tablet's edge, so the phone.
  { zoom: 1.1, width: 639.5, low: 639, high: 640, band: "phone" },
  { zoom: 3, width: 639.67, low: 639.5, high: 640, band: "phone" },
  // The whole pixels on either side of each edge.
  { zoom: 1, width: 1099, low: 1099, high: 1099, band: "tablet" },
  { zoom: 1, width: 1100, low: 1100, high: 1100, band: "desktop" },
  { zoom: 1, width: 639, low: 639, high: 639, band: "phone" },
  { zoom: 1, width: 640, low: 640, high: 640, band: "tablet" },
];

for (const c of CASES)
  test(`at a CSS width of ${c.width} px (zoom ${c.zoom}) the frame and the code are both the ${c.band}`, async ({
    page,
    baseURL,
  }, info) => {
    test.skip(info.project.name !== "desktop", "the widths are set by the test; one project runs them");
    await page.setViewportSize({ width: 1400, height: 900 });
    // The host page comes from the dev server (e2e/fixtures/host.html), so the iframe is same-origin. From about:blank it was an embed from an opaque origin, which
    // the installed Chrome (channel "chrome") never loaded.
    await page.goto("/e2e/fixtures/host.html");
    await page
      .locator("body")
      .evaluate(
        (body, html) => (body.innerHTML = html),
        `<iframe style="border:0;zoom:${c.zoom};width:${c.width}px;height:${Math.round(800 / c.zoom)}px" src="${baseURL}/map?lang=en"></iframe>`,
      );
    const frame = page.frameLocator("iframe");
    const dock = frame.getByTestId("inspector-dock");
    await expect(dock).toBeAttached({ timeout: 30_000 });
    const handle = page.frames().find((f) => f !== page.mainFrame())!;
    const m = await handle.evaluate(() => {
      const rail = document.querySelector('[data-testid="rail"]')!.getBoundingClientRect();
      const label = getComputedStyle(
        document.querySelector('[data-testid="rail"] a span:not([data-testid="rail-active-bar"])')!,
      );
      return {
        css: document.documentElement.getBoundingClientRect().width,
        railWidth: rail.width,
        railHeight: rail.height,
        labelDrawn: label.position !== "absolute" && label.display !== "none",
      };
    });
    // The width is the one meant: strictly between the two whole pixels where the case is fractional.
    if (c.low === c.high) expect(m.css).toBe(c.width);
    else {
      expect(m.css).toBeGreaterThan(c.low);
      expect(m.css).toBeLessThan(c.high);
    }
    await expect(dock).toHaveAttribute("data-band", c.band);
    if (c.band === "desktop") {
      expect(m.railWidth).toBeCloseTo(56, 0);
      expect(m.labelDrawn).toBe(true);
    } else if (c.band === "tablet") {
      expect(m.railWidth).toBeCloseTo(48, 0);
      expect(m.labelDrawn).toBe(false);
    } else {
      // The phone's rail is the bottom bar: the frame's width, 56 px tall, its labels drawn.
      expect(m.railWidth).toBeCloseTo(m.css, 0);
      expect(m.railHeight).toBeCloseTo(56, 0);
      expect(m.labelDrawn).toBe(true);
    }
  });
