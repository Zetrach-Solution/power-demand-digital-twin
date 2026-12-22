import type { Page } from "@playwright/test";
import { expect, test } from "./base";
import { monthBarBox, open } from "./helpers";

// WCAG 2.2 SC 2.5.7 Dragging Movements (#1592, epic #1398): the time window is set by a single pointer without a drag. A tap on the year track moves the window's nearer end to the
// tapped hour, as a press on the rail of a multi-thumb range slider moves the nearer thumb. Every press here is one `mouse.click`: no `mouse.down`/`move` and no key. Each press
// lies clear of the handles' targets (44 px below 1100 px), measured as phoneTimeSheet.spec.ts measures them, so it lands on the track and not on a handle.

const HOURS = 8760;

const ends = async (page: Page) =>
  Promise.all(
    ["window-start", "window-end"].map(async (id) => Number(await page.getByTestId(id).getAttribute("aria-valuenow"))),
  ) as Promise<[number, number]>;

/** The handles' targets as drawn, in order. */
const handleBoxes = async (page: Page) =>
  Promise.all(["window-start", "window-end"].map(async (id) => (await page.getByTestId(id).boundingBox())!));

/** Taps the track at `x` (a client x, or a fraction of the track when under 1) and returns the hour under it and one track pixel's hours. */
const tap = async (page: Page, at: number) => {
  const box = await monthBarBox(page);
  const x = at < 1 ? box.x + box.width * at : at;
  for (const h of await handleBoxes(page))
    expect(x < h.x || x > h.x + h.width, `the press at ${x} lies clear of the handle at ${h.x}-${h.x + h.width}`).toBe(
      true,
    );
  await page.mouse.click(x, box.y + box.height / 2);
  return { hour: ((x - box.x) / box.width) * (HOURS - 1), pixel: (HOURS - 1) / box.width };
};

test("(a) from the whole year, a tap at three quarters of the track moves the end there", async ({ page }) => {
  await open(page, "/map?lang=en");
  const { hour, pixel } = await tap(page, 0.75);
  await expect.poll(async () => Math.abs((await ends(page))[1] - hour)).toBeLessThanOrEqual(pixel);
  expect((await ends(page))[0]).toBe(0);
  await expect.poll(() => new URL(page.url()).searchParams.get("window")).toMatch(/^0,\d+$/);
});

test("(b) a tap before the window moves its start; a tap inside it, nearer the end, moves the end inward", async ({
  page,
}) => {
  await open(page, "/map?lang=en&window=3000,5000");
  const first = await tap(page, 0.1);
  await expect.poll(async () => Math.abs((await ends(page))[0] - first.hour)).toBeLessThanOrEqual(first.pixel);
  expect((await ends(page))[1]).toBe(5000);
  // 4,000 lies inside the window, nearer its end, and a thousand hours clear of the end's handle.
  const second = await tap(page, 4000 / (HOURS - 1));
  await expect.poll(async () => Math.abs((await ends(page))[1] - second.hour)).toBeLessThanOrEqual(second.pixel);
  const [from, to] = await ends(page);
  expect(to).toBeLessThan(5000);
  expect(Math.abs(from - first.hour)).toBeLessThanOrEqual(first.pixel);
});

test("(c) a tap 2 px beside the start of a short window moves the start and leaves the window a day long at least", async ({
  page,
}) => {
  await open(page, "/map?lang=en&window=3000,3030");
  await monthBarBox(page);
  const [start] = await handleBoxes(page);
  await tap(page, start!.x - 2);
  await expect.poll(async () => (await ends(page))[0]).toBeLessThan(3000);
  const [from, to] = await ends(page);
  expect(to).toBe(3030);
  expect(to - from + 1).toBeGreaterThanOrEqual(24);
});
