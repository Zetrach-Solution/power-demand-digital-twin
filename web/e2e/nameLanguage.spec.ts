import type { Locator } from "@playwright/test";
import { expect, test, type Page } from "./base";
import { JAPANESE_NAME } from "../src/data/fixture";
import { mapArrives, show } from "./helpers";

// Station and municipality names are Japanese in both interface languages. Each is inside an element tagged `lang="ja"`, so a screen reader says it with a Japanese voice
// (WCAG 2.2 SC 3.1.2, Language of Parts; technique H58). An English name carries no tag of its own and is read in the page's language.
const JA = { key: JAPANESE_NAME.key, name: JAPANESE_NAME.name, municipality: JAPANESE_NAME.municipality, lang: "ja" };
// Its neighbour in the register, named in English, in an English-named municipality.
const EN = { key: "AREA_A/S13", name: "Substation A-13", municipality: "Town A4", lang: null };
type Station = typeof JA | typeof EN;

test.beforeEach(({ page }, info) => {
  void page;
  test.skip(info.project.name === "tablet", "the phone (375) and the desktop (1440)");
});

/** The language of the nearest element around the text that declares one, below the page's own `<html lang>`; null when none does. */
const langAround = (scope: Locator, text: string) =>
  scope
    .getByText(text)
    .first()
    .evaluate((e) => {
      for (let n: Element | null = e; n && n !== document.documentElement; n = n.parentElement)
        if (n.hasAttribute("lang")) return n.getAttribute("lang");
      return null;
    });

const expectLang = async (scope: Locator, text: string, lang: string | null, where: string) => {
  await expect(scope.getByText(text).first(), where).toBeVisible();
  expect(await langAround(scope, text), where).toBe(lang);
};

async function walk(page: Page, s: Station, ui: "en" | "ja", phone: boolean) {
  await page.goto(`/map?lang=${ui}`);
  await mapArrives(page);
  await page.getByTestId("map-search-input").fill(s.key);
  const result = page.getByTestId("map-search-result").and(page.locator(`[data-key="${s.key}"]`));
  await expectLang(result, s.name, s.lang, "the search result's name");
  await result.click();
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", s.key);
  await expectLang(page.getByTestId("inspector-name"), s.name, s.lang, "the inspector's name");
  // The breadcrumb is the desktop's (max-md:hidden); its last segment is the station.
  if (!phone) await expectLang(page.getByTestId("breadcrumb"), s.name, s.lang, "the breadcrumb's last segment");
  await show(page, "display");
  await expectLang(page.getByTestId("compared"), s.name, s.lang, "the selection list's name");

  await page.goto(`/data/stations?lang=${ui}&g.q=${encodeURIComponent(s.key)}`);
  const row = page.getByTestId(phone ? `grid-card-${s.key}` : `grid-row-${s.key}`);
  await expectLang(row, s.name, s.lang, "the grid's name");
  await expectLang(row, s.municipality, s.lang, "the grid's municipality");
}

for (const ui of ["en", "ja"] as const)
  for (const s of [JA, EN])
    test(`${ui}: ${s.lang === "ja" ? "a Japanese name is tagged ja" : "an English name carries no tag"} in the search, the inspector, the breadcrumb and the grid`, async ({
      page,
    }, info) => {
      await walk(page, s, ui, info.project.name === "phone");
    });
