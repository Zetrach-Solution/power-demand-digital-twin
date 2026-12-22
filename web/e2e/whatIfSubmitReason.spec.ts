import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The What-if form says why Run cannot run (#1632): a fresh form, or a part just added, leaves an empty field that blocks Run. The button stays focusable,
// names the fields in its description, and a submit attempt marks every field in error and moves the focus to the first. Desktop and phone, English and Japanese.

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

async function openTab(page: Page, lang: "en" | "ja") {
  await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
  await show(page, "display");
  await signInWithOrganisation(page);
  await page.getByTestId("inspector-tab-whatif").click();
  await expect(page.getByTestId("whatif-form")).toBeVisible();
}

for (const lang of ["en", "ja"] as const)
  test.describe(`the What-if Run button says why it cannot run: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    });
    const rows = SERVED_COPY.headroom![lang]!;

    test("a fresh form names the empty size, and Run stays focusable", async ({ page }) => {
      await openTab(page, lang);
      const run = page.getByTestId("whatif-submit");
      const reason = page.getByTestId("whatif-submit-reason");
      await expect(run).toBeDisabled();
      await expect(reason).toBeVisible();
      await expect(reason).toContainText(rows["What-if, size"]!);
      const id = await reason.getAttribute("id");
      expect(id).toBeTruthy();
      await expect(run).toHaveAttribute("aria-describedby", new RegExp(`(^| )${id}( |$)`));
      await run.focus();
      await expect(run).toBeFocused();
    });

    test("Enter on a blocked Run starts no run, marks the empty field and moves the focus to it", async ({ page }) => {
      await openTab(page, lang);
      await page.getByTestId("whatif-submit").focus();
      await page.keyboard.press("Enter");
      const size = page.getByTestId("whatif-size_kw");
      await expect(size).toBeFocused();
      await expect(size).toHaveAttribute("aria-invalid", "true");
      await expect(page.getByTestId("whatif-range")).toBeVisible();
      expect(page.url()).not.toContain("run=");
    });

    test("a part just added is named until it is filled, then Run runs", async ({ page }) => {
      await openTab(page, lang);
      const part = (i: number) => page.locator(`[data-testid="whatif-part"][data-position="${i}"]`);
      await part(0).getByTestId("whatif-size_kw").fill("5000");
      await expect(page.getByTestId("whatif-submit-reason")).toHaveCount(0);
      await page.getByTestId("whatif-add-part").click();
      const reason = page.getByTestId("whatif-submit-reason");
      await expect(reason).toContainText(rows["What-if, part"]!.replace("{n}", "2"));
      await expect(reason).toContainText(rows["What-if, size"]!);
      await expect(reason).not.toContainText(rows["What-if, part"]!.replace("{n}", "1"));
      await part(1).getByTestId("whatif-size_kw").fill("2000");
      await expect(reason).toHaveCount(0);
      await expect(page.getByTestId("whatif-submit")).toBeEnabled();
      await page.getByTestId("whatif-submit").click();
      await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });
    });

    test("axe finds nothing serious on the blocked form", async ({ page }) => {
      await openTab(page, lang);
      await page.getByTestId("whatif-submit").focus();
      await page.keyboard.press("Enter");
      const result = await new AxeBuilder({ page })
        .include('[data-testid="whatif-form"]')
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(result.violations.filter((v) => v.impact === "serious" || v.impact === "critical")).toEqual([]);
    });
  });
