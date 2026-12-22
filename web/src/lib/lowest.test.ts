import { describe, expect, it } from "vitest";
import { lowestFinite } from "./lowest";

describe("the lowest hour of a series", () => {
  it("is the smallest value, signed, with its hour", () => {
    expect(lowestFinite([3, 1.5, -6.2, 0, -1])).toEqual({ value: -6.2, hour: 2 });
  });
  it("is a negative minimum where the series goes below zero, and a positive one where it never does", () => {
    expect(lowestFinite([4, 2, 9])).toEqual({ value: 2, hour: 1 });
    expect(lowestFinite([-0.5, -0.25])).toEqual({ value: -0.5, hour: 0 });
  });
  it("skips an hour with no value: a NaN is never the minimum, and never hides a later one", () => {
    expect(lowestFinite([Number.NaN, 5, Number.NaN, -2, 7])).toEqual({ value: -2, hour: 3 });
    expect(lowestFinite([Number.NaN, Number.POSITIVE_INFINITY, 4])).toEqual({ value: 4, hour: 2 });
  });
  it("gives the earliest hour when several share the minimum", () => {
    expect(lowestFinite([2, -3, 5, -3, -3])).toEqual({ value: -3, hour: 1 });
    expect(lowestFinite(Float32Array.from([1, 0, 0, 0]))).toEqual({ value: 0, hour: 1 });
  });
  it("is null where no hour has a value", () => {
    expect(lowestFinite([])).toBeNull();
    expect(lowestFinite([Number.NaN, Number.NaN])).toBeNull();
  });
});
