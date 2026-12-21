import { renderToStaticMarkup } from "react-dom/server";
import { I18nextProvider } from "react-i18next";
import { PUBLISHED_COPY } from "virtual:published-copy";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { HOURS, type Copy } from "@/data/types";
import { createI18n } from "@/i18n";
import { useGrid } from "@/state/store";
import { PhoneTimeRow } from "./PhoneTimeRow";
import { DAY_HOURS, stepDay } from "./TimeRegion";

// The data module, which TimeRegion's imports reach, reads the address at load; the test runs without a window.
vi.hoisted(() => {
  (globalThis as { window?: unknown }).window = { location: { search: "", origin: "http://localhost" } };
});

// A server render reads a zustand store's initial state; here the row reads the store as it stands, so a test can place the cursor and the window first.
vi.mock("@/state/store", async (importOriginal) => {
  const actual = await importOriginal<typeof import("@/state/store")>();
  const read = (select?: (s: ReturnType<typeof actual.useGrid.getState>) => unknown) =>
    select ? select(actual.useGrid.getState()) : actual.useGrid.getState();
  return { ...actual, useGrid: Object.assign(read, actual.useGrid) };
});

const render = (copy: Copy = PUBLISHED_COPY, lang: "en" | "ja" = "en") =>
  renderToStaticMarkup(
    <I18nextProvider i18n={createI18n(copy, {}, lang)}>
      <PhoneTimeRow />
    </I18nextProvider>,
  );

// The opening tag of the button with this test id.
const button = (html: string, id: string) => html.match(new RegExp(`<button[^>]*data-testid="${id}"[^>]*>`))?.[0] ?? "";
const disabled = (tag: string) => /\sdisabled=""/.test(tag);
const ROWS = PUBLISHED_COPY["workbench-controls"]!;

const place = (cursor: number, timeWindow: [number, number]) => {
  useGrid.getState().setTimeWindow(timeWindow);
  useGrid.getState().setCursor(cursor);
};

describe("the phone time row's day buttons (#314)", () => {
  beforeEach(() => place(0, [0, HOURS - 1]));

  it("moves the cursor exactly one day a press, either way", () => {
    place(1000, [0, HOURS - 1]);
    stepDay(1);
    expect(useGrid.getState().cursor).toBe(1000 + DAY_HOURS);
    stepDay(-1);
    stepDay(-1);
    expect(useGrid.getState().cursor).toBe(1000 - DAY_HOURS);
    expect(DAY_HOURS).toBe(24);
  });

  it("names each button from the copy rows, in both languages, and draws a 44 px target", () => {
    place(1000, [0, HOURS - 1]);
    for (const lang of ["en", "ja"] as const) {
      const html = render(PUBLISHED_COPY, lang);
      expect(button(html, "phone-day-previous")).toContain(`aria-label="${ROWS[lang]!["Cursor, previous day"]}"`);
      expect(button(html, "phone-day-next")).toContain(`aria-label="${ROWS[lang]!["Cursor, next day"]}"`);
    }
    const html = render();
    for (const id of ["phone-day-previous", "phone-day-next"]) {
      expect(button(html, id)).toMatch(/\bh-11 w-11\b/);
      expect(disabled(button(html, id))).toBe(false);
    }
  });

  it("disables previous at the window's start, where a press does not move the cursor", () => {
    place(2000, [2000, 3000]);
    const html = render();
    expect(disabled(button(html, "phone-day-previous"))).toBe(true);
    expect(disabled(button(html, "phone-day-next"))).toBe(false);
    stepDay(-1);
    expect(useGrid.getState().cursor).toBe(2000);
  });

  it("disables next at the window's end, where a press does not move the cursor", () => {
    place(3000, [2000, 3000]);
    const html = render();
    expect(disabled(button(html, "phone-day-next"))).toBe(true);
    expect(disabled(button(html, "phone-day-previous"))).toBe(false);
    stepDay(1);
    expect(useGrid.getState().cursor).toBe(3000);
  });

  it("stops at the window's end when less than a day is left", () => {
    place(2990, [2000, 3000]);
    stepDay(1);
    expect(useGrid.getState().cursor).toBe(3000);
    place(2010, [2000, 3000]);
    stepDay(-1);
    expect(useGrid.getState().cursor).toBe(2000);
  });

  it("pauses a running play loop, in either direction", () => {
    for (const direction of [-1, 1] as const) {
      place(1000, [0, HOURS - 1]);
      useGrid.getState().setPlaying(true);
      stepDay(direction);
      expect(useGrid.getState().playing).toBe(false);
      expect(useGrid.getState().cursor).toBe(1000 + direction * DAY_HOURS);
    }
  });

  it("keeps the month bar's width when a window is set: the way back takes a slot that is held empty at the whole year (#1409)", () => {
    // The fixed width of an element: its width class, and that it does not shrink.
    const width = (html: string, id: string) => {
      const tag = html.match(new RegExp(`<[a-z]+[^>]*data-testid="${id}"[^>]*>`))?.[0] ?? "";
      return { w: tag.match(/\bw-\d+\b/)?.[0], fixed: /\bshrink-0\b/.test(tag) };
    };
    place(1000, [0, HOURS - 1]);
    const year = render();
    expect(year).not.toContain('data-testid="phone-window-reset"');
    place(1000, [900, 1200]);
    const windowed = render();
    expect(windowed).not.toContain('data-testid="phone-window-reset-slot"');
    expect(width(year, "phone-window-reset-slot")).toEqual({ w: "w-11", fixed: true });
    expect(width(windowed, "phone-window-reset")).toEqual(width(year, "phone-window-reset-slot"));
  });

  it("draws no day button while the rows are not served: no key shows", () => {
    const keep = (rows: Record<string, string>) =>
      Object.fromEntries(
        Object.entries(rows).filter(([k]) => k !== "Cursor, previous day" && k !== "Cursor, next day"),
      );
    const without: Copy = { ...PUBLISHED_COPY, "workbench-controls": { en: keep(ROWS.en), ja: keep(ROWS.ja) } };
    const html = render(without);
    expect(html).not.toContain("phone-day-");
    expect(html).toContain('data-testid="phone-play"');
  });
});
