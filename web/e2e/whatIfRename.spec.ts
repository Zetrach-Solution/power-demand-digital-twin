import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { mapArrives, open, show, signInWithOrganisation } from "./helpers";

// A member names a run of their own (#1727) on the fixture's scenario routes: two projects at one station, one of them named with a name of the most
// characters a name takes; Escape cancels and focus returns to Rename; the name heads the run's row under "My scenarios" after a reload, and the printed
// report's header starts with it on one A4 page. English and Japanese, desktop and phone; axe finds nothing serious about the open field.

const data = createFixtureData("member");
/** A station the fixture gives a load headroom value, as whatIf.spec.ts picks it. */
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

/** The longest name a run takes (NAME_MAX in WhatIfTab.tsx, the column's CHECK). */
const NAME_MAX = 80;
/** A name of exactly NAME_MAX characters, the words of a developer's options repeated: its last character is never a space the API would strip. */
const longName = (words: string, end: string) => [...words.repeat(NAME_MAX)].slice(0, NAME_MAX - 1).join("") + end;
const NAMES = {
  en: longName("Option A storage 2 h against 4 h, flexible load, peak shave at the east bank; ", "."),
  // Option A, storage 2 h and 4 h, flexible load, peak cut at the east bank, as code points: the language rule keeps Japanese characters out of tracked files.
  ja: longName(
    String.fromCodePoint(
      0x6848,
      0x41,
      0x20,
      0x84c4,
      0x96fb,
      0x6c60,
      0x32,
      0x6642,
      0x9593,
      0x3068,
      0x34,
      0x6642,
      0x9593,
      0x3001,
      0x67d4,
      0x8edf,
      0x306a,
      0x8ca0,
      0x8377,
      0x3001,
      0x6771,
      0x5074,
      0x30d0,
      0x30f3,
      0x30af,
      0x3067,
      0x306e,
      0x30d4,
      0x30fc,
      0x30af,
      0x30ab,
      0x30c3,
      0x30c8,
      0x3002,
    ),
    String.fromCodePoint(0x3002),
  ),
};
/** A4 at the CSS pixel's 96 per inch. */
const A4 = { width: 794, height: 1123 };

async function openTab(page: Page) {
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
}

for (const lang of ["en", "ja"] as const)
  test(`a member names a run, finds the name after a reload and prints it on one A4 page: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    const name = NAMES[lang];
    expect([...name]).toHaveLength(NAME_MAX);
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await openTab(page);

    const ids: string[] = [];
    for (const size of ["1000", "2000"]) {
      await page.getByTestId("whatif-size_kw").fill(size);
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
      ids.push(/[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!);
    }
    const [other, named] = ids as [string, string];
    const runs = page.getByTestId("whatif-runs");
    const rename = runs.locator(`[data-testid="whatif-run-rename"][data-run="${named}"]`);
    const field = runs.getByTestId("whatif-run-rename-input");

    // Escape cancels and returns focus to Rename (WCAG 2.4.3).
    await expect(rename).toHaveText(rows["What-if, rename"]!);
    await rename.click();
    await expect(field).toBeFocused();
    await expect(field).toHaveAttribute("maxlength", String(NAME_MAX));
    await expect(runs.getByLabel(rows["What-if, rename, field"]!.replace("{max}", String(NAME_MAX)))).toBeVisible();
    const axe = await new AxeBuilder({ page })
      .include('[data-testid="whatif-runs"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(axe.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
    await field.fill("not kept");
    await page.keyboard.press("Escape");
    await expect(field).toHaveCount(0);
    await expect(rename).toBeFocused();
    await expect(runs.getByTestId("whatif-run-name")).toHaveCount(0);

    // Saved: the name heads the run's row, and the other run has none.
    await rename.click();
    await field.fill(name);
    await runs.getByTestId("whatif-run-rename-save").click();
    const row = (id: string) => runs.locator(`[data-testid="whatif-run"][data-run="${id}"]`);
    await expect(row(named).getByTestId("whatif-run-name")).toHaveText(name);
    await expect(row(other).getByTestId("whatif-run-name")).toHaveCount(0);

    // After a reload the list still names it.
    await page.reload();
    await mapArrives(page);
    await openTab(page);
    await expect(row(named).getByTestId("whatif-run-name")).toHaveText(name, { timeout: 30_000 });
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    if (info.project.name !== "desktop") return; // the print is one layout; desktop carries it
    await expect(page.getByTestId("whatif-report-print")).toBeVisible();
    await page.setViewportSize(A4);
    await page.emulateMedia({ media: "print" });
    const header = page.getByTestId("whatif-report-header");
    await expect(header).toBeVisible();
    await expect(header.locator("th").first()).toHaveText(rows["What-if, report, name"]!);
    await expect(header.locator("td").first()).toHaveText(name);
    const png = info.outputPath(`scenario-report-named-${lang}.png`);
    await page.screenshot({ path: png, fullPage: true });
    await info.attach(`scenario-report-named-${lang}.png`, { path: png, contentType: "image/png" });
    const pdf = await page.pdf({
      path: info.outputPath(`scenario-report-named-${lang}.pdf`),
      format: "A4",
      preferCSSPageSize: true,
    });
    expect(pdf.toString("latin1").match(/\/Type\s*\/Page(?!s)/g) ?? []).toHaveLength(1);
  });
