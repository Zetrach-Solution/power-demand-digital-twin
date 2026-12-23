import { expect, type Page } from "@playwright/test";
import { createFixtureData } from "../src/data/fixture";
import type { GridSide, MonthHourGrid } from "../src/regions/whatif/whatIf";

/** The key of the build's opening station. The map opens at the national scope with nothing selected; a test that needs a station asks for this one in the address. */
export const openingStation = async () => (await createFixtureData("member").getBundle()).opening.station.unitKey;

/**
 * How long a map page may take to draw its map region after a navigation: a `goto`, a reload, a link or a redirect into the map. The map page is loaded on demand and draws
 * MapLibre in software on the CI pool (no GPU): 7-10 s a page, and past 20 s while the other shards load the host (the failed shards of 2026-12-04). The
 * expectation default (10 s in CI) is for a step on a page that is already there; the arrival is the one step that is slower by design, so it has its own budget, as the
 * dev server's start does. The wait ends as soon as the region is on the page.
 */
export const MAP_ARRIVAL_MS = 30_000;

/** Waits for a map page to arrive: its map region is on the page. For a step that navigates into the map (a goto through base.ts already waits up to 10 s for the region first). */
export const mapArrives = async (page: Page) =>
  expect(page.getByTestId("map-region")).toBeVisible({ timeout: MAP_ARRIVAL_MS });

export const open = async (page: Page, url = "/map?lang=en") => {
  // The map opens with nothing selected, so a test that opens it to work on a station asks for one.
  if (url.startsWith("/map") && !/[?&]st=/.test(url))
    url += `${url.includes("?") ? "&" : "?"}st=${await openingStation()}`;
  await page.goto(url);
  await mapArrives(page);
  // The opening finding has seeded the cursor once the primary station is selected.
  await expect(page.getByTestId("map-region")).not.toHaveAttribute("data-selected", "");
};

/** The national opening: the map with nothing selected, which is where the opening hour and its sentence are drawn (a station's Profile carries nothing of the scope's). */
export const openNational = async (page: Page, url = "/map?lang=en") => {
  await page.goto(url);
  await mapArrives(page);
};

/**
 * The text the page cuts (WCAG 2.2 SC 1.4.10): every drawn leaf whose text overflows a box that hides it or ends it with an ellipsis, as its first 60 characters. Screen-reader-only
 * text and the status bar's one line (which offers "Show all" when it shortens) are cut on purpose and are left out. `within` narrows the walk to one part of the page.
 */
export async function clipped(page: Page, within = "body"): Promise<string[]> {
  return page.evaluate((within) => {
    const out: string[] = [];
    document.querySelectorAll<HTMLElement>(`${within} *`).forEach((el) => {
      if (!el.offsetParent || el.children.length > 0) return;
      // The status bar is one line that shortens its statement by an ellipsis on purpose, and offers "Show all" when it does.
      if (
        el.closest('[data-testid="status-bar"]') &&
        document.querySelector('[data-testid="status-show-all"]')?.checkVisibility()
      )
        return;
      const text = (el.textContent ?? "").trim();
      if (!text) return;
      const cs = getComputedStyle(el);
      if (cs.position === "absolute" && el.clientWidth <= 1) return; // screen-reader-only text is clipped on purpose
      if (el.scrollWidth > el.clientWidth + 1 && (cs.overflow !== "visible" || cs.textOverflow === "ellipsis"))
        out.push(text.slice(0, 60));
    });
    return out;
  }, within);
}

/** On a phone one region shows at a time, switched by the segmented control; this switches to one. Elsewhere every region is already visible. */
export const show = async (page: Page, region: "map" | "function" | "time" | "display") => {
  // Display's panel of the net-flow map's tools lies over the map's top left, or over the phone's sheet: it is the function region while it is open, and anything else is reached by
  // closing it first (Escape closes it alone).
  if ((await page.getByTestId("display-panel").count()) > 0) {
    if (region === "function") return;
    await page.keyboard.press("Escape");
    await expect(page.getByTestId("display-panel")).toHaveCount(0);
  }
  // On a tablet or phone the inspector (which holds the function controls and the display) lies over the map; showing the map means closing the tablet's drawer or sending the phone's sheet (which
  // never closes) back to its peek.
  if (region === "map") {
    const dock = page.getByTestId("dock-inspector");
    const width = page.viewportSize()!.width;
    if ((await dock.count()) > 0 && (await dock.isVisible()) && width < 1100) {
      await page.keyboard.press("Escape");
      if (width < 640) await expect(dock).toHaveAttribute("data-snap", "peek");
      else await expect(dock).toHaveCount(0);
    }
  }
  // The function controls and the display live in the inspector: a tablet opens its drawer by the Details panel button (when nothing opened it) and a phone lifts its sheet; on a phone the time panel is in
  // the sheet too.
  if (region === "function" || region === "display" || (region === "time" && page.viewportSize()!.width < 640)) {
    const width = page.viewportSize()!.width;
    const dock = page.getByTestId("dock-inspector");
    // A selection opens the drawer by itself, a beat after the tap: give it that beat before reaching for the button, which toggles.
    if (
      width >= 640 &&
      width < 1100 &&
      !(await dock.waitFor({ timeout: 1500 }).then(
        () => true,
        () => false,
      ))
    )
      await page.getByTestId("details-button").click();
    if (width < 640)
      for (let i = 0; i < 2 && (await dock.getAttribute("data-snap")) !== "full"; i++)
        await page.getByTestId("dock-sheet-handle").click();
  }
  // The phone's time panel is closed until a tap on the time row opens it, full height included.
  if (region === "time" && page.viewportSize()!.width < 640 && (await page.getByTestId("time-region").count()) === 0)
    await page.getByTestId("phone-hour").click();
  // On the headroom map the inspector has tabs: the function controls are the first block of the Data tab, and the display is the Headroom tab. The net-flow map's inspector has no tabs
  // (#349, slice 3): its display is the inspector itself, and its function controls (the area filter, the layers and the scale) open under Display in the map toolbar, or in the sheet's
  // controls on a phone.
  if (region === "function" || region === "display") {
    const headroom = new URL(page.url()).searchParams.get("layer") === "headroom";
    if (headroom) {
      const tab = page.getByTestId(`inspector-tab-${region === "function" ? "data" : "headroom"}`);
      if ((await tab.count()) > 0 && (await tab.getAttribute("aria-selected")) !== "true") await tab.click();
    } else if (region === "function" && (await page.getByTestId("display-panel").count()) === 0) {
      await page.getByTestId("display-button").click();
      await expect(page.getByTestId("display-panel")).toBeVisible();
    }
  }
  const toggle = page.getByTestId(`toggle-${region}`);
  if (region === "map" && (await toggle.count()) === 0) {
    // On a tablet the function drawer lies over the map; showing the map means closing it.
    const drawer = page.getByTestId("toggle-function");
    if ((await drawer.count()) > 0 && (await drawer.getAttribute("aria-pressed")) === "true") await drawer.click();
    return;
  }
  if ((await toggle.count()) === 0) return;
  // A phone's region switch is a tab (aria-selected); a tablet's drawer button is a toggle (aria-pressed).
  const on = async () =>
    ((await toggle.getAttribute("aria-selected")) ?? (await toggle.getAttribute("aria-pressed"))) === "true";
  if (!(await on())) await toggle.click();
  await expect.poll(on).toBe(true);
};

/** On a phone the time panel is in the sheet from half height; this lifts the sheet to full and taps the time row open. Elsewhere the panel is already on the page. */
export const timeOnPhone = async (page: Page) => {
  if (page.viewportSize()!.width < 640) await show(page, "time");
};

/**
 * The month bar's track, once it is on the screen: a drag across it sets the time window. On a phone it lies in the sheet's time panel, opened here, at full width and below the fold;
 * the sheet's time row draws only a read-only indicator (#1461).
 */
export const monthBarBox = async (page: Page) => {
  await timeOnPhone(page);
  await page.getByTestId("window-track-bed").scrollIntoViewIfNeeded();
  return (await page.getByTestId("window-track-bed").boundingBox())!;
};

type Box = { x: number; y: number; width: number; height: number };

/** The window's two handles, in order. Below 1100 px each is a 44 px target over the bar, and a press on one moves that end of the window: it starts no brush and no double-click. */
const handleBoxes = async (page: Page): Promise<Box[]> =>
  Promise.all(["window-start", "window-end"].map(async (id) => (await page.getByTestId(id).boundingBox())!));

/**
 * Drags across the month bar from one fraction of the year to another and sets the window to that span; the press at `a` lies clear of the handles' targets. `hold` leaves the button
 * down, for a test of what is drawn during the drag.
 */
export const brushYear = async (page: Page, a: number, b: number, { hold = false } = {}) => {
  const box = await monthBarBox(page);
  const y = box.y + box.height / 2;
  await page.mouse.move(box.x + box.width * a, y);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * b, y, { steps: 8 });
  if (!hold) await page.mouse.up();
};

/** A double-click on the month bar, at the middle of its widest stretch clear of the handles' targets (44 px below 1100 px): it returns the window to the whole year. */
export const resetByDoubleClick = async (page: Page) => {
  const bed = await monthBarBox(page);
  const [start, end] = await handleBoxes(page);
  const right = bed.x + bed.width;
  const gaps = [
    [bed.x, start!.x],
    [start!.x + start!.width, end!.x],
    [end!.x + end!.width, right],
  ].map(([l, r]) => [Math.max(l!, bed.x), Math.min(r!, right)] as const);
  const [l, r] = gaps.reduce((best, g) => (g[1] - g[0] > best[1] - best[0] ? g : best));
  if (r - l < 4) throw new Error(`the handles' targets cover the ${bed.width} px bar: no point to double-click`);
  await page.mouse.dblclick((l + r) / 2, bed.y + bed.height / 2);
};

export const setSlider = async (page: Page, value: number) => {
  await timeOnPhone(page);
  await page.getByTestId("cursor-slider").evaluate((el, v) => {
    const input = el as HTMLInputElement;
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, String(v));
    input.dispatchEvent(new Event("input", { bubbles: true }));
  }, value);
};

export const cursorHour = async (page: Page) => {
  await timeOnPhone(page);
  return Number(await page.getByTestId("cursor-slider").inputValue());
};

/** A station's screen position once the map has settled (it re-measures itself when a hidden region is shown again). */
export const projectStable = async (page: Page, lngLat: [number, number]) => {
  // A tablet's open drawer covers the right of the map, and a phone's sheet the bottom of it: a member taps the map after closing the drawer, so the position is read with it closed.
  const width = page.viewportSize()!.width;
  if (width < 1100 && (await page.getByTestId("dock-inspector").count()) > 0) {
    await page.keyboard.press("Escape");
    if (width >= 640) await expect(page.getByTestId("dock-inspector")).toHaveCount(0);
  }
  // The map re-fits itself after it mounts and after a layout change, so the position counts as settled only when it has not moved for several samples.
  let last: [number, number] | null = null;
  let still = 0;
  for (let i = 0; i < 80; i++) {
    const now = await page.evaluate((c) => window.__pgdtMap!.project(c), lngLat);
    still = last && Math.abs(now[0] - last[0]) < 0.5 && Math.abs(now[1] - last[1]) < 0.5 ? still + 1 : 0;
    if (still >= 5) return now;
    last = now;
    await page.waitForTimeout(60);
  }
  return last!;
};

/** Shows the display region on its By area view, where the share of counted substations below zero is listed; the view is pressed on from its tab when the tab exists. */
export const byArea = async (page: Page) => {
  // The share bars by area are the Profile's (the display region); the area filter is the Data tab's.
  await show(page, "display");
  const tab = page.getByTestId("display-tab-area");
  if ((await tab.count()) > 0 && (await tab.getAttribute("aria-pressed")) !== "true") await tab.click();
};

/** The legend's open state lasts for a session and starts closed everywhere. This makes it open whichever it is, and returns once its body shows. */
export const openKey = async (page: Page) => {
  const toggle = page.getByTestId("legend-toggle");
  if ((await toggle.getAttribute("aria-expanded")) !== "true") await toggle.click();
  await page.getByTestId("legend-body").waitFor({ state: "visible" });
};

/**
 * Follows a rail entry, by its path (`/monitoring`, `/docs/about`): its rail item where it is drawn, and on a phone, where Docs and Monitoring are rows of the More sheet, the sheet's row
 * (Designer, Zetrach-Solution/power-grid-dt-history#1542).
 */
export const goByRail = async (page: Page, path: string) => {
  // A page loaded on demand (the map) shows the frame's skeleton, with no rail, for a moment: wait for the rail before choosing an entry.
  await page.getByTestId("rail").waitFor();
  const item = page.getByTestId(`rail-${path}`);
  if (await item.isVisible()) return item.click();
  await page.getByTestId("rail-more").click();
  await page.getByTestId(`rail-more-${path}`).click();
};

/** The key open with "All symbols" on: every mark's full words, the sentences and the counts. */
export const openAllSymbols = async (page: Page) => {
  await openKey(page);
  const all = page.getByTestId("legend-all-symbols");
  if ((await all.getAttribute("aria-expanded")) !== "true") await all.click();
};

/** The area filter on the screen: under Display in the net-flow map's toolbar, or in the headroom inspector's Data tab. Left as it is where it is already shown. */
const areaControls = async (page: Page) => {
  if ((await page.getByTestId("area-list").count()) === 0) await show(page, "function");
};

/** Counts only this area: a row is ticked while its area is counted, so choosing one means unticking the others (the last ticked row cannot be unticked, so the chosen one is ticked first). */
export const pickArea = async (page: Page, key: string) => {
  await areaControls(page);
  const mine = page.getByTestId(`area-${key}`);
  if (!(await mine.isChecked())) await mine.click();
  const others = page.locator('[data-testid^="area-"]:not([data-testid="area-all"]):not([data-testid="area-list"])');
  for (const box of await others.all()) {
    if ((await box.getAttribute("data-testid")) !== `area-${key}` && (await box.isChecked())) await box.click();
  }
};

/** Counts every area again: "All areas" is ticked and disabled while every area is counted, so there is nothing to click then. */
export const allAreas = async (page: Page) => {
  await areaControls(page);
  const all = page.getByTestId("area-all");
  if (await all.isEnabled()) await all.click();
};

/**
 * The month-by-hour grid and its opening side the page should show for a flat firm added load of `sizeKw` at a station, from the fixture's own routes; the
 * functions run in the page, through Vite, as whatIfLimitingHour's do.
 */
export async function expected(
  page: Page,
  key: string,
  sizeKw: number,
): Promise<{ grid: MonthHourGrid; side: GridSide }> {
  const data = createFixtureData("member");
  const base = await data.getScenarioBaseCase();
  const { run_id } = await data.submitScenario({
    base_case: base,
    modifications: [{ type: "add_load", station_id: key, size_kw: sizeKw, profile: "flat", connection: "firm" }],
  });
  while ((await data.getScenarioRun(run_id)).status !== "succeeded");
  const capacityMw = (await data.getHeadroom(key, "load"))!.operatingCapacityMw ?? null;
  const net = Array.from((await data.getYear(key)).net);
  const { net_flow_kw, operating_margin } = await data.getScenarioHourly(run_id, key);
  return page.evaluate(
    async ([net, delta, margin, capacityMw, baseCase]) => {
      const path = "/src/regions/whatif/whatIf.ts";
      const m = (await import(/* @vite-ignore */ path)) as typeof import("../src/regions/whatif/whatIf");
      const year = m.hourlyWithProject(
        { net, baseCase, capacityMw },
        { net_flow_kw: delta, operating_margin: margin, baseCase, current: true },
      )!;
      return { grid: m.monthHourHeadroom(year)!, side: m.GRID_SIDE[m.limitingHour(year)!.side] };
    },
    [net, Array.from(net_flow_kw), operating_margin, capacityMw, base] as const,
  );
}

/** Signs the page in as a member of an organisation, which the What-if tab asks for. */
export async function signInWithOrganisation(page: Page) {
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    m.setSignedIn({ account: "Test User", organisation: "fixture-org", signOut: async () => undefined });
  });
}

/** The legend's not-drawn row is collapsed; this opens it to the two notes (the legend itself is open or opened by the caller). */
export const openNotes = async (page: Page) => {
  const row = page.getByTestId("map-notes");
  if ((await row.getAttribute("open")) === null) await page.getByTestId("map-notes-summary").click();
};
