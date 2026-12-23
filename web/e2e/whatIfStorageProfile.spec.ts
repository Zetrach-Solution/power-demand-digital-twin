import { readFileSync } from "node:fs";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The storage operating profile in the hourly file (#1832): a member runs added storage and saves the run's hours. The file's column row names
// storage_kw and storage_soc_kwh, the year's positive storage_kw summed is the tab's "What-if, kpi, charged_energy_kwh" figure at the precision the tab
// shows it, and every storage_soc_kwh lies between 0 and the store's capacity. Desktop and phone, English and Japanese. The fixture's figures are
// synthetic: the test reads the tab and the file, never a typed figure.

const POWER_KW = 2000;
const DURATION_H = 4;

const data = createFixtureData("member");
/** A station the fixture gives a load headroom value, as the What-if spec picks one. */
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

/** Puts a signed-in account with one organisation into the page's session, as a finished login does. */
async function signInWithOrganisation(page: Page) {
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    m.setSignedIn({ account: "Test User", organisation: "fixture-org", signOut: async () => undefined });
  });
}

for (const lang of ["en", "ja"] as const)
  test(`a storage run's hourly file gives its operating profile, charging the tab's charged energy within the capacity: ${lang}`, async ({
    page,
  }) => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-kind").selectOption("add_storage");
    await page.getByTestId("whatif-power_kw").fill(String(POWER_KW));
    await page.getByTestId("whatif-duration_h").fill(String(DURATION_H));
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const charged = page.locator('[data-testid="whatif-kpi"][data-kpi="charged_energy_kwh"]');
    await expect(charged.locator("th")).toHaveText(rows["What-if, kpi, charged_energy_kwh"]!);
    const shown = Number((await charged.getByTestId("whatif-scenario").innerText()).replace(/[^0-9]/g, ""));
    expect(shown).toBeGreaterThan(0);

    const [file] = await Promise.all([
      page.waitForEvent("download"),
      page.getByTestId("whatif-download-hourly").click(),
    ]);
    const lines = readFileSync((await file.path())!, "utf-8")
      .replace(String.fromCharCode(0xfeff), "")
      .split("\r\n")
      .filter((l) => l && !l.startsWith("# "));
    const head = lines[0]!.split(",");
    expect(head.slice(-2)).toEqual(["storage_kw", "storage_soc_kwh"]);
    const [flowAt, socAt] = [head.indexOf("storage_kw"), head.indexOf("storage_soc_kwh")];
    const cells = lines.slice(1).map((l) => l.split(","));
    expect(cells).toHaveLength(8760);
    const sum = cells.reduce((s, c) => s + Math.max(Number(c[flowAt]), 0), 0);
    expect(Math.round(sum)).toBe(shown);
    const soc = cells.map((c) => Number(c[socAt]));
    expect(soc.every((v) => v >= 0 && v <= POWER_KW * DURATION_H)).toBe(true);
    expect(Math.max(...soc)).toBeGreaterThan(0);
    await expect(page.getByTestId("whatif-download-failed")).toHaveCount(0);
  });
