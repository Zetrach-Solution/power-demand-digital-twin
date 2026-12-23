import { describe, expect, it } from "vitest";
import { returnFocusTo } from "./returnFocus";

const target = (isConnected: boolean) => ({ isConnected, focus: () => undefined });

describe("returnFocusTo", () => {
  it("gives the focus back to the opener while it is in the document", () => {
    const opener = target(true);
    expect(returnFocusTo(opener, target(true))).toBe(opener);
  });

  it("falls back to the list when the opener has left the document, or there was none", () => {
    const fallback = target(true);
    expect(returnFocusTo(target(false), fallback)).toBe(fallback);
    expect(returnFocusTo(null, fallback)).toBe(fallback);
  });

  it("names nothing when neither is in the document", () => {
    expect(returnFocusTo(target(false), target(false))).toBeNull();
    expect(returnFocusTo(null, null)).toBeNull();
  });
});
