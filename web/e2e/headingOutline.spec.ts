import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { open, show, signInWithOrganisation } from "./helpers";

// Every page has one level-1 heading, the page's name, under an outline that skips no level (WCAG 2.2 SC 1.3.1 and SC 2.4.6, technique G141; #1778). A member who moves by
// headings with a screen reader (the 1 key in NVDA and JAWS, the VoiceOver rotor) lands on the page's start. The heading's name is the tab title's page part, which the top
// bar writes (documentTitle.ts). axe's three heading rules are best-practice rules, so a11y.spec.ts, which keeps WCAG-tagged findings only, never runs them: they run here, at any impact.

const PAGES = [
  "/",
  "/map",
  "/map?layer=headroom",
  "/data",
  "/data/stations",
  "/monitoring",
  "/docs/about",
  "/docs/method",
  "/docs/sources",
];

async function outline(page: Page, label: string) {
  await expect.poll(() => page.title(), { message: label }).toContain(" · ");
  const name = (await page.title()).split(" · ")[0]!;
  const h1 = page.locator("h1");
  await expect(h1, label).toHaveCount(1);
  await expect(h1, label).toHaveAccessibleName(name);
  const result = await new AxeBuilder({ page })
    .withRules(["page-has-heading-one", "heading-order", "empty-heading"])
    .analyze();
  const found = result.violations.map(
    (v) => `${v.id} (${v.impact}): ${v.nodes.map((n) => `${n.target.join(" ")} ${n.html}`).join(" | ")}`,
  );
  expect(found, `${label}\n${found.join("\n")}`).toEqual([]);
}

for (const lang of ["en", "ja"] as const) {
  for (const path of PAGES)
    test(`one h1, the page's name, and no skipped level: ${path}, ${lang}`, async ({ page }) => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the two layouts");
      await page.goto(`${path}${path.includes("?") ? "&" : "?"}lang=${lang}`);
      if (path.startsWith("/map")) await expect(page.getByTestId("map-region")).toBeVisible();
      else await expect(page.locator("main h2").first()).toBeVisible();
      await page.waitForTimeout(500);
      await outline(page, `${path} ${lang}`);
    });

  test(`one h1 and no skipped level with a station selected and the What-if tab open: ${lang}`, async ({ page }) => {
    test.skip(test.info().project.name === "tablet", "desktop and phone carry the two layouts");
    await open(page, `/map?layer=headroom&lang=${lang}`);
    await show(page, "display");
    await page.waitForTimeout(500);
    await outline(page, `station ${lang}`);
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await expect(page.getByTestId("inspector-body")).toHaveAttribute("data-tab", "whatif");
    await page.waitForTimeout(500);
    await outline(page, `what-if ${lang}`);
  });
}
