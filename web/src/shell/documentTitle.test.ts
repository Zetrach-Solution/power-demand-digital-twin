import { describe, expect, it } from "vitest";
import { documentTitle } from "./documentTitle";
import { PRODUCT_MARK } from "./Mark";

describe("documentTitle", () => {
  it("names the page, then the product mark, with a middle dot between", () => {
    expect(documentTitle("Data")).toBe("Data · PGDT");
    expect(documentTitle("概要")).toBe("概要 · PGDT");
  });

  it("is the mark alone where there is no page name", () => {
    expect(documentTitle("")).toBe("PGDT");
  });

  it("ends with the mark the top bar shows", () => {
    expect(PRODUCT_MARK).toBe("PGDT");
    expect(documentTitle("Monitoring").endsWith(PRODUCT_MARK)).toBe(true);
  });
});
