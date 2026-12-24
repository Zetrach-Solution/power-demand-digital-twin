import { describe, expect, it } from "vitest";
import { queryState } from "./queryState";

describe("queryState", () => {
  it("is pending while the first call (or its retry) runs", () => {
    expect(queryState({ data: undefined, isError: false })).toBe("pending");
  });
  it("is an error when the call failed with nothing loaded", () => {
    expect(queryState({ data: undefined, isError: true })).toBe("error");
  });
  it("is no value only on a settled null (the API's 404)", () => {
    expect(queryState({ data: null, isError: false })).toBe("none");
  });
  it("is a value when the record arrived", () => {
    expect(queryState({ data: { median: 1 }, isError: false })).toBe("value");
  });
  it("keeps what was shown when a refetch fails after earlier data", () => {
    expect(queryState({ data: { median: 1 }, isError: true })).toBe("value");
    expect(queryState({ data: null, isError: true })).toBe("none");
  });
  it("keeps a station's year, the KPI strip's figures, when a later call fails", () => {
    const year = { net: [1.5], pv: [0.2], gross: [1.7] };
    expect(queryState({ data: year, isError: false })).toBe("value");
    expect(queryState({ data: year, isError: true })).toBe("value");
  });
});
