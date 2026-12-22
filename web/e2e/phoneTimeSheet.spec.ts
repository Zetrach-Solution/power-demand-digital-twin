import { expect, test } from "./base";
import { open, show } from "./helpers";
import { SERVED_COPY } from "../src/data/strings.served";

// The time panel opened inside the phone's sheet (Designer, Zetrach-Solution/power-grid-dt-history#1538 follow-up), with a window set: the sheet's time row above it carries play, the cursor's date and hour,
// and the way back to the whole year, so the panel leaves out its own play button, cursor date and text reset, and keeps the rest (the slider, the month bar and the window's
// label). A wide screen's panel keeps all of them.

const row = (lang: "en" | "ja", key: string) => SERVED_COPY["workbench-controls"]![lang]![key]!;

for (const lang of ["en", "ja"] as const) {
  test(`at 390 x 844 in ${lang} the time panel in the sheet leaves out the play button, the cursor date and the text reset that the row above carries`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "the size is set by the test; one project runs it");
    await page.setViewportSize({ width: 390, height: 844 });
    await open(page, `/map?lang=${lang}&window=1000,1200`);
    await show(page, "time");
    const panel = page.getByTestId("time-region");
    await expect(panel).toBeVisible();
    // The row carries them, once.
    await expect(page.getByTestId("phone-play")).toBeVisible();
    await expect(page.getByTestId("phone-hour")).toBeVisible();
    await expect(page.getByTestId("phone-hour")).toHaveAttribute("aria-expanded", "true");
    expect((await page.getByTestId("phone-hour").innerText()).trim().length).toBeGreaterThan(0);
    await expect(page.getByTestId("phone-window-reset")).toBeVisible();
    // The panel does not repeat them.
    for (const name of [row(lang, "Playback button"), row(lang, "Pause button")])
      await expect(panel.getByRole("button", { name, exact: true })).toHaveCount(0);
    await expect(panel.getByTestId("cursor-text")).toHaveCount(0);
    await expect(panel.getByTestId("window-reset")).toHaveCount(0);
    // And keeps the rest: the window is still named under the month bar.
    await expect(panel.getByTestId("window-label")).toBeVisible();
    await expect(panel.getByTestId("cursor-slider")).toBeAttached();
    // The brushable track is the panel's, once; the row above draws a read-only indicator of the year (#1461).
    await expect(page.getByTestId("phone-time-row").getByTestId("phone-year-indicator")).toBeVisible();
    await expect(page.getByTestId("window-track-bed")).toHaveCount(1);
    await expect(panel.getByTestId("window-track-bed")).toBeAttached();
    // One play control on the screen in all.
    await expect(page.getByRole("button", { name: row(lang, "Playback button"), exact: true })).toHaveCount(1);
  });

  test(`at 1440 x 900 in ${lang} the time panel keeps its own play button, cursor date and text reset`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "the size is set by the test; one project runs it");
    await page.setViewportSize({ width: 1440, height: 900 });
    await open(page, `/map?lang=${lang}&window=1000,1200`);
    const panel = page.getByTestId("time-region");
    await expect(panel).toBeVisible();
    await expect(panel.getByRole("button", { name: row(lang, "Playback button"), exact: true })).toBeVisible();
    await expect(panel.getByTestId("cursor-text")).toBeVisible();
    await expect(panel.getByTestId("window-reset")).toBeVisible();
    await expect(page.getByTestId("phone-time-row")).toHaveCount(0);
  });

  // #1461: with a window set, the row's track narrowed to under 30 px beside the reset and the handles' 44 px targets covered it. The window is brushed on the
  // expanded panel's full-width track (the mini player and expanded player pattern), and the row draws a read-only indicator.
  test(`at 375 x 812 in ${lang} the window is brushed on the time panel's full-width track, clear of the handles`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "phone", "the phone project's 375 x 812");
    await open(page, `/map?lang=${lang}&window=1000,1200`);
    await show(page, "time");
    const panel = page.getByTestId("time-region");
    const bed = panel.getByTestId("window-track-bed");
    await expect(page.getByTestId("phone-time-row").getByTestId("window-track-bed")).toHaveCount(0);
    await expect(bed).toHaveCount(1);
    await bed.scrollIntoViewIfNeeded();
    const box = (await bed.boundingBox())!;
    expect(box.width).toBeGreaterThanOrEqual(0.8 * page.viewportSize()!.width);
    const handles = await Promise.all(
      ["window-start", "window-end"].map(async (id) => (await panel.getByTestId(id).boundingBox())!),
    );
    const covered = handles.reduce(
      (sum, h) => sum + Math.max(0, Math.min(h.x + h.width, box.x + box.width) - Math.max(h.x, box.x)),
      0,
    );
    expect(covered).toBeLessThan(box.width / 2);
    // The widest stretch of the track clear of the handles' targets.
    const [l, r] = [
      [box.x, handles[0]!.x],
      [handles[0]!.x + handles[0]!.width, handles[1]!.x],
      [handles[1]!.x + handles[1]!.width, box.x + box.width],
    ].reduce((best, g) => (g[1]! - g[0]! > best[1]! - best[0]! ? g : best));
    const y = box.y + box.height / 2;
    await page.mouse.dblclick((l! + r!) / 2, y);
    await expect(panel).toHaveAttribute("data-window", "");
    await page.mouse.move(box.x + box.width * 0.2, y);
    await page.mouse.down();
    await page.mouse.move(box.x + box.width * 0.6, y, { steps: 8 });
    await page.mouse.up();
    await expect(panel).toHaveAttribute("data-window", /^\d+,\d+$/);
  });
}
