import { expect, test } from "./base";
import { RASTER } from "./ports";

// No first-party code hands an HTML string to a DOM sink (ASVS 5.0 V3.2.2; #1688). Each page is served with a report-only Trusted Types policy, and every violation the
// browser reports is collected. A violation from the app's own modules (/src/) fails; so does one from React DOM, which writes HTML only where a first-party component passes
// it `dangerouslySetInnerHTML`. A third-party library's own sink is listed in the test's annotations for #1454's CSP work and does not fail. Runs on the basemap build, where
// the map's credit is drawn.

test.use({ baseURL: RASTER });

const PNG = Buffer.from(
  "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNkYPhfDwAChwGA60e6kgAAAABJRU5ErkJggg==",
  "base64",
);
/** The modules whose sinks are first-party: the app's own, and React DOM's renderer, the only path by which a component writes HTML. */
const FIRST_PARTY = /\/src\/|\/react-dom[_.-]/;

type Violation = { sourceFile: string; line: number; directive: string; sample: string };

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

    // A violation that names no file cannot be told first- from third-party: it fails rather than pass unseen.
    expect(all.filter((v) => !v.sourceFile)).toEqual([]);
    for (const v of all.filter((v) => !FIRST_PARTY.test(v.sourceFile)))
      info.annotations.push({ type: "third-party sink", description: `${v.sourceFile}:${v.line} ${v.sample}` });
    expect(all.filter((v) => FIRST_PARTY.test(v.sourceFile))).toEqual([]);
  });
