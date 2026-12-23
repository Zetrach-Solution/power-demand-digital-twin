import { describe, expect, it } from "vitest";
import { nextTab } from "./tabKeys";

describe("nextTab", () => {
  it("moves right and left, and wraps at either end", () => {
    expect(nextTab("ArrowRight", 0, 3)).toBe(1);
    expect(nextTab("ArrowRight", 2, 3)).toBe(0);
    expect(nextTab("ArrowLeft", 1, 3)).toBe(0);
    expect(nextTab("ArrowLeft", 0, 3)).toBe(2);
  });

  it("goes to the first with Home and to the last with End", () => {
    expect(nextTab("Home", 2, 3)).toBe(0);
    expect(nextTab("End", 0, 3)).toBe(2);
  });

  it("leaves any other key, and an empty row, to the browser", () => {
    expect(nextTab("Tab", 0, 3)).toBeNull();
    expect(nextTab("Enter", 1, 3)).toBeNull();
    expect(nextTab("ArrowDown", 1, 3)).toBeNull();
    expect(nextTab("ArrowRight", 0, 0)).toBeNull();
  });

  it("treats a row with no selected tab as if the first were selected", () => {
    expect(nextTab("ArrowRight", -1, 3)).toBe(1);
    expect(nextTab("ArrowLeft", -1, 3)).toBe(2);
  });

  it("keeps a single tab where it is", () => {
    expect(nextTab("ArrowRight", 0, 1)).toBe(0);
    expect(nextTab("ArrowLeft", 0, 1)).toBe(0);
  });
});
