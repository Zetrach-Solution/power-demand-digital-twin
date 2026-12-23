import { describe, expect, it } from "vitest";
import cases from "../../../../tests/fixtures/scenario_assumption_cases.json";
import type { RegisterSource } from "@/data/types";
import { createI18n } from "@/i18n";
import { assumptionsOf, assumptionsText } from "./whatIf";

// The run's assumption lines every What-if file's header carries (#1897): the shared vectors, which tests/unit/test_api_scenario_runs.py holds
// scenario_export.assumptions to, through the panel's own rows and text. The rows are picked by label: the file carries the others already.

type Case = {
  name: string;
  lang: "en" | "ja";
  weather_year: number | null;
  margin: number;
  copy: Record<string, string>;
  sources: unknown[];
  want: string[];
};

describe("assumptionsOf and assumptionsText, on the shared vectors", () => {
  for (const c of cases.cases as Case[])
    it(c.name, () => {
      const i18n = createI18n({ headroom: { en: {}, ja: {}, [c.lang]: c.copy } }, {}, c.lang);
      const t = i18n.getFixedT(c.lang, "headroom");
      const sources = c.sources as RegisterSource[];
      const run = {
        spec_hash: "h",
        modifications: [],
        base_case:
          c.weather_year === null ? null : { model_name: "m", alias: "champion", weather_year: c.weather_year },
      } as unknown as Parameters<typeof assumptionsOf>[0];
      const rows = assumptionsOf(run, { operating_margin: c.margin }, undefined, sources, t, { lang: c.lang });
      const labels = new Set([
        c.copy["What-if, assumptions, weather year"],
        c.copy["What-if, hourly, margin"],
        ...sources.map((s) => s[c.lang].source),
      ]);
      expect(assumptionsText(rows.filter((r) => labels.has(r.label))).split("\n")).toEqual(c.want);
    });
});
