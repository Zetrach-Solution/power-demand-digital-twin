import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { nf } from "../src/lib/time";
import { open, show, signInWithOrganisation } from "./helpers";

// The What-if tab's curtailment duration curve (#1757) on the fixture's scenario routes: a member runs an added load on a flexible connection and, under
// the month-by-hour curtailment, reads the marks table first and then the curve, whose hours and energy are the flexible table's "Hours curtailed" and
// "Energy curtailed"; the printed report carries the same table; a firm load's run has no such section. English and Japanese, desktop and phone. The
// fixture's figures are synthetic: the test reads the page, never a typed figure.

const SIZE_KW = 5000;
const JAPANESE = /[\p{sc=Hiragana}\p{sc=Katakana}\p{sc=Han}]/u;
const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function runLoad(page: Page, lang: "en" | "ja", connection: "firm" | "flexible") {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  await page.getByTestId("whatif-size_kw").fill(String(SIZE_KW));
  await page.getByTestId("whatif-connection").selectOption(connection);
  await page.getByTestId("whatif-submit").click();
  await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
  await expect(page.getByTestId("whatif-hourly")).toBeVisible();
}

for (const lang of ["en", "ja"] as const)
  test(`a flexible load's run shows how deep and how often it is curtailed, and prints it: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name === "tablet", "the desktop and the phone carry the view");
    const rows = SERVED_COPY.headroom![lang]!;
    await runLoad(page, lang, "flexible");

    const view = page.getByTestId("whatif-duration");
    await expect(view.getByRole("heading")).toHaveText(rows["What-if, curtailment duration"]!);
    if (lang === "ja") await expect(view.getByRole("heading")).toHaveText(JAPANESE);
    const table = view.getByTestId("whatif-duration-table");
    await expect(table.locator("caption")).toHaveText(rows["What-if, curtailment duration, caption"]!);
    // The table comes before the chart, for a screen reader and a phone.
    const order = await view
      .locator('[data-testid="whatif-duration-table"], [data-testid="whatif-duration-chart"]')
      .evaluateAll((els) => els.map((e) => e.getAttribute("data-testid")));
    expect(order).toEqual(["whatif-duration-table", "whatif-duration-chart"]);

    // The curve's hours and energy are the flexible table's, as the page prints them.
    const column = table.locator('th[data-side="load"]');
    const hours = Number(await column.getAttribute("data-hours"));
    const kwh = Number(await column.getAttribute("data-kwh"));
    expect(hours).toBeGreaterThan(0);
    const kpi = (row: string) =>
      page
        .getByTestId("whatif-flexible-kpi")
        .filter({ has: page.getByRole("rowheader", { name: rows[row]!, exact: true }) })
        .locator("td");
    await expect(kpi("What-if, flexible, hours")).toHaveText(`${nf(hours, lang, 0)} ${rows["What-if, unit, hours"]!}`);
    await expect(kpi("What-if, flexible, energy")).toHaveText(`${nf(kwh, lang, 0)} ${rows["What-if, unit, energy"]!}`);

    // The marks run from the year's most curtailed hour, the largest kW, down, never past the curtailed hours.
    const marks = table.getByTestId("whatif-duration-table-mark");
    const marked = await marks.evaluateAll((trs) =>
      trs.map((tr) => [Number(tr.getAttribute("data-hours")), Number(tr.querySelector("td")!.getAttribute("data-kw"))]),
    );
    expect(marked.length).toBeGreaterThan(0);
    expect(marked[0]![0]).toBe(1);
    for (const [h, kw] of marked) {
      expect(h).toBeLessThanOrEqual(hours);
      expect(kw).toBeLessThanOrEqual(marked[0]![1]!);
    }
    expect(marked[0]![1]!).toBeGreaterThanOrEqual(kwh / hours);
    await expect(view).not.toContainText(/best|fits|available|hosting capacity/i);

    // The printed report carries the same table under its own caption.
    const printed = page.getByTestId("whatif-report-curtailment");
    await expect(printed.locator("caption")).toHaveText(rows["What-if, report, curtailment"]!);
    if (lang === "ja") await expect(printed.locator("caption")).toHaveText(JAPANESE);
    await expect(printed.getByTestId("whatif-report-curtailment-mark")).toHaveCount(marked.length);
    await expect(printed.locator('th[data-side="load"]')).toHaveAttribute("data-hours", String(hours));
  });

test("a firm load's run shows no curtailment duration, and its report prints none", async ({ page }, info) => {
  test.skip(info.project.name === "tablet", "the desktop and the phone carry the view");
  await runLoad(page, "en", "firm");
  await expect(page.getByTestId("whatif-hourly-duration-chart")).toBeVisible();
  await expect(page.getByTestId("whatif-duration")).toHaveCount(0);
  await expect(page.getByTestId("whatif-report")).toHaveCount(1);
  await expect(page.getByTestId("whatif-report-curtailment")).toHaveCount(0);
});
