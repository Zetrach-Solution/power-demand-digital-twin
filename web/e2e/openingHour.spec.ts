import { SERVED_COPY } from "../src/data/strings.served";
import { expect, test } from "./base";
import { brushYear, cursorHour, open, setSlider, timeOnPhone } from "./helpers";

// The opening hour on the time card (acceptance 7(i) of docs/design/spec-one-fact-one-place.md): one button after the hour label; marked current at the opening hour with the short tooltip;
// away from it a press returns the cursor, keeps the window, and the tooltip is the "after the cursor moves" row; tap opens, Escape closes with the focus back on the button.
const copy = (lang: "en" | "ja", key: string) => SERVED_COPY["grid-web"]![lang]![key]!;

for (const lang of ["en", "ja"] as const)
  test(`the opening-hour button is current at the opening hour, returns the cursor from elsewhere and keeps the window: ${lang}`, async ({
    page,
  }) => {
    await open(page, `/map?lang=${lang}`);
    await timeOnPhone(page);
    const button = page.getByTestId("opening-hour-button");
    await expect(button).toHaveAccessibleName(copy(lang, "Opening, button"));
    await expect(button).toHaveAttribute("aria-pressed", "true");
    const home = await cursorHour(page);

    await button.click();
    await expect(page.getByTestId("opening-hour-tip")).toHaveText(copy(lang, "Opening, short"));
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("opening-hour-tip")).toHaveCount(0);
    await expect(button).toBeFocused();

    // A window is set, then the cursor moves inside it.
    await brushYear(page, 0.2, 0.6);
    const win = await page.getByTestId("time-region").getAttribute("data-window");
    expect(win).toBeTruthy();
    await setSlider(page, 2000);
    await expect(button).toHaveAttribute("aria-pressed", "false");
    await expect(button).toHaveAccessibleDescription(copy(lang, "Opening, return"));

    await button.click();
    await expect(page.getByTestId("opening-hour-tip")).toHaveText(copy(lang, "Opening, short"));
    expect(await cursorHour(page)).toBe(home);
    await expect(button).toHaveAttribute("aria-pressed", "true");
    // The window stays where it was set; a window that does not hold the opening hour moves the cursor to its nearest end, which the press does not undo.
    expect(await page.getByTestId("time-region").getAttribute("data-window")).toBe(win);
  });

// The tip is drawn in the document body, outside the element that carries the theme: it is in the theme on screen, the colours of the time card it belongs to.
test("the opening-hour tip is in the theme on screen", async ({ page }) => {
  await open(page, "/map?lang=en");
  await timeOnPhone(page);
  await page.getByTestId("opening-hour-button").click();
  const tip = page.getByTestId("opening-hour-tip");
  await expect(tip).toBeVisible();
  const frame = await page.getByTestId("control-frame").getAttribute("data-theme");
  await expect(tip).toHaveAttribute("data-theme", frame ?? "");
  const colours = await page.evaluate(() => {
    const tipEl = document.querySelector('[data-testid="opening-hour-tip"]')!;
    const card = document.querySelector('[data-testid="time-region"]')!;
    return { tip: getComputedStyle(tipEl).backgroundColor, card: getComputedStyle(card).backgroundColor };
  });
  expect(colours.tip, "the tip's ground is the time card's").toBe(colours.card);
});
