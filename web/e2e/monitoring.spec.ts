import AxeBuilder from "@axe-core/playwright";
import type { Page } from "@playwright/test";
import { expect, test } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";

// Monitoring (docs/design/spec-monitoring.md, #318): its own rail entry; Status first, numbers and state words only; the coverage grid in the fixed order, the state from one rule,
// the two counts apart; a row opens the area card in a sheet. The pipeline-health tiles and the Data freshness view are not drawn until the platform serves their data.
// The fixture's three areas: A is the calibration area (14 whole-station comparisons), B has 2 whole-station and 9 partial comparisons, C has no station-level truth.

const row = (lang: "en" | "ja", key: string) => SERVED_COPY["workbench"]![lang]![key]!;
// Grading words in English (the PM's own disclaimer, "No hourly or daily accuracy is stated", is allowed, so the noun is not in the list).
const VERDICT = /\baccurate\b|precise|reliab|trustworth|\bgood\b|\bpoor\b|validated|verified|\bpasses\b|better than/i;

const WIDTHS = [
  { name: "1440", width: 1440, height: 900 },
  { name: "390", width: 390, height: 844 },
] as const;

const openStatus = async (page: Page, lang: "en" | "ja") => {
  await page.goto(`/monitoring?lang=${lang}`);
  await expect(page.getByTestId("monitoring-status")).toBeVisible();
  await expect(page.getByTestId("monitoring-grid")).toBeVisible();
};

for (const vp of WIDTHS)
  for (const lang of ["en", "ja"] as const)
    test.describe(`at ${vp.name} px, ${lang}`, () => {
      test.beforeEach(async ({ page }, info) => {
        test.skip(info.project.name !== "desktop", "the widths are set by the test; one project runs them");
        await page.setViewportSize({ width: vp.width, height: vp.height });
      });

      test("the rail carries Monitoring after Data (on a phone, in the More sheet), and it opens on Status", async ({
        page,
      }) => {
        await page.goto(`/?lang=${lang}`);
        const item = page.getByTestId("rail-/monitoring");
        await expect(item).toHaveAttribute("title", row(lang, "Rail, monitoring"));
        if (vp.width >= 640) {
          await expect(item).toBeVisible();
          await item.click();
          await expect(item).toHaveAttribute("aria-current", "page");
        } else {
          await expect(item).toBeHidden();
          await page.getByTestId("rail-more").click();
          const sheetRow = page.getByTestId("rail-more-/monitoring");
          await expect(sheetRow).toHaveText(row(lang, "Rail, monitoring"));
          await sheetRow.click();
          await expect(page.getByTestId("rail-more-sheet")).toHaveCount(0);
          await expect(page.getByTestId("rail-more")).toHaveAttribute("data-active", "true");
        }
        await expect(page).toHaveURL(new RegExp(`/monitoring[?]lang=${lang}$`));
        await expect(page.getByTestId("monitoring-tab-status")).toHaveAttribute("aria-selected", "true");
        await expect(page.getByTestId("page-title")).toHaveText(row(lang, "Rail, monitoring"));
      });

      test("the tabs are Status, Validation and How to read; Data freshness is not in the DOM", async ({ page }) => {
        await openStatus(page, lang);
        await expect(page.getByTestId("monitoring-tabs").getByRole("tab")).toHaveText([
          row(lang, "Monitoring, tab, status"),
          row(lang, "Monitoring, tab, validation"),
          row(lang, "Monitoring, tab, how to read"),
        ]);
        await expect(page.getByTestId("monitoring-tab-freshness")).toHaveCount(0);
        // The tabs fit the width (a phone scrolls the row rather than the page), and below 1100 px each is a 44 px target.
        expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
        if (vp.width < 1100)
          for (const tab of await page.getByTestId("monitoring-tabs").getByRole("tab").all())
            expect((await tab.boundingBox())!.height).toBeGreaterThanOrEqual(44);
        // A route Monitoring does not draw goes to Status.
        await page.goto(`/monitoring/freshness?lang=${lang}`);
        await expect(page).toHaveURL(new RegExp(`/monitoring[?]lang=${lang}$`));
      });

      test("Status: the as-of strip names the build date and the period, and nothing else; no tile, no status word, no paragraph", async ({
        page,
      }) => {
        await openStatus(page, lang);
        const asof = page.getByTestId("monitoring-asof");
        await expect(page.getByTestId("monitoring-asof-built")).toContainText("2024");
        // The strip is the date line and the period, at every width: the top bar and the status bar carry neither (the widths are walked in their own test below).
        const parts = [
          await page.getByTestId("monitoring-asof-built").innerText(),
          await page.getByTestId("monitoring-asof-period").innerText(),
        ];
        expect((await asof.innerText()).replace(/\s+/g, "")).toBe(parts.join("").replace(/\s+/g, ""));
        // No release tag, run or build id, or scorer.
        expect(await asof.innerText()).not.toMatch(/estimate-|run|build id|scorer|grid-\d|data-platform/i);
        const status = page.getByTestId("monitoring-status");
        await expect(status.locator("p")).toHaveCount(0);
        // The pipeline-health tiles and every status word wait for the platform's data: never "Unknown" in their place.
        for (const k of ["ok", "neutral", "warn", "critical", "unknown"])
          await expect(status).not.toContainText(row(lang, `Monitoring, status, ${k}`));
        await expect(status).not.toContainText(row(lang, "Monitoring, tile, freshness"));
        await expect(status).not.toContainText(row(lang, "Monitoring, tile, checks"));
        // No status palette anywhere on the page.
        expect(await page.evaluate(() => document.querySelectorAll('[class*="status-"]').length)).toBe(0);
        await expect(page.getByTestId("monitoring-read-more")).toHaveText(row(lang, "Monitoring, read more"));
        expect(await status.innerText()).not.toMatch(VERDICT);
      });

      test("the grid: one row per area in the fixed order, the state from the rule, the counts apart, words where there is no station-level truth", async ({
        page,
      }) => {
        const areas = (await createFixtureData("member").getBundle()).areas;
        await openStatus(page, lang);
        const grid = page.getByTestId("monitoring-grid");
        const ids = await grid
          .locator('[data-testid^="monitoring-row-"]')
          .evaluateAll((els) => els.map((e) => e.getAttribute("data-testid")));
        expect(ids).toEqual(areas.map((a) => `monitoring-row-${a}`));
        await expect(page.getByTestId("monitoring-state-AREA_A")).toHaveAttribute("data-state", "calibration");
        await expect(page.getByTestId("monitoring-state-AREA_B")).toHaveAttribute("data-state", "compared");
        await expect(page.getByTestId("monitoring-state-AREA_C")).toHaveAttribute("data-state", "no-truth");
        await expect(page.getByTestId("monitoring-state-AREA_A")).toContainText(
          row(lang, "Monitoring, state, calibration"),
        );
        // One neutral mark for every state; the calibration mark on the calibration area's row only.
        const marks = await grid
          .locator("[data-state-mark]")
          .evaluateAll((els) => [...new Set(els.map((e) => getComputedStyle(e).borderColor + e.className))]);
        expect(marks).toHaveLength(1);
        await expect(grid.locator('[data-testid^="monitoring-calibration-"]')).toHaveCount(1);
        await expect(page.getByTestId("monitoring-calibration-AREA_A")).toHaveAttribute(
          "aria-label",
          row(lang, "Accuracy, calibration area"),
        );
        // The no-truth area says so in words, never 0 or a dash alone.
        await expect(page.getByTestId("monitoring-whole-AREA_C")).toHaveText(
          row(lang, "Monitoring, grid, no station truth"),
        );
        // B's two whole-station comparisons are below the small-count threshold: bold, with the small-count words.
        await expect(page.getByTestId("monitoring-whole-AREA_B")).toHaveAttribute("data-kind", "small");
        if (vp.width >= 640) {
          await expect(page.getByTestId("monitoring-partial-AREA_C")).toHaveText(
            row(lang, "Monitoring, grid, no station truth"),
          );
          await expect(page.getByTestId("monitoring-partial-AREA_B")).toHaveAttribute("data-kind", "small");
          await expect(page.getByTestId("monitoring-months-AREA_A")).toHaveText("12");
          // Every column header has its one-line tooltip; there is no sort or filter control, and no total row.
          for (const [id, key] of [
            ["area", "Monitoring, grid, area"],
            ["state", "Monitoring, grid, state"],
            ["whole", "Monitoring, grid, whole-station"],
            ["partial", "Monitoring, grid, partial"],
            ["months", "Monitoring, grid, months"],
          ] as const)
            await expect(page.getByTestId(`monitoring-col-${id}`)).toHaveAttribute(
              "title",
              row(lang, `${key}, tooltip`),
            );
          await expect(grid.locator("thead button, thead [aria-sort], tfoot")).toHaveCount(0);
        }
        await expect(page.getByTestId("monitoring-status").locator("select, input")).toHaveCount(0);
      });

      test("a row opens the area card in a sheet: the monthly ratios drawn as a range, the band in words; Escape closes it and the focus goes back", async ({
        page,
      }) => {
        await openStatus(page, lang);
        await page.getByTestId("monitoring-open-AREA_C").click();
        const sheet = page.getByTestId("monitoring-sheet");
        await expect(sheet).toBeVisible();
        await expect(sheet).toHaveAttribute("role", "dialog");
        await expect(page.getByTestId("accuracy-card-AREA_C")).toBeVisible();
        await expect(page.getByTestId("accuracy-monthly-AREA_C-drawn")).toBeVisible();
        // The range is drawn in ink: no shaded area and no fill that varies.
        await expect(page.getByTestId("accuracy-monthly-AREA_C-drawn").locator("rect, path")).toHaveCount(0);
        // C's capture (118) is outside the key's band, and C is not the calibration area: the band words and their note.
        await expect(page.getByTestId("monitoring-band")).toHaveAttribute("data-side", "outside");
        await expect(page.getByTestId("monitoring-band")).toContainText(row(lang, "Monitoring, band, outside"));
        await expect(page.getByTestId("monitoring-band-note")).toHaveText(row(lang, "Monitoring, band, outside, note"));
        // The band side is said once: the Validation card's own outside line gives way to the sheet's.
        await expect(sheet.getByTestId("accuracy-outside-AREA_C")).toHaveCount(0);
        expect(await sheet.innerText()).not.toMatch(VERDICT);
        const box = (await sheet.boundingBox())!;
        if (vp.width < 640) expect(box.y + box.height).toBeGreaterThanOrEqual(vp.height - 1);
        else expect(box.x + box.width).toBeGreaterThanOrEqual(vp.width - 1);
        expect((await page.getByTestId("monitoring-sheet-close").boundingBox())!.height).toBeGreaterThanOrEqual(44);
        await page.keyboard.press("Escape");
        await expect(sheet).toHaveCount(0);
        await expect(page.getByTestId("monitoring-open-AREA_C")).toBeFocused();
        // The calibration area's card: the calibration words, and inside the band with no note (its area statistics are part of the calibration).
        await page.getByTestId("monitoring-open-AREA_A").click();
        await expect(page.getByTestId("monitoring-sheet-calibration")).toHaveText(
          row(lang, "Accuracy, calibration area"),
        );
        await expect(page.getByTestId("monitoring-band")).toHaveAttribute("data-side", "inside");
        await expect(page.getByTestId("monitoring-band-note")).toHaveCount(0);
        await page.getByTestId("monitoring-sheet-close").click();
        await expect(sheet).toHaveCount(0);
      });

      test("How to read draws the PM's three blocks in order: the Method page's trust rows, the grid's columns, and freshness and checks", async ({
        page,
      }) => {
        // The Method page's trust section, as that page draws it, so the two can be compared word for word.
        await page.goto(`/docs/method?lang=${lang}`);
        await expect(page.getByTestId("method-trust")).toBeVisible();
        const methodTrust = await page.getByTestId("method-trust").getByTestId("method-row").allInnerTexts();
        expect(methodTrust.length).toBeGreaterThan(0);

        await openStatus(page, lang);
        await page.getByTestId("monitoring-read-more").click();
        await expect(page).toHaveURL(new RegExp(`/monitoring/how-to-read[?]lang=${lang}$`));
        await expect(page.getByTestId("monitoring-tab-how-to-read")).toHaveAttribute("aria-selected", "true");
        const view = page.getByTestId("monitoring-how-to-read");
        await expect(view.getByRole("heading")).toHaveText([
          row(lang, "Method, trust, heading"),
          row(lang, "Monitoring, how to read, grid"),
          row(lang, "Monitoring, how to read, pipeline"),
        ]);
        // 1. The trust rows, slots filled from the key exactly as on the Method page.
        expect(
          await page.getByTestId("monitoring-read-trust").getByTestId("monitoring-read-row").allInnerTexts(),
        ).toEqual(methodTrust);
        // 2. The grid's five columns, each label as the term and its tooltip as the definition, then the unit and the calibration words.
        const grid = page.getByTestId("monitoring-read-grid");
        const cols = [
          "Monitoring, grid, area",
          "Monitoring, grid, state",
          "Monitoring, grid, whole-station",
          "Monitoring, grid, partial",
          "Monitoring, grid, months",
        ];
        await expect(grid.locator("dt")).toHaveText(cols.map((k) => row(lang, k)));
        await expect(grid.locator("dd")).toHaveText(cols.map((k) => row(lang, `${k}, tooltip`)));
        await expect(grid.getByTestId("monitoring-read-row")).toHaveText([
          row(lang, "Accuracy, unit"),
          row(lang, "Accuracy, calibration area"),
        ]);
        // 3. Data freshness and checks: the definition of a current source and the checks tile's tooltip.
        await expect(page.getByTestId("monitoring-read-pipeline").getByTestId("monitoring-read-row")).toHaveText([
          row(lang, "Monitoring, how to read, current"),
          row(lang, "Monitoring, tile, checks, tooltip"),
        ]);
        // Text only, so it carries no status mark and no area's state (the PM's note on How to read).
        await expect(view.locator("[data-state-mark], [data-state]")).toHaveCount(0);
        const r = await new AxeBuilder({ page })
          .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
          .analyze();
        expect(r.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
      });

      test("axe finds no serious or critical violation on Status and in the open sheet", async ({ page }) => {
        await openStatus(page, lang);
        const audit = async () => {
          const r = await new AxeBuilder({ page })
            .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
            .analyze();
          return r.violations
            .filter((v) => v.impact === "serious" || v.impact === "critical")
            .map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`);
        };
        expect(await audit()).toEqual([]);
        await page.getByTestId("monitoring-open-AREA_B").click();
        await expect(page.getByTestId("monitoring-sheet")).toBeVisible();
        expect(await audit()).toEqual([]);
      });
    });

// The rail writes Monitoring by its short row from 1100 px up, where the rail's labels show (the Designer, Zetrach-Solution/power-grid-dt-history#1542; the PM's row "Rail, monitoring, short", Zetrach-Solution/power-grid-dt-history#1556): the short row under
// the icon, whole within the rail's width, and the item's accessible name is that short row, so a name spoken from the screen reaches it (WCAG 2.5.3; the Designer, #318). The full
// row stays its title and the page title. Below 1100 px the rail draws no label and the name is the full row; a phone keeps the full row in the More sheet (the test above).
for (const width of [1100, 1440])
  for (const lang of ["en", "ja"] as const)
    test(`at ${width} px in ${lang} the rail writes Monitoring by its short row and is named by it`, async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "desktop", "the widths are set by the test; one project runs them");
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/?lang=${lang}`);
      const item = page.getByTestId("rail-/monitoring");
      const text = item.getByTestId("rail-label");
      await expect(text).toBeVisible();
      await expect(text).toHaveText(row(lang, "Rail, monitoring, short"));
      await expect(item).toHaveAccessibleName(row(lang, "Rail, monitoring, short"));
      await expect(page.getByRole("link", { name: row(lang, "Rail, monitoring, short"), exact: true })).toHaveCount(1);
      await expect(item).toHaveAttribute("title", row(lang, "Rail, monitoring"));
      // Whole within the rail: the text is not cut at the item's edges.
      const fits = await text.evaluate(
        (e) => e.scrollWidth <= e.clientWidth + 1 && e.scrollHeight <= e.clientHeight + 1,
      );
      expect(fits).toBe(true);
      const itemBox = (await item.boundingBox())!;
      const textBox = (await text.boundingBox())!;
      expect(textBox.x).toBeGreaterThanOrEqual(itemBox.x - 0.5);
      expect(textBox.x + textBox.width).toBeLessThanOrEqual(itemBox.x + itemBox.width + 0.5);
      await item.click();
      await expect(page.getByTestId("page-title")).toHaveText(row(lang, "Rail, monitoring"));
    });

for (const width of [640, 1024, 1099])
  for (const lang of ["en", "ja"] as const)
    test(`at ${width} px in ${lang} the rail draws no Monitoring label and the item is named by the full row`, async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "desktop", "the widths are set by the test; one project runs them");
      await page.setViewportSize({ width, height: 900 });
      await page.goto(`/?lang=${lang}`);
      const item = page.getByTestId("rail-/monitoring");
      await expect(item).toBeVisible();
      await expect(item.getByTestId("rail-label")).toBeHidden();
      await expect(item).toHaveAccessibleName(row(lang, "Rail, monitoring"));
      await expect(item).toHaveAttribute("title", row(lang, "Rail, monitoring"));
    });

// The area sheet is modal (Designer, Zetrach-Solution/power-grid-dt-history#1542): from 640 px up it runs from the window's top to its bottom, on a phone it rests on the window's bottom, and its scrim covers the whole
// window, the top bar, the rail and the status bar included, with no strip left undimmed above it.
for (const vp of [
  { width: 1440, height: 900 },
  { width: 1024, height: 768 },
  { width: 390, height: 844 },
])
  for (const lang of ["en", "ja"] as const)
    test(`at ${vp.width} x ${vp.height} in ${lang} the area sheet starts at the window's top and its scrim covers the whole window`, async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "desktop", "the sizes are set by the test; one project runs them");
      await page.setViewportSize(vp);
      await openStatus(page, lang);
      await page.getByTestId("monitoring-open-AREA_C").click();
      const sheet = page.getByTestId("monitoring-sheet");
      await expect(sheet).toBeVisible();
      const box = (await sheet.boundingBox())!;
      if (vp.width >= 640) expect(Math.round(box.y)).toBe(0);
      expect(Math.round(box.y + box.height)).toBe(vp.height);
      expect(await page.getByTestId("monitoring-sheet-backdrop").boundingBox()).toEqual({
        x: 0,
        y: 0,
        width: vp.width,
        height: vp.height,
      });
      // Points outside the sheet: the top bar's first pixels, the rail (or a phone's top bar), the middle of the window (on a phone, of the part above the sheet) and, from 640 px
      // up, the status bar's last pixels.
      const points = [
        [8, 2],
        [24, 24],
        [24, Math.round((vp.width >= 640 ? vp.height : box.y) / 2)],
        ...(vp.width >= 640 ? [[24, vp.height - 2]] : []),
      ];
      for (const [x, y] of points)
        expect(
          await page.evaluate(([px, py]) => document.elementFromPoint(px!, py!)?.getAttribute("data-testid"), [x, y]),
          `${x},${y}`,
        ).toBe("monitoring-sheet-backdrop");
    });

// The mean relative luminance (WCAG, 0 to 1) of a part of the screen: a screenshot of it, decoded on a canvas in the page.
const meanLuminance = async (page: Page, clip: { x: number; y: number; width: number; height: number }) => {
  const png = (await page.screenshot({ clip })).toString("base64");
  return page.evaluate(async (b64) => {
    const img = new Image();
    img.src = `data:image/png;base64,${b64}`;
    await img.decode();
    const canvas = document.createElement("canvas");
    canvas.width = img.width;
    canvas.height = img.height;
    const g = canvas.getContext("2d")!;
    g.drawImage(img, 0, 0);
    const d = g.getImageData(0, 0, canvas.width, canvas.height).data;
    const lin = (v: number) => (v / 255 <= 0.04045 ? v / 255 / 12.92 : ((v / 255 + 0.055) / 1.055) ** 2.4);
    let sum = 0;
    for (let i = 0; i < d.length; i += 4)
      sum += 0.2126 * lin(d[i]!) + 0.7152 * lin(d[i + 1]!) + 0.0722 * lin(d[i + 2]!);
    return sum / (d.length / 4);
  }, png);
};

// The scrim dims the page in both themes (Designer, Zetrach-Solution/power-grid-dt-history#1554): the page behind it is darker with the sheet open than closed. The scrim is the scrim token, black with its own alpha,
// never the ink colour, which is light in the dark theme and lightened the page there. The area sheet at 1440 and 390 px, and the phone's More sheet at 390 px.
for (const theme of ["dark", "light"] as const) {
  for (const vp of [
    { width: 1440, height: 900 },
    { width: 390, height: 844 },
  ])
    test(`in the ${theme} theme at ${vp.width} px the area sheet's scrim dims the page behind it`, async ({
      page,
    }, info) => {
      test.skip(info.project.name !== "desktop", "the sizes are set by the test; one project runs them");
      await page.addInitScript((t) => localStorage.setItem("pgdt.theme", t), theme);
      await page.setViewportSize(vp);
      await openStatus(page, "en");
      await page.getByTestId("monitoring-open-AREA_C").click();
      const sheet = page.getByTestId("monitoring-sheet");
      await expect(sheet).toBeVisible();
      const box = (await sheet.boundingBox())!;
      // The page outside the sheet: to its left from 640 px up, above it on a phone.
      const clip =
        vp.width >= 640
          ? { x: 0, y: 0, width: Math.floor(box.x), height: vp.height }
          : { x: 0, y: 0, width: vp.width, height: Math.floor(box.y) };
      const open = await meanLuminance(page, clip);
      await page.keyboard.press("Escape");
      await expect(sheet).toHaveCount(0);
      const closed = await meanLuminance(page, clip);
      expect(open, `open ${open}, closed ${closed}`).toBeLessThan(closed * 0.8);
    });

  test(`in the ${theme} theme at 390 px the More sheet's scrim dims the page behind it`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "the size is set by the test; one project runs it");
    await page.addInitScript((t) => localStorage.setItem("pgdt.theme", t), theme);
    await page.setViewportSize({ width: 390, height: 844 });
    await openStatus(page, "en");
    await page.getByTestId("rail-more").click();
    const sheet = page.getByTestId("rail-more-sheet");
    await expect(sheet).toBeVisible();
    // The page above the sheet, where the scrim lies.
    const clip = { x: 0, y: 0, width: 390, height: Math.floor((await sheet.boundingBox())!.y) };
    const open = await meanLuminance(page, clip);
    await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
    const closed = await meanLuminance(page, clip);
    expect(open, `open ${open}, closed ${closed}`).toBeLessThan(closed * 0.8);
  });
}

// The period is drawn once at every width, in Monitoring's as-of strip: the top bar carries no period (docs/design/spec-one-fact-one-place.md, section 1).
for (const width of [390, 768, 1000, 1024, 1440])
  for (const lang of ["en", "ja"] as const)
    test(`at ${width} px in ${lang} the period is drawn once, in the as-of strip`, async ({ page }, info) => {
      test.skip(info.project.name !== "desktop", "the widths are set by the test; one project runs them");
      await page.setViewportSize({ width, height: 844 });
      await openStatus(page, lang);
      const period = SERVED_COPY["workbench-controls"]![lang]!["Period, FY2024"]!;
      const inStrip = page.getByTestId("monitoring-asof-period");
      await expect(inStrip).toBeVisible();
      await expect(inStrip).toContainText(period);
      await expect(page.getByTestId("period")).toHaveCount(0);
      // Drawn once: count the period's text among the elements the reader can see.
      const drawn = await page.evaluate((text) => {
        const seen: Element[] = [];
        for (const el of document.querySelectorAll("body *")) {
          const own = [...el.childNodes].some(
            (n) => n.nodeType === Node.TEXT_NODE && (n.textContent ?? "").includes(text),
          );
          const box = (el as HTMLElement).getBoundingClientRect();
          if (own && box.width > 0 && box.height > 0 && getComputedStyle(el).visibility !== "hidden") seen.push(el);
        }
        return seen.length;
      }, period);
      expect(drawn).toBe(1);
    });

test("the old Validation tab's address goes to Monitoring's Validation view, keeping the language", async ({
  page,
}) => {
  await page.goto("/docs/validation?lang=ja");
  await expect(page).toHaveURL(/\/monitoring\/validation\?lang=ja$/);
  await expect(page.getByTestId("validation-page")).toBeVisible();
});

// The phone bar (Designer, Zetrach-Solution/power-grid-dt-history#1542): five items, Overview, Headroom map, Net flow, Data and More; More opens a sheet of 44 px rows holding Docs and Monitoring.
for (const lang of ["en", "ja"] as const)
  test(`on a phone the bottom bar has five items and More opens Docs and Monitoring: ${lang}`, async ({
    page,
  }, info) => {
    // The phone project's own screen, and 390 x 844, where the Designer measured the bar.
    test.skip(info.project.name === "tablet", "a phone's width");
    if (info.project.name === "desktop") await page.setViewportSize({ width: 390, height: 844 });
    const w = (key: string) => row(lang, key);
    await page.goto(`/monitoring?lang=${lang}`);
    const rail = page.getByTestId("rail");
    const bar = rail.locator("a:visible, button:visible");
    await expect(bar).toHaveCount(5);
    await expect(bar).toHaveText([
      w("Rail, overview"),
      w("Rail, headroom map"),
      w("Rail, net-flow analysis"),
      w("Rail, data"),
      w("Rail, more"),
    ]);
    const view = page.viewportSize()!;
    for (const item of await bar.all()) {
      const b = (await item.boundingBox())!;
      expect(b.height).toBeGreaterThanOrEqual(44);
      expect(b.x).toBeGreaterThanOrEqual(0);
      expect(b.x + b.width).toBeLessThanOrEqual(view.width + 1);
    }
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
    // On Monitoring, More is the active item and the bar's one current page (Designer, Zetrach-Solution/power-grid-dt-history#1542).
    const more = page.getByTestId("rail-more");
    await expect(more).toHaveAttribute("data-active", "true");
    await expect(more).toHaveAttribute("aria-current", "page");
    await expect(rail.locator('[aria-current="page"]:visible')).toHaveCount(1);
    await expect(rail.locator('[data-testid="rail-active-bar"]:visible')).toHaveCount(1);
    // The sheet: Docs and Monitoring as 44 px rows, in the rail's order, above the bar, which stays in view; Escape closes it and gives the focus back to More.
    await more.click();
    const sheet = page.getByTestId("rail-more-sheet");
    await expect(sheet).toBeVisible();
    await expect(sheet).toHaveAttribute("aria-label", w("Rail, more"));
    const sheetBox = (await sheet.boundingBox())!;
    const barBox = (await rail.boundingBox())!;
    expect(sheetBox.y + sheetBox.height).toBeLessThanOrEqual(barBox.y + 1);
    expect(sheetBox.y + sheetBox.height).toBeGreaterThanOrEqual(barBox.y - 1);
    const backdropBox = (await page.getByTestId("rail-more-backdrop").boundingBox())!;
    expect(backdropBox.y + backdropBox.height).toBeLessThanOrEqual(barBox.y + 1);
    for (const item of await bar.all()) await expect(item).toBeInViewport();
    // The point at the middle of More is More itself, not the sheet or its backdrop.
    const moreBox = (await more.boundingBox())!;
    expect(
      await page.evaluate(
        ([x, y]) => document.elementFromPoint(x!, y!)?.closest('[data-testid="rail-more"]') !== null,
        [moreBox.x + moreBox.width / 2, moreBox.y + moreBox.height / 2],
      ),
    ).toBe(true);
    // More is the toggle: a second tap closes the sheet, and the focus stays on More.
    await more.click();
    await expect(sheet).toHaveCount(0);
    await expect(more).toBeFocused();
    await more.click();
    await expect(sheet).toBeVisible();
    const rows = sheet.getByRole("link");
    await expect(rows).toHaveText([w("Rail, monitoring"), w("Rail, docs")]);
    for (const r of await rows.all()) expect((await r.boundingBox())!.height).toBeGreaterThanOrEqual(44);
    await expect(page.getByTestId("rail-more-/monitoring")).toHaveAttribute("aria-current", "page");
    await page.keyboard.press("Escape");
    await expect(sheet).toHaveCount(0);
    await expect(more).toBeFocused();
    // The backdrop closes it too, and a row opens its page.
    await more.click();
    await page.getByTestId("rail-more-backdrop").click({ position: { x: 10, y: 10 } });
    await expect(sheet).toHaveCount(0);
    await more.click();
    await page.getByTestId("rail-more-/docs/about").click();
    await expect(page).toHaveURL(new RegExp(`/docs/about[?]lang=${lang}$`));
    await expect(sheet).toHaveCount(0);
    await expect(more).toHaveAttribute("data-active", "true");
    await expect(more).toHaveAttribute("aria-current", "page");
    // On a page in the bar, that item is the current one and More is not.
    await page.goto(`/data?lang=${lang}`);
    await expect(page.getByTestId("rail-/data")).toHaveAttribute("aria-current", "page");
    await expect(more).not.toHaveAttribute("aria-current", /.+/);
    await expect(rail.locator('[aria-current="page"]:visible')).toHaveCount(1);
    // A bar item tapped while the sheet is open opens its page and closes the sheet.
    await more.click();
    await expect(sheet).toBeVisible();
    await page.getByTestId("rail-/").click();
    await expect(page).toHaveURL(new RegExp(`/[?]lang=${lang}$`));
    await expect(sheet).toHaveCount(0);
  });

test("from a tablet up the rail keeps every entry and draws no More item", async ({ page }, info) => {
  test.skip(info.project.name === "phone", "the rail of a tablet and a desktop");
  await page.goto("/monitoring?lang=en");
  const rail = page.getByTestId("rail");
  await expect(rail.getByRole("link")).toHaveCount(6);
  for (const link of await rail.getByRole("link").all()) await expect(link).toBeVisible();
  await expect(page.getByTestId("rail-more")).toBeHidden();
});
