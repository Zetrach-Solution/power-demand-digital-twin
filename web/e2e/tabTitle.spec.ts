import { expect, test } from "./base";
import { SERVED_COPY } from "../src/data/strings.served";
import { goByRail } from "./helpers";

// The browser tab names the page (WCAG 2.2 SC 2.4.2, #1676): "<page> · PGDT", from the top bar's page-name row, in the member's language, set again on every route change.

const row = (lang: "en" | "ja", key: string) => SERVED_COPY["workbench"]![lang]![key]!;
const tab = (lang: "en" | "ja", key: string) => `${row(lang, key)} · PGDT`;

const PAGES: [string, string][] = [
  ["/", "Navigation, overview"],
  ["/map?layer=net", "Navigation, net-flow analysis"],
  ["/map?layer=headroom", "Scope bar, cell, headroom"],
  ["/data", "Navigation, data"],
  ["/data/stations", "Navigation, data"],
  ["/monitoring", "Rail, monitoring"],
  ["/docs/about", "Navigation, documentation"],
];

for (const lang of ["en", "ja"] as const) {
  for (const [path, key] of PAGES)
    test(`the tab names the page: ${path}, ${lang}`, async ({ page }) => {
      await page.goto(`${path}${path.includes("?") ? "&" : "?"}lang=${lang}`);
      await expect(page).toHaveTitle(tab(lang, key));
    });

  test(`following a rail entry renames the tab without a reload: ${lang}`, async ({ page }) => {
    await page.goto(`/?lang=${lang}`);
    await expect(page).toHaveTitle(tab(lang, "Navigation, overview"));
    await goByRail(page, "/docs/about");
    await expect(page).toHaveTitle(tab(lang, "Navigation, documentation"));
  });
}

test("the language switch renames the tab in the other language", async ({ page }) => {
  await page.goto("/data?lang=en");
  await expect(page).toHaveTitle(tab("en", "Navigation, data"));
  await page.getByTestId("lang-switch").click();
  await expect(page).toHaveTitle(tab("ja", "Navigation, data"));
  await page.getByTestId("lang-switch").click();
  await expect(page).toHaveTitle(tab("en", "Navigation, data"));
});
