import { expect, test } from "./base";
import { RASTER } from "./ports";

// No first-party code hands an HTML string to a DOM sink (ASVS 5.0 V3.2.2; #1688). Each page is served with a report-only Trusted Types policy, and every violation the
// browser reports is collected. The check fails closed: every violation fails unless THIRD_PARTY, an explicit list of known library sinks each matched on its file and its
// sink, names it. A known one is listed in the test's annotations for #1454's CSP work. So a first-party sink fails however the server names its file (/src/, React DOM's
// prebundle, or a hashed bundle chunk), and so does a violation that names no file. Runs on the basemap server (RASTER, a Vite dev server), where the map's credit is drawn.

test.use({ baseURL: RASTER });

const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);
type Violation = { sourceFile: string; line: number; directive: string; sample: string };

/** The known third-party sinks; anything else fails. MapLibre's Worker constructor is a TrustedScriptURL sink (#1454). */
const THIRD_PARTY: { file: RegExp; sample: RegExp }[] = [
  { file: /\/maplibre-gl[/_.-]/, sample: /^Worker constructor\|/ },
];
const known = (v: Violation) => THIRD_PARTY.some((t) => t.file.test(v.sourceFile) && t.sample.test(v.sample));

for (const lang of ["en", "ja"])
  test(`no first-party code writes HTML from a string: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "one width is enough: the sinks do not depend on the width");
    await page.route("**/*", async (route) => {
      if (!route.request().isNavigationRequest()) return route.fallback();
      const response = await route.fetch();
      await route.fulfill({
        response,
        headers: {
          ...response.headers(),
          "content-security-policy-report-only": "require-trusted-types-for 'script'",
        },
      });
    });
    await page.route("**/tiles/**", (r) => r.fulfill({ status: 200, contentType: "image/png", body: PNG }));
    await page.addInitScript(() => {
      const seen: Violation[] = [];
      (window as unknown as { __violations: Violation[] }).__violations = seen;
      document.addEventListener("securitypolicyviolation", (e) =>
        seen.push({ sourceFile: e.sourceFile, line: e.lineNumber, directive: e.violatedDirective, sample: e.sample }),
      );
    });
    const all: Violation[] = [];
    const collect = async () =>
      all.push(...(await page.evaluate(() => (window as unknown as { __violations: Violation[] }).__violations)));

    await page.goto(`/map?lang=${lang}`);
    await expect(page.getByTestId("map-credit-short")).toBeVisible();
    await page.getByTestId("map-credit-info-button").click();
    await expect(page.getByTestId("map-credit-info-popover")).toBeVisible();
    await collect();
    await page.goto(`/map?layer=headroom&lang=${lang}`);
    await expect(page.getByTestId("map-credit-short")).toBeVisible();
    await collect();
    await page.goto(`/docs/sources?lang=${lang}`);
    await expect(page.getByTestId("sources-page")).toBeVisible();
    await collect();

    for (const v of all.filter(known))
      info.annotations.push({ type: "third-party sink", description: `${v.sourceFile}:${v.line} ${v.sample}` });
    expect(all.filter((v) => !known(v))).toEqual([]);
  });
