import { describe, expect, it } from "vitest";
import { headroomCardState } from "./cardState";

describe("headroomCardState", () => {
  it("is pending while the first call (or its retry) runs", () => {
    expect(headroomCardState({ data: undefined, isError: false })).toBe("pending");
  });
  it("is an error when the call failed with nothing loaded", () => {
    expect(headroomCardState({ data: undefined, isError: true })).toBe("error");
  });
  it("is no value only on a settled null (the API's 404)", () => {
    expect(headroomCardState({ data: null, isError: false })).toBe("none");
  });
  it("is a value when the record arrived", () => {
    expect(headroomCardState({ data: { median: 1 }, isError: false })).toBe("value");
  });
  it("keeps what was shown when a refetch fails after earlier data", () => {
    expect(headroomCardState({ data: { median: 1 }, isError: true })).toBe("value");
    expect(headroomCardState({ data: null, isError: true })).toBe("none");
  });
});
