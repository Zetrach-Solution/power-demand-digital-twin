import { readFileSync } from "node:fs";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The What-if tab's hourly file (#1650): a member runs a flat added load at a station, the run succeeds and its hours are served, and "What-if, download, hourly"
// saves every served station's year as one CSV under the name the data side gives it, its header from the copy rows. Desktop and phone, English and Japanese.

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
  test(`a member downloads a succeeded run's hours as one CSV under the route's name: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill("3000");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const button = page.getByTestId("whatif-download-hourly");
    await expect(button).toHaveText(rows["What-if, download, hourly"]!);
    const [file] = await Promise.all([page.waitForEvent("download"), button.click()]);
    const named = /^pddt_whatif_hourly_[A-Za-z0-9_-]+_(\d{4}-\d{2}-\d{2})_[0-9a-f]{8}\.csv$/.exec(
      file.suggestedFilename(),
    );
    expect(named, file.suggestedFilename()).not.toBeNull();
    const lines = readFileSync((await file.path())!, "utf-8")
      .replace(String.fromCharCode(0xfeff), "")
      .split("\r\n");
    expect(lines[0]).toBe(`# ${rows["What-if, file, title"]!.replace("{built}", named![1]!)}`);
    expect(lines.find((l) => !l.startsWith("# "))).toBe(
      "station_key,hour_jst,net_flow_without_project_kw,net_flow_with_project_kw,net_flow_change_kw,demand_change_kw,pv_change_kw,pv_curtailed_kw,load_curtailed_kw,storage_kw,storage_soc_kwh",
    );
    await expect(page.getByTestId("whatif-download-failed")).toHaveCount(0);
  });
