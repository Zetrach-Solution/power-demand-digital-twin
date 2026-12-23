import { readFileSync } from "node:fs";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show, signInWithOrganisation } from "./helpers";

// Curtailment capture (#1846) on the fixture's scenario routes: a storage part after an added PV is offered "What-if, dispatch, capture", the spec the tab
// submits carries dispatch "capture", the store's part rows show the curtailed PV energy captured and its share in percent, and the result file carries
// part2.captured_energy_kwh. English and Japanese, desktop and phone. The fixture curtails no PV, so its figures are zero: the test reads the page's rows.

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

/** The modifications of the member's newest run, as the page's own data source holds the spec it submitted. */
async function newestModifications(page: Page): Promise<Record<string, unknown>[]> {
  return page.evaluate(async () => {
    const path = "/src/data/index.ts";
    const m = await import(/* @vite-ignore */ path);
    const runs = (await m.gridData.listScenarioRuns()).runs;
    return runs[0]?.modifications ?? [];
  });
}

for (const lang of ["en", "ja"] as const) {
  test(`a PV then a capture store shows the store's captured energy and share, and its file carries them: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    const part = (i: number) => page.locator(`[data-testid="whatif-part"][data-position="${i}"]`);
    await part(0).getByTestId("whatif-kind").selectOption("add_pv");
    await part(0).getByTestId("whatif-size_kw").fill("3000");
    await page.getByTestId("whatif-add-part").click();
    await part(1).getByTestId("whatif-kind").selectOption("add_storage");
    await part(1).getByTestId("whatif-power_kw").fill("1000");
    await part(1).getByTestId("whatif-duration_h").fill("2");

    const select = part(1).getByTestId("whatif-dispatch");
    await expect(select.locator("option")).toHaveText([
      rows["What-if, dispatch, reverse flow"]!,
      rows["What-if, dispatch, peak shave"]!,
      rows["What-if, dispatch, capture"]!,
    ]);
    await select.selectOption("capture");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const [, storage] = await newestModifications(page);
    expect(storage).toMatchObject({ type: "add_storage", power_kw: 1000, duration_h: 2, dispatch: "capture" });

    const store = page.locator('[data-testid="whatif-part-result"][data-position="1"]');
    await expect(store).toHaveAttribute("data-type", "add_storage");
    const energy = store.locator('[data-testid="whatif-part-kpi"][data-kpi="captured_energy_kwh"]');
    const share = store.locator('[data-testid="whatif-part-kpi"][data-kpi="captured_share"]');
    await expect(energy.locator("th")).toHaveText(rows["What-if, kpi, captured_energy_kwh"]!);
    await expect(energy.locator("td")).toHaveText(new RegExp(`^\\d[\\d,.]* ${rows["What-if, unit, energy"]!}$`));
    await expect(share.locator("th")).toHaveText(rows["What-if, kpi, captured_share"]!);
    await expect(share.locator("td")).toHaveText(/^\d[\d,.]*%$/);
    await expect(store).not.toContainText(/best|fits|recommended|hosting capacity/i);

    const [csv] = await Promise.all([page.waitForEvent("download"), page.getByTestId("whatif-download-csv").click()]);
    const text = readFileSync((await csv.path())!, "utf-8");
    expect(text).toContain('"part2.captured_energy_kwh"');
    expect(text).toContain('"part2.captured_share"');
    expect(text).toContain(rows["What-if, kpi, captured_energy_kwh"]!);
  });
}
