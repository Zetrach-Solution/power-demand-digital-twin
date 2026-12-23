import AxeBuilder from "@axe-core/playwright";
import { SERVED_COPY } from "../src/data/strings.served";
import { expect, test } from "./base";

// The station grid keeps no fact in a tooltip (WCAG 2.2 SC 1.3.1 and 2.1.1): the operating-capacity note and the screening caveat are visible lines under the count line, beside the
// statistic, at every width, in en and ja. The desktop table carries no `title`; on a phone the lines sit above the card list.

const row = (lang: "en" | "ja", ns: string, key: string) => SERVED_COPY[ns]![lang][key]!;

for (const lang of ["en", "ja"] as const)
  test.describe(`the grid's notes are visible lines, ${lang}`, () => {
    // eslint-disable-next-line no-empty-pattern
    test.beforeEach(({}, info) => {
      test.skip(info.project.name === "tablet", "the desktop and phone projects");
    });

    test("the capacity note and the caveat read the served rows, under the count line and inside the viewport", async ({
      page,
    }, info) => {
      await page.goto(`/data/stations?lang=${lang}`);
      await expect(page.getByTestId("station-grid")).toBeVisible();
      const capacity = page.getByTestId("grid-capacity-note");
      const caveat = page.getByTestId("grid-caveat-note");
      await expect(capacity).toHaveText(row(lang, "workbench-controls", "Grid, column, operating capacity, note"));
      await expect(caveat).toHaveText(row(lang, "headroom", "Headroom, caveat, member, lead"));
      const width = page.viewportSize()!.width;
      const count = (await page.getByTestId("grid-count").boundingBox())!;
      const share = (await page.getByTestId("grid-share-note").boundingBox())!;
      const c = (await capacity.boundingBox())!;
      const v = (await caveat.boundingBox())!;
      // The statistic, then capacity, then caveat, all under the count line.
      expect(share.y).toBeGreaterThanOrEqual(count.y + count.height - 1);
      expect(c.y).toBeGreaterThanOrEqual(share.y + share.height - 1);
      expect(v.y).toBeGreaterThanOrEqual(c.y + c.height - 1);
      for (const b of [c, v]) expect(b.x + b.width).toBeLessThanOrEqual(width);
      if (info.project.name === "phone") {
        const cards = (await page.getByTestId("grid-cards-scroll").boundingBox())!;
        expect(v.y + v.height).toBeLessThanOrEqual(cards.y + 1);
      } else {
        await expect(page.getByTestId("grid-table").locator("[title]")).toHaveCount(0);
      }
    });

    test("axe finds no WCAG 2.2 AA violation in the station grid", async ({ page }) => {
      await page.goto(`/data/stations?lang=${lang}`);
      await expect(page.getByTestId("grid-caveat-note")).toBeVisible();
      const r = await new AxeBuilder({ page })
        .include('[data-testid="station-grid"]')
        // The phone's card list carries aria-rowcount and aria-rowindex on a list (aria-allowed-attr), which stationGrid.spec.ts holds: a separate slice, not this one's.
        .exclude('[data-testid="grid-cards"]')
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(r.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
    });
  });
