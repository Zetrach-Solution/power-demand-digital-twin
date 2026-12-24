import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show, signInWithOrganisation } from "./helpers";

// The What-if templates (#2005): a member starts from one of six typical projects, sized at the focused substation's own indicative headroom, then edits.
// Every expected size is the fixture's own headroom, never typed here. English and Japanese, desktop and phone.

const data = createFixtureData("member");
/** The kW a template sizes a part at on one side: the fixture's headroom reached in 90 percent of hours, in MW, floored to a whole kW. */
const kwAt = async (key: string, side: "load" | "reverse") => {
  const h = await data.getHeadroom(key, side);
  if (!h) throw new Error(`the fixture has no ${side} headroom at ${key}`);
  return Math.floor(h.reached90 * 1000);
};
/** A unit the fixture gives a value on both sides. */
async function unitWithBoth(): Promise<string> {
  for (const u of (await data.getBundle()).units)
    if ((await data.getHeadroom(u.key, "load")) && (await data.getHeadroom(u.key, "reverse"))) return u.key;
  throw new Error("the fixture has no unit with both headroom values");
}

async function openTab(page: Page, station: string, lang: "en" | "ja") {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(station)}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  await expect(page.getByTestId("whatif-form")).toBeVisible();
}

const part = (page: Page, i: number) => page.locator(`[data-testid="whatif-part"][data-position="${i}"]`);

for (const lang of ["en", "ja"] as const)
  test.describe(`What-if templates: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    });
    const rows = SERVED_COPY.headroom![lang]!;
    const choose = (page: Page, row: string) => page.getByTestId("whatif-template").selectOption({ label: rows[row]! });

    test("a 4-hour grid battery is one peak-shaving store at the load headroom, and runs", async ({ page }, info) => {
      const key = await unitWithBoth();
      await openTab(page, key, lang);
      await choose(page, "What-if, template, battery 4h");
      await expect(page.getByTestId("whatif-part")).toHaveCount(1);
      await expect(page.getByTestId("whatif-kind")).toHaveValue("add_storage");
      await expect(page.getByTestId("whatif-power_kw")).toHaveValue(String(await kwAt(key, "load")));
      await expect(page.getByTestId("whatif-duration_h")).toHaveValue("4");
      await expect(page.getByTestId("whatif-dispatch")).toHaveValue("peak_shave");
      await expect(page.getByTestId("whatif-template-applied")).toHaveText(rows["What-if, template, applied"]!);
      const png = info.outputPath(`template-${lang}-${info.project.name}.png`);
      await page.getByTestId("whatif-form").screenshot({ path: png });
      await info.attach(`template-${lang}-${info.project.name}.png`, { path: png, contentType: "image/png" });
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    });

    test("PV plus storage is PV at the reverse-flow headroom, then a 4-hour capture store at its size", async ({
      page,
    }) => {
      const key = await unitWithBoth();
      const kw = String(await kwAt(key, "reverse"));
      await openTab(page, key, lang);
      await choose(page, "What-if, template, pv storage");
      await expect(page.getByTestId("whatif-part")).toHaveCount(2);
      await expect(part(page, 0).getByTestId("whatif-kind")).toHaveValue("add_pv");
      await expect(part(page, 0).getByTestId("whatif-size_kw")).toHaveValue(kw);
      await expect(part(page, 1).getByTestId("whatif-kind")).toHaveValue("add_storage");
      await expect(part(page, 1).getByTestId("whatif-power_kw")).toHaveValue(kw);
      await expect(part(page, 1).getByTestId("whatif-duration_h")).toHaveValue("4");
      await expect(part(page, 1).getByTestId("whatif-dispatch")).toHaveValue("capture");
      await expect(page.getByTestId("whatif-submit-reason")).toHaveCount(0);
    });

    test("at a unit with no load value, a firm data centre leaves the size to type and says so", async ({ page }) => {
      await openTab(page, "AREA_B/S01", lang);
      await choose(page, "What-if, template, data centre firm");
      await expect(page.getByTestId("whatif-kind")).toHaveValue("add_load");
      await expect(page.getByTestId("whatif-size_kw")).toHaveValue("");
      await expect(page.getByTestId("whatif-template-applied")).toHaveText(rows["What-if, template, applied, type"]!);
    });

    for (const theme of ["light", "dark"] as const)
      test(`axe finds nothing serious on the form with a template applied: ${theme}`, async ({ page }) => {
        await page.emulateMedia({ colorScheme: theme });
        await openTab(page, await unitWithBoth(), lang);
        await choose(page, "What-if, template, pv storage");
        await page.getByTestId("whatif-template").focus();
        const result = await new AxeBuilder({ page })
          .include('[data-testid="whatif-form"]')
          .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
          .analyze();
        expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
      });
  });
