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
    // The Japanese is written as escapes (the language rule): "{fy} nendo (April to March)", "FY2024 distribution capture (%)", "{fy} nendo",
    // "{kn:stations.headline} distribution substations, {fy} nendo".
    ja: {
      heading: "{fy}\u{5e74}\u{5ea6}(4\u{6708}\u{301c}3\u{6708})",
      fixed: "2024\u{5e74}\u{5ea6}\u{306e}\u{914d}\u{96fb}\u{6355}\u{6349}(%)",
      year: "{fy}\u{5e74}\u{5ea6}",
      figure: "\u{914d}\u{5909}{kn:stations.headline}\u{304b}\u{6240}\u{3001}{fy}\u{5e74}\u{5ea6}",
    },
  },
};
const kn = { stations: { headline: 1234 } };

describe("createI18n and the served fiscal year", () => {
  it("fills {fy} in every row with the year it is built for, in both languages", () => {
    const en = createI18n(copy, kn, "en", 2022).getFixedT("en", "shell");
    const ja = createI18n(copy, kn, "ja", 2022).getFixedT("ja", "shell");
    expect(en("heading")).toBe("FY2022, April to March");
    expect(ja("heading")).toBe("2022\u{5e74}\u{5ea6}(4\u{6708}\u{301c}3\u{6708})");
    expect(en("figure")).toBe("1,234 substations, FY2022");
    expect(ja("figure")).toBe("\u{914d}\u{5909}1,234\u{304b}\u{6240}\u{3001}2022\u{5e74}\u{5ea6}");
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
