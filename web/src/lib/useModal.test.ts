import { describe, expect, it } from "vitest";
import { wrapIndex } from "./useModal";

describe("wrapIndex", () => {
  it("moves forward and back, and wraps at either end", () => {
    expect(wrapIndex(0, 3, false)).toBe(1);
    expect(wrapIndex(2, 3, false)).toBe(0);
    expect(wrapIndex(1, 3, true)).toBe(0);
    expect(wrapIndex(0, 3, true)).toBe(2);
  });

  it("keeps a single element where it is", () => {
    expect(wrapIndex(0, 1, false)).toBe(0);
    expect(wrapIndex(0, 1, true)).toBe(0);
  });

  it("enters at the first or the last from outside, and has nowhere to go with none", () => {
    expect(wrapIndex(-1, 3, false)).toBe(0);
    expect(wrapIndex(-1, 3, true)).toBe(2);
    expect(wrapIndex(-1, 0, false)).toBe(-1);
  });
});
