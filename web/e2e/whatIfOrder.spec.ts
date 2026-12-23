import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// The What-if form blocks an order of parts the API refuses (#1857) and names the part and the rule before Run is pressed: an added PV after a peak-shaving
// store, a capture store left with no added PV above it, and a second capture store. Run stays focusable and described, Enter moves the focus to the select
// to change, and the order moved runs. Desktop and phone, English and Japanese; the setup is whatIfSubmitReason.spec.ts's.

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

const part = (page: Page, i: number) => page.locator(`[data-testid="whatif-part"][data-position="${i}"]`);

/** Sets the part at `i` to a kind with in-range sizes, and a store's dispatch; adds the part first when the form has fewer. */
async function setPart(page: Page, i: number, kind: "add_pv" | "add_load" | "add_storage", dispatch?: string) {
  if ((await page.getByTestId("whatif-part").count()) <= i) await page.getByTestId("whatif-add-part").click();
  const p = part(page, i);
  await p.getByTestId("whatif-kind").selectOption(kind);
  if (kind === "add_storage") {
    await p.getByTestId("whatif-power_kw").fill("300");
    await p.getByTestId("whatif-duration_h").fill("2");
    if (dispatch) await p.getByTestId("whatif-dispatch").selectOption(dispatch);
  } else await p.getByTestId("whatif-size_kw").fill("2000");
}

const ORDERS = [
  {
    rule: "What-if, order, pv after store",
    at: 1,
    control: "whatif-kind",
    build: async (page: Page) => {
      await setPart(page, 0, "add_storage", "peak_shave");
      await setPart(page, 1, "add_pv");
    },
    move: (page: Page) => part(page, 0).getByTestId("whatif-dispatch").selectOption("reverse_flow"),
  },
  {
    rule: "What-if, order, capture without pv",
    at: 1,
    control: "whatif-dispatch",
    build: async (page: Page) => {
      await setPart(page, 0, "add_pv");
      await setPart(page, 1, "add_storage", "capture");
      await part(page, 0).getByTestId("whatif-kind").selectOption("add_load");
      // The select keeps the member's choice, so it shows what the request would send.
      await expect(part(page, 1).getByTestId("whatif-dispatch")).toHaveValue("capture");
    },
    move: (page: Page) => part(page, 0).getByTestId("whatif-kind").selectOption("add_pv"),
  },
  {
    rule: "What-if, order, second capture",
    at: 2,
    control: "whatif-dispatch",
    build: async (page: Page) => {
      await setPart(page, 0, "add_pv");
      await setPart(page, 1, "add_storage", "capture");
      await setPart(page, 2, "add_storage", "capture");
    },
    move: (page: Page) => part(page, 2).getByTestId("whatif-dispatch").selectOption("peak_shave"),
  },
] as const;

for (const lang of ["en", "ja"] as const)
  test.describe(`the What-if form blocks an order of parts the API refuses: ${lang}`, () => {
    test.beforeEach(() => {
      test.skip(test.info().project.name === "tablet", "desktop and phone carry the tab's two layouts");
    });
    const rows = SERVED_COPY.headroom![lang]!;
    const lead = rows["What-if, submit, order"]!.split("{problems}")[0]!;

    for (const order of ORDERS)
      test(`${order.rule}: named on Run, Enter focuses the select, the order moved runs`, async ({ page }, info) => {
        await openTab(page, lang);
        await order.build(page);
        const run = page.getByTestId("whatif-submit");
        const reason = page.getByTestId("whatif-submit-reason");
        await expect(run).toHaveAttribute("aria-disabled", "true");
        await expect(reason).toContainText(lead);
        await expect(reason).toContainText(
          `${rows["What-if, part"]!.replace("{n}", String(order.at + 1))} ${rows[order.rule]!}`,
        );
        const id = await reason.getAttribute("id");
        await expect(run).toHaveAttribute("aria-describedby", new RegExp(`(^| )${id}( |$)`));
        const control = part(page, order.at).getByTestId(order.control);
        await expect(control).toHaveAttribute("aria-invalid", "true");
        await info.attach(`reason ${lang} ${order.rule}`, {
          body: await page.getByTestId("whatif-form").screenshot(),
          contentType: "image/png",
        });
        await run.focus();
        await page.keyboard.press("Enter");
        await expect(control).toBeFocused();
        expect(page.url()).not.toContain("run=");
        await order.move(page);
        await expect(reason).toHaveCount(0);
        await run.click();
        await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", {
          timeout: 30_000,
        });
      });

    test("axe finds no violation on the form with an order's reason shown", async ({ page }) => {
      await openTab(page, lang);
      await ORDERS[0].build(page);
      await expect(page.getByTestId("whatif-submit-reason")).toBeVisible();
      const result = await new AxeBuilder({ page })
        .include('[data-testid="whatif-form"]')
        .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
        .analyze();
      expect(result.violations).toEqual([]);
    });
  });
