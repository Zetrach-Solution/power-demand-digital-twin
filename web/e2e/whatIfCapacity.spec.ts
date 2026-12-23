import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { withMW } from "../src/lib/units";
import { open, show, signInWithOrganisation } from "./helpers";

// The capacity notice (#1886) on the fixture's scenario routes: a load larger than the focused unit's operating capacity says so under the parts, Run still
// runs, and the succeeded result says so again above its table; a load under the capacity, or a unit with no capacity, shows none. The capacity is the
// fixture bundle's own, never typed here. English and Japanese, desktop.

const data = createFixtureData("member");
async function unitWhere(capacity: (mw: number | null) => boolean) {
  const unit = (await data.getBundle()).units.find((u) => capacity(u.operatingCapacityMw));
  if (!unit) throw new Error("the fixture has no such unit");
  return unit;
}

async function openTab(page: Page, station: string, lang: "en" | "ja") {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(station)}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
}

for (const lang of ["en", "ja"] as const) {
  test(`a load above the operating capacity says so before Run and above the result, and still runs: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "one layout carries the line; desktop");
    const unit = await unitWhere((mw) => mw !== null);
    const capacityMw = unit.operatingCapacityMw!;
    const sizeKw = capacityMw * 1000 + 1000;
    const line = SERVED_COPY.headroom![lang]!["What-if, capacity, forward"]!.replace(
      "{total}",
      withMW(sizeKw / 1000, lang, 3),
    ).replace("{capacity}", withMW(capacityMw, lang, 3));
    await openTab(page, unit.key, lang);

    await page.getByTestId("whatif-size_kw").fill(String(sizeKw));
    const notice = page.getByTestId("whatif-form").getByTestId("whatif-capacity");
    await expect(notice).toHaveCount(1);
    await expect(notice).toHaveAttribute("data-side", "load");
    await expect(notice).toHaveText(line);
    await expect(notice).not.toHaveAttribute("role");
    expect(await notice.evaluate((p) => p.closest("[aria-live]") === null)).toBe(true);
    await expect(page.getByTestId("whatif-size_kw")).not.toHaveAttribute("aria-invalid", "true");
    await expect(page.getByTestId("whatif-submit")).not.toHaveAttribute("aria-disabled");

    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    const above = page.getByTestId("whatif").locator(':scope > div > [data-testid="whatif-capacity"]');
    await expect(above).toHaveText(line);
    // The line stands between the scope line and the result's table.
    expect(
      await above.evaluate((p) => [
        p.parentElement?.previousElementSibling?.getAttribute("data-testid"),
        p.parentElement?.nextElementSibling?.getAttribute("data-testid"),
      ]),
    ).toEqual(["whatif-scope", "whatif-compare"]);
    const png = info.outputPath(`capacity-${lang}.png`);
    await page.getByTestId("whatif").screenshot({ path: png });
    await info.attach(`capacity-${lang}.png`, { path: png, contentType: "image/png" });
  });

  test(`a load under the operating capacity, or a unit with none, shows no line: ${lang}`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "one layout carries the line; desktop");
    const unit = await unitWhere((mw) => mw !== null);
    await openTab(page, unit.key, lang);
    await page.getByTestId("whatif-size_kw").fill(String((unit.operatingCapacityMw! * 1000) / 2));
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    await expect(page.getByTestId("whatif-capacity")).toHaveCount(0);

    const none = await unitWhere((mw) => mw === null);
    await openTab(page, none.key, lang);
    await page.getByTestId("whatif-size_kw").fill("300000");
    await expect(page.getByTestId("whatif-size_kw")).toHaveValue("300000");
    await expect(page.getByTestId("whatif-capacity")).toHaveCount(0);
  });
}
