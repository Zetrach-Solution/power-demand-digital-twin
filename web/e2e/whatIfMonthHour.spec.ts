import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { nf } from "../src/lib/time";
import { expected, open, show, signInWithOrganisation } from "./helpers";

// The What-if tab's month-by-hour headroom (#1659) on the fixture's scenario routes: a member runs a flat added load and, under the limiting hour, reads a
// 12 × 24 table of the least headroom with the project, opening on the limiting hour's side, and switches it to the other side. The test computes the same
// grid from the fixture's year and the run's hourly delta. English and Japanese; axe finds nothing serious.

const SIZE_KW = 5000;
const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

const ROW = { load: "What-if, monthhour, forward", reverse: "What-if, monthhour, reverse" } as const;

for (const lang of ["en", "ja"] as const)
  test(`a member runs a flat added load and reads its month-by-hour headroom: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name !== "desktop", "one layout carries the view; the table scrolls in its own box");
    const rows = SERVED_COPY.headroom![lang]!;
    const key = await stationWithLoad();
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(key)}`);
    await show(page, "display");
    const want = await expected(page, key, SIZE_KW);
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill(String(SIZE_KW));
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const view = page.getByTestId("whatif-monthhour");
    const table = view.locator("table");
    for (const side of [want.side, want.side === "load" ? "reverse" : "load"] as const) {
      if (side !== want.side) await view.getByTestId(`whatif-monthhour-${side}`).click();
      await expect(view).toHaveAttribute("data-side", side);
      await expect(view.getByTestId(`whatif-monthhour-${side}`)).toHaveAttribute("aria-pressed", "true");
      await expect(table.locator("caption")).toHaveText(
        rows["What-if, monthhour"]!.replace("{side}", rows[ROW[side]]!),
      );
      await expect(table.locator("tbody tr")).toHaveCount(12);
      await expect(table.locator("thead th[scope=col]")).toHaveCount(25);
      await expect(table.getByTestId("whatif-monthhour-cell")).toHaveCount(12 * 24);
      // April at 18:00, the fixture's evening: its value as the helper gives it, to one fixed decimal.
      const v = want.grid[side][0]![18]!;
      await expect(table.locator("tbody tr").nth(0).getByTestId("whatif-monthhour-cell").nth(18)).toContainText(
        nf(v, lang, 1, true),
      );
    }
    await expect(view).not.toContainText(/best|fits|available|hosting capacity/i);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
