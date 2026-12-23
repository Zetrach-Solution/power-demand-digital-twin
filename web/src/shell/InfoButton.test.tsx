import { describe, expect, it } from "vitest";
import { SERVED_COPY } from "@/data/strings.served";

// The info panel's close control is named by its own served row, never by the opener's (WCAG 2.2 SC 4.1.2): a screen reader announces it as a close, not as a second "About" button.
describe("the info panel's close row", () => {
  for (const lang of ["en", "ja"] as const)
    it(`is served and differs from the info button's name: ${lang}`, () => {
      const rows = SERVED_COPY["workbench"]![lang]!;
      expect(rows["Top bar, info, close"]).toBeTruthy();
      expect(rows["Top bar, info, close"]).not.toBe(rows["Top bar, info, name"]);
    });
});
