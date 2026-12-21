import { SERVED_COPY } from "../src/data/strings.served";
import { labelPairs, PAIR_TOKENS, TEXT_CONTRAST_MIN } from "../src/lib/basemapStyleTokens";
import { expect, test } from "./base";
import { VECTOR } from "./ports";

// The self-hosted vector basemap is a build choice (VITE_BASEMAP_PMTILES_URL), so every other end-to-end run has it off. This one runs on a build that names it, in both themes.
// The file is not served here (the real one is 860 MB); what the build adds to the page is checked: the credit the OpenStreetMap licence and Protomaps ask for, on both maps.
// How the drawn map looks is walked against the real file (`PGDT_BASEMAP_FILE`, web/README.md), not asserted here.

test.use({ baseURL: VECTOR });

for (const theme of ["light", "dark"] as const)
  for (const path of ["/map", "/map?layer=headroom"])
    test(`the map credit names Protomaps and OpenStreetMap contributors on ${path} in the ${theme} theme`, async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "desktop", "one width is enough: the credit is the map's own control");
      const tileRequests: string[] = [];
      page.on("request", (r) => {
        if (r.url().includes("/basemap/")) tileRequests.push(r.headers()["authorization"] ?? "");
      });
      await page.route("**/basemap/**", (r) => r.fulfill({ status: 404, body: "" }));
      await page.addInitScript((t) => {
        const set = setInterval(() => {
          if (!document.documentElement) return;
          document.documentElement.dataset.theme = t;
          clearInterval(set);
        }, 0);
      }, theme);
      await page.goto(`${path}${path.includes("?") ? "&" : "?"}lang=en`);
      // The short mark is on the map; the Protomaps credit and the borders are in its info popover.
      await expect(page.getByTestId("map-credit-short")).toContainText("OpenStreetMap");
      await page.getByTestId("map-credit-info-button").click();
      const credit = page.getByTestId("map-credit-info-popover");
      await expect(credit).toContainText("Protomaps");
      await expect(credit).toContainText("OpenStreetMap");
      // The borders are credited beside it, from the served row.
      await expect(credit).toContainText(SERVED_COPY["shell"]!.en["Map, attribution, borders"]!);
      await expect(credit.getByRole("link", { name: "OpenStreetMap" })).toHaveAttribute(
        "href",
        "https://www.openstreetmap.org/copyright",
      );
      await expect(page.locator("html")).toHaveAttribute("data-theme", theme);
      // The file is asked for on our own host, with no Authorization header.
      expect(tileRequests.length).toBeGreaterThan(0);
      expect(tileRequests.every((a) => a === "")).toBe(true);
      // The map itself is up.
      await expect(page.locator(".maplibregl-canvas").first()).toBeVisible();
    });

// The labels are drawn into WebGL, which axe cannot read (WCAG 2.2 SC 1.4.3, defect #304). Each pair is measured on the tokens as the browser resolves them on the map's own
// container, the element MapView reads its colours from, so the cascade is the Control frame's one MapLibre gets, in the frame's theme (the member's choice, pgdt.theme).
for (const theme of ["light", "dark"] as const)
  for (const path of ["/map", "/map?layer=headroom"])
    test(`every map label reaches 4.5:1 on its ground, as the browser resolves the tokens, on ${path} in the ${theme} theme`, async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "desktop", "one width is enough: the tokens do not change with the width");
      await page.route("**/basemap/**", (r) => r.fulfill({ status: 404, body: "" }));
      await page.addInitScript((t) => {
        localStorage.setItem("pgdt.theme", t);
        const set = setInterval(() => {
          if (!document.documentElement) return;
          document.documentElement.dataset.theme = t;
          clearInterval(set);
        }, 0);
      }, theme);
      await page.goto(`${path}${path.includes("?") ? "&" : "?"}lang=en`);
      const map = page.locator(".maplibregl-map").first();
      await expect(map).toBeVisible();
      await expect(map.locator("xpath=ancestor::*[@data-theme][1]")).toHaveAttribute("data-theme", theme);
      const tokens = await map.evaluate(
        (el, names) => Object.fromEntries(names.map((n) => [n, getComputedStyle(el).getPropertyValue(n).trim()])),
        PAIR_TOKENS,
      );
      const table = labelPairs(tokens);
      await info.attach(`label contrast, ${theme}, ${path}`, {
        body: table.map(([p, r]) => `${r.toFixed(2)}  ${p}`).join("\n"),
        contentType: "text/plain",
      });
      await info.attach(`map, ${theme}, ${path}`, { body: await map.screenshot(), contentType: "image/png" });
      expect(table.filter(([, r]) => !(r >= TEXT_CONTRAST_MIN)).map(([p, r]) => `${p}: ${r.toFixed(2)}`)).toEqual([]);
    });
