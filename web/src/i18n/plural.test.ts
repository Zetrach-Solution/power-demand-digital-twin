import { describe, expect, it } from "vitest";
import { FIXTURE_YEAR } from "@/data/fixture";
import { SERVED_COPY } from "@/data/strings.served";
import { createI18n } from "./index";

// The product manager's plural rows: English has a `_one` variant used when the count is 1, the bare key is every other count and the fallback; Japanese has
// the bare key only. The loader keeps keys as written (commas and spaces), so a `_one` suffix must reach i18next unsplit.
const KEYS = ["No value, count", "Mark, flow exceeds capacity"] as const;
const params = (n: number) => ({ count: n, excluded: n, total: 5968, hours: n });

describe("plural copy rows", () => {
  // The flow-exceeds row names the served fiscal year ({fy}): the fixture's.
  const en = createI18n(SERVED_COPY, {}, "en", FIXTURE_YEAR.fiscalYear);
  const ja = createI18n(SERVED_COPY, {}, "ja");
  it("the served copy has the _one variants for the English rows and none for the Japanese", () => {
    for (const k of KEYS) {
      expect(SERVED_COPY["headroom"]!.en[`${k}_one`], k).toBeTruthy();
      expect(SERVED_COPY["headroom"]!.ja[`${k}_one`], k).toBeUndefined();
    }
  });
  it("English picks the singular for 1 and the bare row for every other count, including 0", () => {
    expect(en.t("No value, count", { ns: "headroom", ...params(1) })).toBe(
      "1 of 5968 substations shows no reverse-flow headroom value.",
    );
    for (const n of [0, 2, 5])
      expect(en.t("No value, count", { ns: "headroom", ...params(n) })).toBe(
        `${n} of 5968 substations show no reverse-flow headroom value.`,
      );
    expect(en.t("Mark, flow exceeds capacity", { ns: "headroom", ...params(1) })).toMatch(/^In 1 hour of FY2024/);
    expect(en.t("Mark, flow exceeds capacity", { ns: "headroom", ...params(3) })).toMatch(/^In 3 hours of FY2024/);
  });
  it("the grid-web ranking rows load the same way, internal and member", () => {
    expect(en.t("Ranking, left out", { ns: "grid-web", ...params(1) })).toMatch(
      /^1 substation is left out of this count/,
    );
    expect(en.t("Ranking, left out", { ns: "grid-web", ...params(2) })).toMatch(/^2 substations/);
    expect(en.t("Ranking, left out, internal", { ns: "grid-web", ...params(1) })).toMatch(/^1 substation is left out/);
  });
  it("Japanese has no plural: the bare row for every count, never a missing-copy marker", () => {
    for (const n of [0, 1, 2]) {
      const text = ja.t("No value, count", { ns: "headroom", ...params(n) });
      expect(text).toBe(`5968か所の配変のうち${n}か所には、逆潮流の余地の値がありません。`); // cjk-ok: ja-ui
    }
  });
});

describe("map note plural rows", () => {
  const en = createI18n(SERVED_COPY, {}, "en");
  const ja = createI18n(SERVED_COPY, {}, "ja");
  // The wording is the product manager's and changes; what this pins is which row is chosen: the `_one` row for one, the bare row otherwise.
  const rows = SERVED_COPY["grid-web"]!;
  const fill = (row: string, values: Record<string, number>) =>
    Object.entries(values).reduce((text, [k, v]) => text.replaceAll(`{${k}}`, String(v)), row);
  it("English uses the singular for one substation and the bare row otherwise", () => {
    expect(en.t("Map note, not drawn", { ns: "grid-web", n_unplaced: 1, count: 1 })).toBe(
      fill(rows.en["Map note, not drawn_one"]!, { n_unplaced: 1 }),
    );
    expect(en.t("Map note, not drawn", { ns: "grid-web", n_unplaced: 2, count: 2 })).toBe(
      fill(rows.en["Map note, not drawn"]!, { n_unplaced: 2 }),
    );
    expect(fill(rows.en["Map note, not drawn_one"]!, { n_unplaced: 1 })).not.toBe(
      fill(rows.en["Map note, not drawn"]!, { n_unplaced: 1 }),
    );
  });
  it("Japanese has the bare row for one", () => {
    expect(ja.t("Map note, not drawn", { ns: "grid-web", n_unplaced: 1, count: 1 })).toBe(
      fill(rows.ja["Map note, not drawn"]!, { n_unplaced: 1 }),
    );
  });
});

describe("the build-time row", () => {
  it("is the approved row, in both languages", async () => {
    const { BUILD_TIME_COPY } = await import("@/data/strings.buildtime");
    expect(BUILD_TIME_COPY.en).toBe(SERVED_COPY["workbench-controls"]!.en["App, copy failed to load"]);
    expect(BUILD_TIME_COPY.ja).toBe(SERVED_COPY["workbench-controls"]!.ja["App, copy failed to load"]);
    expect(BUILD_TIME_COPY.en.length).toBeGreaterThan(10);
    expect(BUILD_TIME_COPY.ja.length).toBeGreaterThan(10);
  });
});
