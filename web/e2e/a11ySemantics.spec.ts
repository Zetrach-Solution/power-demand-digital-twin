import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, openNational, show } from "./helpers";

// Table and name semantics (#1830; WCAG 2.2 SC 1.3.1 with technique H63, WAI-ARIA 1.2, SC 2.5.3): the first row of a table's row group is a row header
// (scope="rowgroup"), never a column header; the Headroom head line names nothing generic and carries its full wording as visually hidden text; and the
// tablet's details button holds its visible words in its name. English and Japanese.

const data = createFixtureData("member");
const escape = (s: string) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function signInWithOrganisation(page: Page) {
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    m.setSignedIn({ account: "Test User", organisation: "fixture-org", signOut: async () => undefined });
  });
}

for (const lang of ["en", "ja"] as const) {
  test(`the Data page heads each group's rows with a row header, and no header there heads columns: ${lang}`, async ({
    page,
  }, info) => {
    // The phone draws a list and hides the table: the roles are read from the hidden table there.
    const includeHidden = info.project.name === "phone";
    const { datasets } = await data.getDatasets();
    await page.goto(`/data?lang=${lang}`);
    await expect(page.getByTestId("datasets-page")).toBeVisible();
    for (const g of new Set(datasets.map((d) => d.group))) {
      const group = page.getByTestId(`datasets-group-${g}`);
      await expect(group.getByRole("rowheader", { includeHidden }).first(), g).toBeAttached();
      await expect(group.getByRole("columnheader", { includeHidden }), g).toHaveCount(0);
    }
    await expect(page.locator("th[scope=colgroup]")).toHaveCount(0);
  });

  test(`with three substations each property's header is a row header: ${lang}`, async ({ page }) => {
    await openNational(page, `/map?lang=${lang}&st=AREA_A/S01,AREA_B/S06,AREA_C/S03`);
    await show(page, "display");
    const table = page.getByTestId("inspector-frame").getByTestId("properties");
    await expect(table).toHaveAttribute("data-columns", "3");
    for (const id of ["area", "municipality", "basis", "capacity", "lowest"]) {
      const group = table.getByTestId(`property-${id}`);
      await expect(group.getByRole("rowheader"), id).toHaveCount(1);
      await expect(group.getByRole("columnheader"), id).toHaveCount(0);
    }
  });

  test(`in the comparison of two runs of two parts each part's header is a row header, on the tab and in the report: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    const part = (i: number) => page.locator(`[data-testid="whatif-part"][data-position="${i}"]`);
    await part(0).getByTestId("whatif-kind").selectOption("add_pv");
    await page.getByTestId("whatif-add-part").click();
    await part(1).getByTestId("whatif-kind").selectOption("add_storage");
    await part(1).getByTestId("whatif-power_kw").fill("1000");
    await part(1).getByTestId("whatif-duration_h").fill("2");
    const ids: string[] = [];
    for (const size of ["2000", "4000"]) {
      await part(0).getByTestId("whatif-size_kw").fill(size);
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
      ids.push(/[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!);
    }
    for (const id of ids) {
      await page.locator(`[data-testid="whatif-run-select"][data-run="${id}"]`).focus();
      await page.keyboard.press("Space");
    }
    const view = page.getByTestId("whatif-compare-runs");
    const parts = view.getByTestId("whatif-runs-part");
    await expect(parts.first()).toBeVisible({ timeout: 30_000 });
    const n = await parts.count();
    expect(n).toBeGreaterThan(1);
    for (let i = 0; i < n; i++) {
      await expect(parts.nth(i).getByRole("rowheader", { name: /\S/ }).first(), `part ${i}`).toBeVisible();
      await expect(parts.nth(i).getByRole("columnheader"), `part ${i}`).toHaveCount(0);
    }
    // The report is hidden on screen and shown in print: its roles are read from the hidden table. Only its head row heads columns.
    const report = page.getByTestId("whatif-compare-report-kpis");
    await expect(report.locator("tbody")).toHaveCount(n + 1);
    await expect(report.getByRole("columnheader", { includeHidden: true })).toHaveCount(4);
    for (let i = 1; i <= n; i++) {
      const group = report.locator("tbody").nth(i);
      await expect(
        group.locator("tr").first().getByRole("rowheader", { includeHidden: true }),
        `report part ${i}`,
      ).toHaveCount(1);
      await expect(group.getByRole("columnheader", { includeHidden: true }), `report part ${i}`).toHaveCount(0);
    }
  });

  test(`the Headroom head at Japan carries its full wording as text, with no name on generic text: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "the width is set here");
    await page.setViewportSize({ width: 1440, height: 900 });
    await page.goto(`/map?layer=headroom&lang=${lang}`);
    await expect(page.getByTestId("map-region")).toBeVisible();
    const head = page.getByTestId("headroom-head");
    await expect(head).toBeVisible();
    const full = escape(SERVED_COPY.headroom![lang]!["Inspector, head, with a value"]!).replace(
      /\\\{[nm]\\\}/g,
      "[\\d,]+",
    );
    expect(await head.ariaSnapshot()).toMatch(new RegExp(full));
    // Only the info button, a control, carries a name; no text in the line does.
    await expect(head.locator("[aria-label]:not(button)")).toHaveCount(0);
    const result = await new AxeBuilder({ page })
      .include('[data-testid="headroom-head"]')
      .withRules(["aria-prohibited-attr"])
      .analyze();
    expect(result.violations).toEqual([]);
    expect(result.incomplete).toEqual([]);
  });

  test(`the tablet's details button holds the words it shows in its name: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name !== "tablet", "the details button is the tablet's");
    await openNational(page, `/map?lang=${lang}`);
    await expect(page.getByTestId("details-button")).toBeVisible();
    const result = await new AxeBuilder({ page })
      .include('[data-testid="details-button"]')
      .withRules(["label-content-name-mismatch"])
      .analyze();
    expect(result.violations).toEqual([]);
    const checked = [...result.passes, ...result.incomplete].flatMap((r) => r.nodes);
    expect(checked).toHaveLength(1);
  });
}
