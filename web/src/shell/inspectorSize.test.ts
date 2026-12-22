import { describe, expect, it } from "vitest";
import {
  DRAG_SLOP,
  INSPECTOR,
  clampWidth,
  defaultWidth,
  dockWidth,
  inspectorKey,
  isDrag,
  loadInspector,
  maxWidth,
  saveInspector,
  widthAfterClick,
  widthAfterKey,
  widthFromPointer,
} from "./inspectorSize";

const WIDE = 1440;

describe("the inspector's width", () => {
  it("is 20% of the window by default, between 280 and 392 px, resizes from 280 to 560, and the map beside it keeps 480 px", () => {
    expect(INSPECTOR).toMatchObject({ default: 392, min: 280, max: 560, share: 0.2, strip: 28, mapMin: 480 });
    // The spec's measured widths: 280 at 1366, 307 at 1536, 384 at 1920 (capped at 392 above that).
    expect(defaultWidth(1366)).toBe(280);
    expect(defaultWidth(1536)).toBe(307);
    expect(defaultWidth(1920)).toBe(384);
    expect(defaultWidth(2560)).toBe(392);
    expect(defaultWidth(1100)).toBe(280);
    expect(maxWidth(WIDE)).toBe(560);
    // 1100 px of room less the map's 480 leaves 620: still capped at 560; 900 leaves 420; 700 leaves 220, which is under the minimum and so the minimum.
    expect(maxWidth(1100)).toBe(560);
    expect(maxWidth(900)).toBe(420);
    expect(maxWidth(700)).toBe(280);
  });

  it("is kept inside the limits, and a value that is not a number is the default cap", () => {
    expect(clampWidth(100, WIDE)).toBe(280);
    expect(clampWidth(900, WIDE)).toBe(560);
    expect(clampWidth(450.4, WIDE)).toBe(450);
    expect(clampWidth(NaN, WIDE)).toBe(392);
    expect(clampWidth(500, 900)).toBe(420);
  });

  it("moves 16 px by the arrows (left widens, since the splitter is on the left edge), jumps with Home and End, and resets on Enter to the window's default", () => {
    expect(widthAfterKey("ArrowLeft", 392, WIDE, WIDE)).toBe(408);
    expect(widthAfterKey("ArrowRight", 392, WIDE, WIDE)).toBe(376);
    expect(widthAfterKey("Home", 392, WIDE, WIDE)).toBe(280);
    expect(widthAfterKey("End", 392, WIDE, WIDE)).toBe(560);
    expect(widthAfterKey("End", 392, 900, WIDE)).toBe(420);
    expect(widthAfterKey("Enter", 500, WIDE, 1536)).toBe(307);
    expect(widthAfterKey("a", 392, WIDE, WIDE)).toBeNull();
    // At a limit the arrow does not pass it.
    expect(widthAfterKey("ArrowLeft", 560, WIDE, WIDE)).toBe(560);
    expect(widthAfterKey("ArrowRight", 280, WIDE, WIDE)).toBe(280);
  });

  it("steps through the narrowest, the default and the widest on a single click, and wraps from the widest to the narrowest", () => {
    // At 1440 the default is 288: 288 -> 560 -> 280 -> 288.
    expect(widthAfterClick(288, WIDE, WIDE)).toBe(560);
    expect(widthAfterClick(560, WIDE, WIDE)).toBe(280);
    expect(widthAfterClick(280, WIDE, WIDE)).toBe(288);
    // A width between presets goes to the next wider one.
    expect(widthAfterClick(300, WIDE, 1920)).toBe(384);
    expect(widthAfterClick(400, WIDE, 1920)).toBe(560);
    // Where the room caps the widest at 420, the cycle stops there; where the presets coincide there are fewer steps.
    expect(widthAfterClick(392, 900, 2560)).toBe(420);
    expect(widthAfterClick(420, 900, 2560)).toBe(280);
    expect(widthAfterClick(280, 700, 1366)).toBe(280);
  });

  it("tells a click from a drag by the 4 px slop", () => {
    expect(DRAG_SLOP).toBe(4);
    expect(isDrag(0)).toBe(false);
    expect(isDrag(3)).toBe(false);
    expect(isDrag(-3.9)).toBe(false);
    expect(isDrag(4)).toBe(true);
    expect(isDrag(-25)).toBe(true);
  });

  it("follows the pointer, from the splitter to the right edge", () => {
    expect(widthFromPointer(1000, 1440, WIDE)).toBe(440);
    expect(widthFromPointer(1300, 1440, WIDE)).toBe(280);
    expect(widthFromPointer(600, 1440, WIDE)).toBe(560);
  });

  it("is the 28 px strip when collapsed, the member's width when set, and the window's default when not", () => {
    expect(dockWidth({ width: 500, collapsed: true }, WIDE, WIDE)).toBe(28);
    expect(dockWidth({ width: 500, collapsed: false }, WIDE, WIDE)).toBe(500);
    expect(dockWidth({ width: 500, collapsed: false }, 900, WIDE)).toBe(420);
    expect(dockWidth({ width: null, collapsed: false }, WIDE, 1536)).toBe(307);
    expect(dockWidth({ width: null, collapsed: false }, WIDE, 1920)).toBe(384);
  });
});

describe("what a member left", () => {
  const store = (value?: string) => ({ getItem: () => value ?? null });

  it("is read back, and anything unreadable is the default (no width set)", () => {
    expect(loadInspector(store(JSON.stringify({ width: 450, collapsed: true })), "net")).toEqual({
      width: 450,
      collapsed: true,
    });
    for (const bad of [undefined, "", "not json", "{}", JSON.stringify({ width: "wide" })])
      expect(loadInspector(store(bad), "net")).toEqual({ width: null, collapsed: false });
    expect(loadInspector(undefined, "net")).toEqual({ width: null, collapsed: false });
    expect(
      loadInspector(
        {
          getItem: () => {
            throw new Error("blocked");
          },
        },
        "net",
      ),
    ).toEqual({ width: null, collapsed: false });
  });

  it("is kept per page: the net-flow page and the headroom page have keys of their own", () => {
    expect(inspectorKey("net")).not.toBe(inspectorKey("headroom"));
    const kept = new Map<string, string>();
    const s = { getItem: (k: string) => kept.get(k) ?? null, setItem: (k: string, v: string) => void kept.set(k, v) };
    saveInspector(s, { width: 480, collapsed: false }, "net");
    saveInspector(s, { width: null, collapsed: true }, "headroom");
    expect(loadInspector(s, "net")).toEqual({ width: 480, collapsed: false });
    expect(loadInspector(s, "headroom")).toEqual({ width: null, collapsed: true });
  });

  it("is written, and a blocked store does not break the page", () => {
    const seen: string[] = [];
    saveInspector({ setItem: (_k, v) => void seen.push(v) }, { width: 480, collapsed: false }, "net");
    expect(JSON.parse(seen[0]!)).toEqual({ width: 480, collapsed: false });
    expect(() =>
      saveInspector(
        {
          setItem: () => {
            throw new Error("blocked");
          },
        },
        { width: 480, collapsed: false },
        "net",
      ),
    ).not.toThrow();
  });
});
