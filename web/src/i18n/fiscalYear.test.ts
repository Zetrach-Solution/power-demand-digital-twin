import { describe, expect, it } from "vitest";
import type { Copy } from "@/data/types";
import { createI18n } from "./index";

// Synthetic rows in the copy's shape: one that states the served year, one that names a year of its own, the selector's year label and one with a figure.
const copy: Copy = {
  shell: {
    en: {
      heading: "FY{fy}, April to March",
      fixed: "Distribution capture, FY2024 (%)",
      year: "FY{fy}",
      figure: "{kn:stations.headline} substations, FY{fy}",
    },
    ja: {
      heading: "{fy}年度(4月〜3月)",
      fixed: "2024年度の配電捕捉(%)",
      year: "{fy}年度",
      figure: "配変{kn:stations.headline}か所、{fy}年度",
    },
  },
};
const kn = { stations: { headline: 1234 } };

describe("createI18n and the served fiscal year", () => {
  it("fills {fy} in every row with the year it is built for, in both languages", () => {
    const en = createI18n(copy, kn, "en", 2022).getFixedT("en", "shell");
    const ja = createI18n(copy, kn, "ja", 2022).getFixedT("ja", "shell");
    expect(en("heading")).toBe("FY2022, April to March");
    expect(ja("heading")).toBe("2022年度(4月〜3月)");
    expect(en("figure")).toBe("1,234 substations, FY2022");
    expect(ja("figure")).toBe("配変1,234か所、2022年度");
  });
  it("leaves a row that names its own year as it is", () => {
    const en = createI18n(copy, kn, "en", 2022).getFixedT("en", "shell");
    expect(en("fixed")).toBe("Distribution capture, FY2024 (%)");
  });
  it("lets a call name another year, as the selector's options do, and writes the year as a whole number", () => {
    const en = createI18n(copy, kn, "en", 2024).getFixedT("en", "shell");
    expect(en("year")).toBe("FY2024");
    expect(en("year", { fy: 2022 })).toBe("FY2022");
    expect(en("heading")).toBe("FY2024, April to March");
  });
});
