import { readFileSync } from "node:fs";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The curtailment profile in the hourly file (#1704): a member runs a flat added load on a flexible connection, large enough to be curtailed, and saves
// the run's hours. The file's column row names pv_curtailed_kw and load_curtailed_kw, and the year's load_curtailed_kw summed is the tab's
// "What-if, flexible, energy" figure at the precision the tab shows it. Desktop and phone, English and Japanese. The fixture's figures are synthetic:
// the test reads the tab and the file, never a typed figure.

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
  test(`a flexible load's hourly file gives its curtailment profile, summing to the tab's curtailed energy: ${lang}`, async ({
    page,
  }) => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill("20000");
    await page.getByTestId("whatif-connection").selectOption("flexible");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const energy = page.getByTestId("whatif-flexible-kpi").and(page.locator('[data-kpi="load_curtailed_energy_kwh"]'));
    await expect(energy.locator("th")).toHaveText(rows["What-if, flexible, energy"]!);
    const shown = Number((await energy.locator("td").innerText()).replace(/[^0-9]/g, ""));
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
    expect(head.slice(7, 9)).toEqual(["pv_curtailed_kw", "load_curtailed_kw"]);
    const load = head.indexOf("load_curtailed_kw");
    const sum = lines.slice(1).reduce((s, l) => s + Number(l.split(",")[load]), 0);
    expect(Math.round(sum)).toBe(shown);
    await expect(page.getByTestId("whatif-download-failed")).toHaveCount(0);
  });
