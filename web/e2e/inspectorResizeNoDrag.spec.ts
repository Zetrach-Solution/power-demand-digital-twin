import { expect, test } from "./base";

// WCAG 2.2 SC 2.5.7 (Dragging Movements): the inspector resizes without a drag, by the keyboard alone (the WAI-ARIA Window Splitter pattern) and by single clicks on the splitter,
// which step through the narrowest, the default and the widest width. Walked on the development harness page (src/shell/Harness.tsx) at 1440, where the default is 288 px.

test.use({ viewport: { width: 1440, height: 900 } });
test.beforeEach(({ page }, info) => {
  test.skip(
    info.project.name !== "desktop",
    "the splitter is the desktop's; a tablet has a drawer and a phone a sheet",
  );
  return page.addInitScript(() => {
    try {
      for (const k of Object.keys(localStorage)) if (k.startsWith("pgdt.inspector")) localStorage.removeItem(k);
    } catch {
      /* not available */
    }
  });
});

const inspectorWidth = async (page: import("@playwright/test").Page) =>
  Math.round((await page.getByTestId("dock-inspector").boundingBox())!.width);

test("the splitter is a focusable window splitter with its value, and the keyboard alone resizes the inspector", async ({
  page,
}) => {
  await page.goto("/__slots?dock=1");
  const splitter = page.getByRole("separator", { name: "Resize the inspector" });
  await expect(splitter).toHaveAttribute("aria-orientation", "vertical");
  await expect(splitter).toHaveAttribute("aria-valuemin", "280");
  await expect(splitter).toHaveAttribute("aria-valuemax", "560");
  await expect(splitter).toHaveAttribute("aria-valuenow", "288");
  // Reached by Tab like any control, not only by a script's focus().
  for (let i = 0; i < 40 && !(await splitter.evaluate((e) => e === document.activeElement)); i++)
    await page.keyboard.press("Tab");
  await expect(splitter).toBeFocused();
  await page.keyboard.press("ArrowLeft");
  expect(await inspectorWidth(page)).toBe(304);
  await page.keyboard.press("End");
  expect(await inspectorWidth(page)).toBe(560);
  await page.keyboard.press("Home");
  expect(await inspectorWidth(page)).toBe(280);
  await expect(splitter).toHaveAttribute("aria-valuenow", "280");
});

test("single clicks on the splitter step the inspector through its widths, and the map follows", async ({ page }) => {
  await page.goto("/__slots?dock=1");
  const splitter = page.getByTestId("dock-splitter");
  expect(await inspectorWidth(page)).toBe(288);
  // Each click is read where the splitter is now (it moves with the width); the step lands once the double-click interval has passed.
  for (const want of [560, 280, 288]) {
    const box = (await splitter.boundingBox())!;
    await page.mouse.click(box.x + box.width / 2, box.y + box.height / 2);
    await expect.poll(() => inspectorWidth(page)).toBe(want);
  }
  await expect(splitter).toHaveAttribute("aria-valuenow", "288");
  const dock = Math.round((await page.getByTestId("inspector-dock").boundingBox())!.width);
  const map = Math.round((await page.getByTestId("dock-map").boundingBox())!.width);
  expect(map + 7 + 288).toBe(dock);
});

test("a press that jitters less than 4 px is still a click, not a drag", async ({ page }) => {
  await page.goto("/__slots?dock=1");
  const box = (await page.getByTestId("dock-splitter").boundingBox())!;
  const x = box.x + box.width / 2;
  const y = box.y + box.height / 2;
  await page.mouse.move(x, y);
  await page.mouse.down();
  await page.mouse.move(x - 2, y);
  await page.mouse.up();
  await expect.poll(() => inspectorWidth(page)).toBe(560);
});

test("a double-click still resets to the default, and does not step the width first", async ({ page }) => {
  await page.goto("/__slots?dock=1");
  const splitter = page.getByTestId("dock-splitter");
  await splitter.focus();
  await page.keyboard.press("End");
  expect(await inspectorWidth(page)).toBe(560);
  await splitter.dblclick();
  expect(await inspectorWidth(page)).toBe(288);
  // No step is left pending to land after the reset.
  await page.waitForTimeout(400);
  expect(await inspectorWidth(page)).toBe(288);
});
