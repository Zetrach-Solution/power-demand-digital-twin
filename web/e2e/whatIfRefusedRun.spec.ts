import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// A refused Run leaves the run shown read against its own parts (#1705): the headroom shares and the sensitivity curve keep the succeeded run's size, never the
// refused project's, and the refusal is cleared when another run is opened from "My scenarios". The refusal is the fixture's played quota (?scenarioSubmit=).
// Desktop and phone, English and Japanese.

const data = createFixtureData("member");
/** A station the fixture gives a load headroom value, as whatIf.spec.ts picks it. */
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

/** Puts a signed-in account with one organisation into the page's session, as whatIf.spec.ts does. */
async function signInWithOrganisation(page: Page) {
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    m.setSignedIn({ account: "Test User", organisation: "fixture-org", signOut: async () => undefined });
  });
}

for (const lang of ["en", "ja"] as const)
  test(`a refused Run leaves the shown run's result read against its own parts: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(
      page,
      `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}&scenarioSubmit=429-after-first`,
    );
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();

    await page.getByTestId("whatif-size_kw").fill("1000");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    const runId = /[?&]run=([0-9a-f-]{36})/.exec(page.url())![1]!;
    const shares = page.getByTestId("whatif-headroom").getByTestId("whatif-share");
    const size = page.locator('[data-testid="whatif-curve-point"][data-percent="100"] th');
    await expect(shares.first()).toBeVisible();
    await expect(size).toBeVisible();
    const sharesBefore = await shares.allTextContents();
    const sizeBefore = await size.textContent();

    await page.getByTestId("whatif-size_kw").fill("2000");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-refused")).toHaveText(rows["What-if, refused, quota"]!);
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded");
    await expect(shares).toHaveText(sharesBefore);
    await expect(size).toHaveText(sizeBefore!);
    for (const text of await shares.allTextContents()) expect(text).not.toMatch(/2,?000/);

    await page.getByTestId("whatif-runs").locator(`[data-testid="whatif-run"][data-run="${runId}"]`).click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    await expect(page.getByTestId("whatif-refused")).toHaveCount(0);
    await expect(shares).toHaveText(sharesBefore);
  });
