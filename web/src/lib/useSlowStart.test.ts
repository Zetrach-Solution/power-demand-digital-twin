import { describe, expect, it } from "vitest";
import { slowStartPrompt } from "./useSlowStart";

const rows: Record<string, string> = { "Slow start, line": "Slow.", "Slow start, retry": "Retry" };
const served = (key: string) => rows[key];
const retry = () => undefined;

describe("the slow-start prompt", () => {
  it("is none while the load is within its budget", () => {
    expect(slowStartPrompt(false, served, retry)).toBeUndefined();
  });

  it("is the line and the retry once the load is slow, and its retry is the one given", () => {
    expect(slowStartPrompt(true, served, retry)).toEqual({ line: "Slow.", retry: "Retry", onRetry: retry });
  });

  it("is none when either row is not served: no row, no line", () => {
    for (const missing of Object.keys(rows)) {
      const row = (key: string) => (key === missing ? undefined : rows[key]);
      expect(slowStartPrompt(true, row, retry)).toBeUndefined();
    }
  });
});
