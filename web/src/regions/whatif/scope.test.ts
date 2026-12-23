import { describe, expect, it } from "vitest";
import { createFixtureData, FIXTURE_YEAR } from "@/data/fixture";
import { SERVED_COPY } from "@/data/strings.served";
import type { ScenarioBaseCase } from "@/data/types";
import { createI18n } from "@/i18n";
import { nf } from "@/lib/time";
import { reportOf, resultScope, scopeLine, type ReportInput } from "./whatIf";

// The result's scope (#1875): one function gives the substation, area, weather year, data date and hour basis to the printed header and the tab's line.

const HOURS = FIXTURE_YEAR.hours;
const served: ScenarioBaseCase = { model_name: "estimate", alias: "champion", weather_year: 2024 };
const tOf = (lang: "en" | "ja") => createI18n(SERVED_COPY, {}, lang).getFixedT(lang, "headroom");
const scopeOf = (over: Partial<Parameters<typeof resultScope>[0]> = {}, lang: "en" | "ja" = "en") =>
  resultScope(
    {
      station: "A/1",
      name: "Station One",
      area: "Area A",
      runs: [{ base_case: served, base_case_current: true }],
      builtAt: "2026-10-20T03:00:00Z",
      served,
      series: new Float32Array(HOURS),
      ...over,
    },
    tOf(lang),
    lang,
  );

describe("resultScope", () => {
  it("gives the substation, area, weather year and data date rows, as the printed header gave them", () => {
    const t = tOf("en");
    expect(scopeOf().rows).toEqual([
      [t("What-if, report, substation"), "Station One (A/1)"],
      [t("What-if, report, area"), "Area A"],
      [t("What-if, assumptions, weather year"), "2024"],
      [t("What-if, assumptions, data date"), "20 October 2026"],
    ]);
  });
  it("counts the hour basis as the served series' length, never a written number", () => {
    for (const length of [HOURS, 24, 100]) expect(scopeOf({ series: new Float32Array(length) }).hours).toBe(length);
  });
  it("gives no hour basis for a run on an earlier build, one that records no build, another base case or no served year", () => {
    const other = { ...served, weather_year: served.weather_year - 1 };
    expect(scopeOf({ runs: [{ base_case: served, base_case_current: false }] }).hours).toBeNull();
    expect(scopeOf({ runs: [{ base_case: served, base_case_current: null }] }).hours).toBeNull();
    expect(scopeOf({ runs: [{ base_case: other, base_case_current: true }] }).hours).toBeNull();
    expect(scopeOf({ served: undefined }).hours).toBeNull();
    expect(scopeOf({ series: undefined }).hours).toBeNull();
    expect(scopeOf({ series: new Float32Array(0) }).hours).toBeNull();
  });
  it("gives a comparison's hour basis only when both runs are on the served base case", () => {
    const on = { base_case: served, base_case_current: true };
    expect(scopeOf({ runs: [on, on] }).hours).toBe(HOURS);
    expect(scopeOf({ runs: [on, { ...on, base_case_current: false }] }).hours).toBeNull();
  });
  it("joins the rows in one line, then says what the hour counts are out of, in either language", () => {
    for (const lang of ["en", "ja"] as const) {
      const t = tOf(lang);
      const scope = scopeOf({}, lang);
      const line = scopeLine(scope, t, lang);
      expect(line).toHaveLength(2);
      const list = new Intl.ListFormat(lang === "ja" ? "ja-JP" : "en-GB", { type: "conjunction", style: "narrow" });
      expect(line[0]).toBe(list.format(scope.rows.map(([k, v]) => `${k} ${v}`)));
      expect(line[0]).not.toMatch(/ and /); // a list of facts, not a sentence
      expect(line[1]).toBe(t("What-if, scope, out of", { hours: nf(HOURS, lang, 0) }));
      expect(scopeLine(scopeOf({ series: null }, lang), t, lang)).toEqual([line[0]]);
    }
  });
});

describe("reportOf's header", () => {
  const header = async (over: Partial<ReportInput> = {}) => {
    const t = tOf("en");
    const sections = reportOf(
      {
        run: { modifications: [], base_case: served, base_case_current: true, spec_hash: "abc123" },
        kpis: [],
        station: "A/1",
        name: "Station One",
        area: "Area A",
        year: null,
        hourly: null,
        curtailed: { load: null, pv: null },
        builtAt: "2026-10-20T03:00:00Z",
        printedOn: "2026-12-22",
        sources: (await createFixtureData("member").getRegisterSources())!,
        ...over,
      },
      t,
      "en",
    );
    return { t, rows: sections[0]!.kind === "header" ? sections[0]!.rows : [] };
  };
  it("is unchanged but for the hour-basis row, which sits before the day printed", async () => {
    const before = (await header()).rows;
    const { t, rows } = await header({ served, series: new Float32Array(HOURS) });
    const basis: [string, string] = [
      t("What-if, scope, hours"),
      t("What-if, scope, hours, value", { hours: nf(HOURS, "en", 0) }),
    ];
    expect(rows).toEqual([...before.slice(0, -1), basis, before.at(-1)]);
    expect(before.map(([, v]) => v)).toEqual([
      "Station One (A/1)",
      "Area A",
      "2024",
      "20 October 2026",
      "22 December 2026",
    ]);
  });
  it("prints no hour basis for a run on an earlier build", async () => {
    const run = { modifications: [], base_case: served, base_case_current: false, spec_hash: "abc123" };
    const { rows } = await header({ run, served, series: new Float32Array(HOURS) });
    expect(rows).toEqual((await header({ run })).rows);
  });
});
