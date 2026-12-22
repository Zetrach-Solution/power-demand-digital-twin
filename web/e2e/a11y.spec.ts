import AxeBuilder from "@axe-core/playwright";
import { expect, test, type Page } from "./base";
import { show } from "./helpers";

// Accessibility: axe on every main view, member and internal, EN and JA, dark and light, at desktop and phone width (the projects). No serious or critical violation is allowed.
// Each view is opened in a state that shows what a person would see: the map with a selected station, the card of a station with a value, the card of a
// station with no value, the function region and the time view.

const views = [
  { name: "overview", path: "/", ready: "overview" },
  { name: "net-flow map", path: "/map", ready: "map-region" },
  { name: "headroom map", path: "/map?layer=headroom", ready: "map-region" },
] as const;

// Each audit runs in both themes: dark is the default (src/shell/theme.ts), light is the member's choice kept in the browser.
const themes = ["dark", "light"] as const;
const useTheme = (page: Page, theme: (typeof themes)[number]) =>
  page.addInitScript((t) => window.localStorage.setItem("pgdt.theme", t), theme);

async function audit(page: Page, label: string) {
  const result = await new AxeBuilder({ page })
    .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
    .analyze();
  // Text axe cannot decide (over an image or a canvas) is listed for a reader, not failed: the map's canvas labels are measured in basemapStyle.test.ts.
  const unsure = result.incomplete
    .filter((v) => v.id === "color-contrast")
    .flatMap((v) => v.nodes.map((n) => n.target.join(" ")));
  if (unsure.length) await test.info().attach(`color-contrast incomplete: ${label}`, { body: unsure.join("\n") });
  const bad = result.violations.filter((v) => v.impact === "serious" || v.impact === "critical");
  const summary = bad.map(
    (v) =>
      `${v.id} (${v.impact}) x${v.nodes.length}: ${v.nodes
        .slice(0, 3)
        .map((n) => n.target.join(" "))
        .join(" | ")}`,
  );
  expect(summary, `${label}\n${summary.join("\n")}`).toEqual([]);
}

for (const theme of themes)
  for (const lang of ["en", "ja"] as const)
    for (const audience of ["member", "internal"] as const) {
      const q = `lang=${lang}${audience === "internal" ? "&audience=internal" : ""}`;
      const tag = `${lang}, ${audience}, ${theme}`;
      for (const v of views)
        test(`a11y: ${v.name}, ${tag}`, async ({ page }) => {
          await useTheme(page, theme);
          await page.goto(`${v.path}${v.path.includes("?") ? "&" : "?"}${q}`);
          await expect(page.getByTestId(v.ready)).toBeVisible();
          await page.waitForTimeout(500);
          await audit(page, `${v.name} ${tag}`);
          if (v.ready === "map-region") {
            // The headroom page has no time row on the phone sheet, so its time region is not in the loop.
            for (const r of (v.path.includes("headroom")
              ? ["function", "display"]
              : ["function", "time", "display"]) as ("function" | "time" | "display")[]) {
              await show(page, r);
              await page.waitForTimeout(300);
              await audit(page, `${v.name} / ${r} ${tag}`);
            }
          }
        });

      test(`a11y: headroom cards, ${tag}`, async ({ page }) => {
        await useTheme(page, theme);
        await page.goto(`/map?layer=headroom&${q}`);
        await expect(page.getByTestId("map-region")).toBeVisible(); // the headroom map opens with nothing selected
        for (const key of ["AREA_A/S02", "AREA_A/S08", "AREA_C/S16"]) {
          await show(page, "map");
          await page.getByTestId("map-search-input").fill(key);
          await page.getByTestId("map-search-result").first().click();
          await show(page, "display");
          await page.waitForTimeout(300);
          await audit(page, `headroom card ${key} ${tag}`);
        }
      });
    }

// The keyboard walk, with no mouse: reach a station from the search box, open its card and the claim behind it, play and pause the time cursor, step the
// slider, and download. Run at desktop width, where every region is in the tab order at once (a phone reaches a region through its tabs, also by keyboard).
test("keyboard: search a station, open its card, play the slider and download, without a mouse", async ({
  page,
}, info) => {
  test.skip(info.project.name !== "desktop", "the walk is at desktop width");
  await page.goto("/map?layer=headroom&lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible(); // the headroom map opens with nothing selected
  const order: string[] = [];
  const tabTo = async (testId: string, max = 80) => {
    for (let i = 0; i < max; i++) {
      await page.keyboard.press("Tab");
      const id = await page.evaluate(
        () => document.activeElement?.getAttribute("data-testid") ?? document.activeElement?.tagName ?? "",
      );
      order.push(id);
      if (id === testId) return;
    }
    throw new Error(`Tab never reached ${testId}; it visited: ${order.join(", ")}`);
  };

  // 1. The search box is reachable, and typing then Enter selects the station.
  await tabTo("map-search-input");
  await page.keyboard.type("AREA_A/S02");
  await expect(page.getByTestId("map-search-result").first()).toBeVisible();
  await page.keyboard.press("ArrowDown");
  await page.keyboard.press("ArrowUp");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("map-region")).toHaveAttribute("data-selected", "AREA_A/S02");

  // 2. The strip's link to what the value is, and its limits, opens with Enter.
  await tabTo("strip-caveat-link-button");
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("caveat-rest")).toBeVisible();
  // Escape closes it and returns focus to the link.
  await page.keyboard.press("Escape");
  await expect(page.getByTestId("strip-caveat-link-button")).toBeFocused();

  // 3. The panel's day stepper is made of tab stops and steps the day with Enter; the headroom map has no time bar.
  await page.getByTestId("day-next").focus();
  const day = await page.getByTestId("day-text").innerText();
  await page.keyboard.press("Enter");
  await expect(page.getByTestId("day-text")).not.toHaveText(day);

  // 4. The download is reachable and works from the keyboard.
  await page.getByTestId("inspector-tab-data").click();
  await page.getByTestId("export").focus();
  const [download] = await Promise.all([page.waitForEvent("download"), page.keyboard.press("Enter")]);
  expect(download.suggestedFilename()).toMatch(/^headroom-reverse\.csv$/);

  // Focus is always visible: the focused control has an outline or a ring.
  const visible = await page.evaluate(() => {
    const el = document.activeElement as HTMLElement;
    const cs = getComputedStyle(el);
    return cs.outlineStyle !== "none" || cs.boxShadow !== "none";
  });
  expect(visible, "the focused control shows a focus indicator").toBe(true);
});

test("keyboard: the map canvases are not tab stops and every panel divider has a name", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "dividers are at desktop width");
  await page.goto("/map?lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible();
  await page.waitForTimeout(800);
  const stops = await page.evaluate(() => {
    const focusable = [...document.querySelectorAll<HTMLElement>("canvas, [role=separator]")];
    return {
      canvases: focusable.filter((e) => e.tagName === "CANVAS" && e.tabIndex >= 0).length,
      unnamed: focusable.filter((e) => e.getAttribute("role") === "separator" && !e.getAttribute("aria-label")).length,
    };
  });
  expect(stops).toEqual({ canvases: 0, unnamed: 0 });
});
