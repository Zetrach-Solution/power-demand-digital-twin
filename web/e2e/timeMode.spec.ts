import type { Page } from "@playwright/test";
import { expect, test } from "./base";
import { SERVED_COPY } from "../src/data/strings.served";
import {
  brushYear as brush,
  monthBarBox,
  open,
  openNational,
  resetByDoubleClick,
  setSlider,
  show,
  timeOnPhone,
} from "./helpers";

// The time control (docs/design/spec-time-mode.md, #320): Hour is the time mode; a drag across the month bar sets the time window, the slider runs over it,
// playback loops inside it, and Escape, a double-click or "Show the whole year" go back. The map reads the cursor only, never the window, and nothing is averaged.

const HOURS = 8760;

const windowOf = async (page: Page): Promise<[number, number] | null> => {
  const w = await page.getByTestId("time-region").getAttribute("data-window");
  if (!w) return null;
  const [from, to] = w.split(",").map(Number);
  return [from!, to!];
};

/** The slider's value, sampled in the page every 40 ms for `ms`. */
// Samples the cursor every 40 ms for `ms`, or, given `loopEnd`, until it has reached that hour and then stepped back (one full loop),
// for at most `ms`. A fixed span missed the loop on the CI pool, where Chromium draws in software and playback steps more slowly.
const sampleCursor = (page: Page, ms: number, loopEnd?: number) =>
  page.evaluate(
    async ({ ms, loopEnd }) => {
      const slider = document.querySelector<HTMLInputElement>('[data-testid="cursor-slider"]')!;
      const out: number[] = [];
      const end = performance.now() + ms;
      let reached = false;
      while (performance.now() < end) {
        const h = Number(slider.value);
        if (loopEnd !== undefined && reached && h < out[out.length - 1]!) {
          out.push(h);
          break;
        }
        if (h === loopEnd) reached = true;
        out.push(h);
        await new Promise((r) => setTimeout(r, 40));
      }
      return out;
    },
    { ms, loopEnd },
  );

// The widths the project lead walks: a laptop, a narrow tablet band, a phone. Each runs in both languages.
const WIDTHS = [
  { name: "1536", width: 1536, height: 864 },
  { name: "1045", width: 1045, height: 800 },
  { name: "390", width: 390, height: 844 },
] as const;

for (const vp of WIDTHS)
  for (const lang of ["en", "ja"] as const)
    test.describe(`at ${vp.name} px, ${lang}`, () => {
      test.beforeEach(async ({ page }, info) => {
        test.skip(info.project.name !== "desktop", "the widths are set by the test; one project runs them");
        await page.setViewportSize({ width: vp.width, height: vp.height });
      });
      const rows = SERVED_COPY["workbench-controls"]![lang]!;

      test("on load: Hour, the slider over the whole year, no window named, the month bar whole", async ({ page }) => {
        await openNational(page, `/map?lang=${lang}`);
        await timeOnPhone(page);
        // The grain is a caption, not a one-segment control (Designer, Zetrach-Solution/power-grid-dt-history#1538, ruling 2).
        await expect(page.getByTestId("time-grain")).toHaveText(rows["Time mode, hour"]!);
        await expect(page.getByTestId("time-region").getByRole("radiogroup")).toHaveCount(0);
        await expect(page.getByTestId("time-region").getByRole("radio")).toHaveCount(0);
        await expect(page.getByTestId("cursor-slider")).toBeEnabled();
        await expect(page.getByTestId("cursor-slider")).toHaveAttribute("min", "0");
        await expect(page.getByTestId("cursor-slider")).toHaveAttribute("max", String(HOURS - 1));
        await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", "");
        await expect(page.getByTestId("window-label")).toHaveCount(0);
        // The overview track is drawn at the whole year too: the span fills it and the handles sit at its ends (ruling 1).
        await expect(page.getByTestId("window-track")).toBeAttached();
        await expect(page.getByTestId("window-start")).toHaveAttribute("aria-valuenow", "0");
        await expect(page.getByTestId("window-end")).toHaveAttribute("aria-valuenow", String(HOURS - 1));
        // The phone's row thins the labels to every third month.
        await expect(page.getByTestId("year-months").locator("span")).toHaveCount(vp.width < 640 ? 4 : 12);
      });

      test("a drag across the month bar sets the window; the map and the slider's hour do not change", async ({
        page,
      }) => {
        await open(page, `/map?lang=${lang}`);
        await setSlider(page, 3000);
        const map = page.getByTestId("map-region");
        await expect(map).toHaveAttribute("data-hour", "3000");
        const mean = await map.getAttribute("data-frame-mean");
        // At the whole year the open dock's chart names the months, and the bar leaves its row out (Zetrach-Solution/power-grid-dt-history#1813); the dock's chart is a wide screen's.
        const docked = vp.width >= 1100;
        await expect(page.getByTestId("year-months")).toHaveCount(docked ? 0 : 1);
        const months = docked ? null : await page.getByTestId("year-months").innerText();
        // 30 % to 40 % of the year holds hour 3000.
        await brush(page, 0.3, 0.4);
        const w = await windowOf(page);
        expect(w).not.toBeNull();
        expect(w![0]).toBeLessThanOrEqual(3000);
        expect(w![1]).toBeGreaterThanOrEqual(3000);
        expect(w![1] - w![0] + 1).toBeGreaterThan(8 * 24);
        // The slider runs over the window, the cursor stayed where it was, and so did the map.
        await expect(page.getByTestId("cursor-slider")).toHaveAttribute("min", String(w![0]));
        await expect(page.getByTestId("cursor-slider")).toHaveAttribute("max", String(w![1]));
        await expect(page.getByTestId("cursor-slider")).toHaveValue("3000");
        await expect(map).toHaveAttribute("data-hour", "3000");
        await expect(map).toHaveAttribute("data-frame-mean", mean!);
        // The window is named, with the way back beside it.
        const prefix = rows["Window, label"]!.split("{from}")[0]!;
        await expect(page.getByTestId("window-label")).toContainText(prefix);
        // On a phone the way back is the sheet's time row's icon; the panel under it has no text reset (Designer, Zetrach-Solution/power-grid-dt-history#1538 follow-up).
        if (vp.width < 640)
          await expect(page.getByTestId("phone-window-reset")).toHaveAccessibleName(rows["Window, reset"]!);
        else await expect(page.getByTestId("window-reset")).toHaveText(rows["Window, reset"]!);
        await expect(page.getByTestId("window-track")).toBeVisible();
        // Under a window the month bar names the year's months, the same row whatever the window is.
        await expect(page.getByTestId("year-months").locator("span")).toHaveCount(vp.width < 640 ? 4 : 12);
        if (months !== null) expect(await page.getByTestId("year-months").innerText()).toBe(months);
        expect(new URL(page.url()).searchParams.get("window")).toBe(`${w![0]},${w![1]}`);
        // A second drag sets a new span of the year (the bar always shows the whole year, so the fractions are the year's), narrower than the first.
        await brush(page, 0.7, 0.95);
        const inner = await windowOf(page);
        expect(inner).not.toEqual(w);
        // The cursor lay outside the new window (which starts after it), so it moved to the window's nearest end, its start, and the map followed it.
        await expect(page.getByTestId("cursor-slider")).toHaveValue(String(inner![0]));
        await expect(map).toHaveAttribute("data-hour", String(inner![0]));
      });

      test("playback loops inside the window and never leaves it", async ({ page }) => {
        await open(page, `/map?lang=${lang}&t=1010&window=1000,1023`);
        await timeOnPhone(page);
        await expect(page.getByTestId("cursor-slider")).toHaveValue("1010");
        // The button is named Play, then Pause while it plays.
        const button = (row: "Playback button" | "Pause button") =>
          vp.width < 640
            ? page.getByTestId("phone-play")
            : page.getByTestId("cursor-bar").getByRole("button", { name: rows[row]!, exact: true });
        await button("Playback button").click();
        const seen = await sampleCursor(page, 20000, 1023);
        await button("Pause button").click();
        expect(Math.min(...seen)).toBeGreaterThanOrEqual(1000);
        expect(Math.max(...seen)).toBeLessThanOrEqual(1023);
        // It reached the window's end and came back to its start.
        expect(seen).toContain(1023);
        expect(seen.some((h, i) => i > 0 && h < seen[i - 1]!)).toBe(true);
        // The window did not change while it played.
        expect(await windowOf(page)).toEqual([1000, 1023]);
      });

      test("Show the whole year, Escape on the month bar and a double-click each return to the year", async ({
        page,
      }) => {
        const zoomed = async () => {
          await open(page, `/map?lang=${lang}&t=1100&window=1000,1200`);
          await timeOnPhone(page);
          await expect(page.getByTestId("window-label")).toBeVisible();
        };
        const isYear = async () => {
          await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", "");
          await expect(page.getByTestId("window-label")).toHaveCount(0);
          await expect(page.getByTestId("cursor-slider")).toHaveAttribute("max", String(HOURS - 1));
          // The cursor stays where it was.
          await expect(page.getByTestId("cursor-slider")).toHaveValue("1100");
          await expect.poll(() => new URL(page.url()).searchParams.has("window")).toBe(false);
        };
        await zoomed();
        // Show the whole year: the panel's text reset, or on a phone the sheet's time row's icon.
        await page.getByTestId("window-reset").or(page.getByTestId("phone-window-reset")).click();
        await isYear();

        await zoomed();
        // A click on the month bar gives it the focus; Escape then goes back. Escape is the bar's here, so the sheet stays where it is.
        const box = await monthBarBox(page);
        await page.mouse.click(box.x + box.width * 0.9, box.y + box.height / 2);
        await page.keyboard.press("Escape");
        await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", "");
        if (vp.width < 640) await expect(page.getByTestId("dock-inspector")).toHaveAttribute("data-snap", "full");

        await zoomed();
        // Away from the handles, which are 44 px targets on a phone.
        await resetByDoubleClick(page);
        await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", "");
        await expect(page.getByTestId("window-label")).toHaveCount(0);
      });

      test("a link with a window reopens the same window, on load and on reload", async ({ page }) => {
        // The time region is drawn first with the store's whole year, and the page's address is applied a render later (useUrlSync's mount effect, in the page above the region):
        // each check waits for the window the address names, never reads the attribute once.
        const restored = async () => {
          await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", "2000,2400");
          await expect(page.getByTestId("window-label")).toBeVisible();
        };
        await open(page, `/map?lang=${lang}&window=2000,2400`);
        await timeOnPhone(page);
        await restored();
        const cursor = Number(await page.getByTestId("cursor-slider").inputValue());
        expect(cursor).toBeGreaterThanOrEqual(2000);
        expect(cursor).toBeLessThanOrEqual(2400);
        // A reload reopens the address the page holds, so the address still names the window.
        await expect.poll(() => new URL(page.url()).searchParams.get("window")).toBe("2000,2400");
        await page.reload();
        await timeOnPhone(page);
        await restored();
      });

      test("the window's handles move by the keyboard, an hour or a day at a time, and keep a day at least", async ({
        page,
      }) => {
        await open(page, `/map?lang=${lang}&t=1100&window=1000,1200`);
        await timeOnPhone(page);
        // Each handle is named by its own row, and its value is its date and hour (Designer, Zetrach-Solution/power-grid-dt-history#1538, ruling 5, with the PM's rows from Zetrach-Solution/power-grid-dt-history#1522).
        await expect(page.getByTestId("window-start")).toHaveAttribute("aria-label", rows["Window, start"]!);
        await expect(page.getByTestId("window-end")).toHaveAttribute("aria-label", rows["Window, end"]!);
        await expect(page.getByTestId("window-start")).not.toHaveAttribute("aria-labelledby", /.+/);
        await expect(page.getByTestId("window-start")).toHaveAttribute("aria-valuetext", /16:00$/);
        await page.getByTestId("window-end").focus();
        await page.keyboard.press("ArrowRight");
        expect(await windowOf(page)).toEqual([1000, 1201]);
        await page.getByTestId("window-start").focus();
        await page.keyboard.press("Shift+ArrowLeft");
        expect(await windowOf(page)).toEqual([976, 1201]);
        await expect(page.getByTestId("window-start")).toHaveAttribute("aria-valuenow", "976");
        // Pushed past the other end, a handle stops a day short of it.
        for (let i = 0; i < 12; i++) await page.keyboard.press("Shift+ArrowRight");
        expect(await windowOf(page)).toEqual([1178, 1201]);
      });

      test("Range mean is gone: no string, test id or control for it, before or after a drag", async ({ page }) => {
        await open(page, `/map?lang=${lang}`);
        await timeOnPhone(page);
        const gone = async () => {
          const text = await page.locator("body").innerText();
          expect(text).not.toMatch(/Range mean|範囲の平均/); // cjk-ok: ja-ui
          for (const id of [
            "time-mode-range",
            "time-mode-hint",
            "range-text",
            "range-clear",
            "range-ghost",
            "ranking-note",
          ])
            await expect(page.getByTestId(id)).toHaveCount(0);
          await expect(page.locator("[data-range]")).toHaveCount(0);
          await expect(page.getByTestId("time-region").getByRole("radio")).toHaveCount(0);
        };
        await gone();
        await brush(page, 0.3, 0.4);
        await expect(page.getByTestId("window-label")).toBeVisible();
        await gone();
      });

      if (vp.width < 640)
        test("on a phone the window is named under the month bar, its controls keep 44 px, and the peek row has the way back", async ({
          page,
        }) => {
          await open(page, `/map?lang=${lang}&window=1000,1200`);
          await show(page, "time");
          const bar = (await page.getByTestId("month-bar").boundingBox())!;
          const label = (await page.getByTestId("window-label").boundingBox())!;
          expect(label.y).toBeGreaterThanOrEqual(bar.y + bar.height - 1);
          // The way back is the peek row's icon alone: the panel in the sheet has no text reset (Designer, Zetrach-Solution/power-grid-dt-history#1538 follow-up).
          await expect(page.getByTestId("time-region").getByTestId("window-reset")).toHaveCount(0);
          for (const id of ["window-start", "window-end", "phone-window-reset", "phone-play"]) {
            const b = (await page.getByTestId(id).boundingBox())!;
            expect(b.height, `${id} height`).toBeGreaterThanOrEqual(44);
            expect(b.width, `${id} width`).toBeGreaterThanOrEqual(44);
          }
          // The peek's way back is an icon with the reset row as its name and no text (Designer, Zetrach-Solution/power-grid-dt-history#1538, ruling 3).
          const peekReset = page.getByTestId("phone-window-reset");
          await expect(peekReset).toHaveAccessibleName(rows["Window, reset"]!);
          await expect(peekReset).toHaveText("");
          expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
          await page.getByTestId("phone-window-reset").click();
          await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", "");
          await expect(page.getByTestId("phone-window-reset")).toHaveCount(0);
        });
      else
        test("the window is named in the time panel's header row beside the grain, within its first 60 px and in view without a scroll", async ({
          page,
        }) => {
          // 23 June to 10 July, whole days (Designer, Zetrach-Solution/power-grid-dt-history#1538, ruling 4 and the blocking item).
          await open(page, `/map?lang=${lang}&window=1992,2423`);
          const row = page.getByTestId("time-mode-row");
          await expect(row.getByTestId("window-label")).toBeVisible();
          await expect(row.getByTestId("window-reset")).toBeVisible();
          await expect(page.getByTestId("window-label")).toHaveText(
            lang === "en" ? "Window: 23 Jun – 10 Jul 2024" : "表示期間:2024年6月23日–7月10日", // cjk-ok: ja-ui
          );
          const panel = (await page.getByTestId("time-region").boundingBox())!;
          const grain = (await page.getByTestId("time-grain").boundingBox())!;
          const label = (await page.getByTestId("window-label").boundingBox())!;
          // On the grain caption's line, within the first 60 px of the time bar (on a desktop the open time dock's header stands above it, #349), and inside the panel's visible box with
          // the panel not scrolled.
          const head = (await page.getByTestId("cursor-bar").boundingBox())!;
          expect(Math.abs(label.y + label.height / 2 - (grain.y + grain.height / 2))).toBeLessThanOrEqual(4);
          expect(label.y + label.height - head.y).toBeLessThanOrEqual(60);
          expect(await page.getByTestId("time-region").evaluate((e) => e.scrollTop)).toBe(0);
          expect(label.y + label.height).toBeLessThanOrEqual(panel.y + panel.height);
          expect(label.y + label.height).toBeLessThanOrEqual(vp.height);
          // The card holds the grain row, the slider and the month bar: nothing in it scrolls (a laptop), and the bar is inside its box.
          const bar = (await page.getByTestId("month-bar").boundingBox())!;
          if (vp.width >= 1100) {
            expect(await page.getByTestId("time-region").evaluate((e) => e.scrollHeight <= e.clientHeight + 1)).toBe(
              true,
            );
            expect(bar.y + bar.height).toBeLessThanOrEqual(panel.y + panel.height + 1);
          } else {
            // A tablet keeps the panel's own scroll: scrolled to the bar, the header row stays at the panel's top, and the label with it.
            await page.getByTestId("month-bar").scrollIntoViewIfNeeded();
            const scrolled = (await page.getByTestId("window-label").boundingBox())!;
            expect(scrolled.y).toBeGreaterThanOrEqual(panel.y);
            expect(scrolled.y + scrolled.height - panel.y).toBeLessThanOrEqual(60);
          }
          await expect(page.getByTestId("window-label")).toBeInViewport();
          // The overview track: 24 px high, 12 px handles on a laptop, 44 px targets below 1100 px (ruling 1).
          const start = (await page.getByTestId("window-start").boundingBox())!;
          const bed = (await page.getByTestId("window-track-bed").boundingBox())!;
          expect(Math.round(bed.height)).toBe(24);
          if (vp.width >= 1100) {
            expect(Math.round(start.width)).toBe(12);
            expect(Math.round(start.height)).toBe(24);
          } else {
            expect(start.width).toBeGreaterThanOrEqual(44);
            expect(start.height).toBeGreaterThanOrEqual(44);
          }
        });
    });

// A window across 1 January: 28 December 2024 (day 271 of the year, hour 6504) to 3 January 2025 (day 277, its last hour 6671). The label writes both years
// (the Designer, Zetrach-Solution/power-grid-dt-history#1538), on a laptop in the panel's header row and on a phone under the month bar.
for (const vp of [
  { width: 1536, height: 864 },
  { width: 390, height: 844 },
])
  for (const lang of ["en", "ja"] as const)
    test(`a window across 1 January names both years at ${vp.width} px: ${lang}`, async ({ page }, info) => {
      test.skip(info.project.name !== "desktop", "the width is set here");
      await page.setViewportSize(vp);
      await open(page, `/map?lang=${lang}&window=6504,6671`);
      await timeOnPhone(page);
      expect(await windowOf(page)).toEqual([6504, 6671]);
      const label = page.getByTestId("window-label");
      await label.scrollIntoViewIfNeeded();
      await expect(label).toHaveText(
        lang === "en" ? "Window: 28 Dec 2024 – 3 Jan 2025" : "表示期間:2024年12月28日–2025年1月3日", // cjk-ok: ja-ui
      );
    });

// The legend opened with a window set, on a short tablet (the Designer's not-walked list, Zetrach-Solution/power-grid-dt-history#1538): the window keeps its label or its way back while the key is open.
for (const [width, height] of [
  [700, 640],
  [1000, 640],
] as const)
  test(`the legend opens with a window set at ${width}x${height}`, async ({ page }, info) => {
    test.skip(info.project.name !== "desktop", "the width is set here");
    await page.setViewportSize({ width, height });
    // Nothing selected, so the tablet's drawer stays shut and the map's left edge holds the key.
    await page.goto("/map?lang=en&window=1000,1200");
    await expect(page.getByTestId("map-region")).toBeVisible();
    const toggle = page.getByTestId("legend-toggle");
    if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
    await page.getByTestId("legend-body").waitFor({ state: "visible" });
    // The window is still set (on a short window the time panel is one row, so it is read from the address).
    expect(new URL(page.url()).searchParams.get("window")).toBe("1000,1200");
    // Its label or its way back is on the screen with the key open.
    await expect(page.getByTestId("legend-body")).toBeVisible();
    const back = page.getByTestId("window-label").or(page.getByTestId("phone-window-reset"));
    await expect(back.first()).toBeVisible();
    await expect(back.first()).toBeInViewport();
  });

test("a short window keeps the way back to the year in its one time row", async ({ page }, info) => {
  test.skip(info.project.name !== "desktop", "a laptop with a short window");
  await page.setViewportSize({ width: 1536, height: 520 });
  await open(page, "/map?lang=en&window=1000,1200");
  await expect(page.getByTestId("frame-time")).toHaveAttribute("data-one-row", "true");
  await expect(page.getByTestId("phone-time-row").getByTestId("window-track-bed")).toBeVisible();
  await page.getByTestId("phone-window-reset").click();
  await expect.poll(() => new URL(page.url()).searchParams.has("window")).toBe(false);
});

test("an earlier range link opens the whole year: the range keys are not read", async ({ page }) => {
  await open(page, "/map?lang=en&from=1000&to=1200");
  await timeOnPhone(page);
  await expect(page.getByTestId("time-region")).toHaveAttribute("data-window", "");
  await expect(page.getByTestId("window-label")).toHaveCount(0);
});

test("the headroom map has no time bar and no time mode", async ({ page }) => {
  await page.goto("/map?layer=headroom&lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible();
  await expect(page.getByTestId("time-grain")).toHaveCount(0);
  await expect(page.getByTestId("cursor-slider")).toHaveCount(0);
  await expect(page.getByTestId("time-region")).toHaveCount(0);
  await expect(page.getByTestId("toggle-time")).toHaveCount(0);
  await expect(page.getByTestId("chart-note")).toHaveCount(0);
});

test("on a phone the grain caption covers neither the legend nor the map", async ({ page }, info) => {
  test.skip(info.project.name !== "phone", "the phone's width");
  await open(page, "/map?lang=en&window=1000,1200");
  await timeOnPhone(page);
  // The full time panel opens in place under the sheet's time row (open at full height): the caption is inside the sheet, whole, and the legend chip on the map is not under it.
  const caption = (await page.getByTestId("time-grain").boundingBox())!;
  const sheet = (await page.getByTestId("dock-inspector").boundingBox())!;
  expect(caption.y).toBeGreaterThanOrEqual(sheet.y - 1);
  expect(caption.y + caption.height).toBeLessThanOrEqual(sheet.y + sheet.height + 1);
  const legend = (await page.getByTestId("legend-toggle").boundingBox())!;
  expect(legend.y + legend.height).toBeLessThanOrEqual(sheet.y + 1);
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
});
