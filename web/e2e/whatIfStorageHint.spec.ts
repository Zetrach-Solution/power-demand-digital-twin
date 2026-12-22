import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The What-if tab's storage sizing hint (#1585) on the fixture's scenario routes: a member runs a flat added load and, under the result, reads the battery
// power, energy, hours at full power and round-trip efficiency as a short table, with the caveat that the rule charges from the grid and is not a connection
// study. English and Japanese; axe finds nothing serious.

const data = createFixtureData("member");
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

for (const lang of ["en", "ja"] as const)
  test(`a member runs a flat added load and reads the storage sizing hint: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name !== "desktop", "one layout carries the view");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill("5000");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const hint = page.getByTestId("whatif-storage-hint");
    await expect(hint.locator("h4")).toHaveText(rows["What-if, storage hint"]!);
    const table = hint.getByTestId("whatif-storage-hint-table");
    await expect(table.locator("th")).toHaveText(
      ["power", "energy", "duration", "efficiency"].map((k) => rows[`What-if, storage hint, ${k}`]!),
    );
    await expect(table.locator("tbody td")).toHaveCount(4);
    await expect(hint.getByTestId("whatif-storage-hint-caveat")).toHaveText(rows["What-if, storage hint, caveat"]!);
    for (const other of ["none", "short", "beyond"])
      await expect(hint.getByTestId(`whatif-storage-hint-${other}`)).toHaveCount(0);
    await expect(hint.getByRole("button")).toHaveCount(0);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="whatif"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa"])
      .analyze();
    expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
  });
