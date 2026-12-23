import AxeBuilder from "@axe-core/playwright";
import { expect, test } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { fileOf, sizeLabel } from "../src/lib/datasets";
import { SERVED_COPY } from "../src/data/strings.served";

// Label in name (WCAG 2.2 SC 2.5.3, #1826): from a tablet up each dataset's download button shows words ("Whole year", "All rows"), and its accessible name starts with
// them, so a voice-control member can say what they see. The phone's button shows only an icon; its name stays the one it had.

const row = (lang: "en" | "ja", key: string, ns = "workbench") => SERVED_COPY[ns]![lang][key]!;
const fill = (text: string, vars: Record<string, string | number>) =>
  Object.entries(vars).reduce((s, [k, v]) => s.replaceAll(`{${k}}`, String(v)), text);
const title = (lang: "en" | "ja", copy: string) => row(lang, `${copy.slice(copy.indexOf(".") + 1)}, title`);

for (const lang of ["en", "ja"] as const)
  test(`each download button's name holds the words it shows and its dataset: ${lang}`, async ({ page }, info) => {
    const phone = info.project.name === "phone";
    const { datasets } = await createFixtureData("member").getDatasets();
    await page.goto(`/data?lang=${lang}`);
    await expect(page.getByTestId("datasets-page")).toBeVisible();
    let checked = 0;
    for (const d of datasets) {
      const file = fileOf(d, "parquet")!;
      if (phone) {
        if (file.packaging === "zip") continue; // a phone offers no ZIP file, so it draws no button
        await expect(page.getByTestId(`dataset-download-list-${d.id}`)).toHaveAccessibleName(
          fill(row(lang, "Datasets, download, name"), {
            dataset: title(lang, d.copy),
            format: "Parquet",
            size: sizeLabel(file.bytes, lang),
          }),
        );
      } else {
        const button = page.getByTestId(`dataset-download-${d.id}`);
        const shown = (await button.innerText()).trim();
        expect([row(lang, "Datasets, download, whole year"), row(lang, "Datasets, download, all rows")]).toContain(
          shown,
        );
        const name = (await button.getAttribute("aria-label")) ?? "";
        expect(name.startsWith(shown)).toBe(true);
        expect(name).toContain(title(lang, d.copy));
        await expect(button).toHaveAccessibleName(name);
      }
      checked++;
    }
    expect(checked).toBeGreaterThan(0);

    const result = await new AxeBuilder({ page })
      .include('[data-testid="datasets-page"]')
      .withRules(["label-content-name-mismatch"])
      .analyze();
    expect(result.violations.map((v) => `${v.id} x${v.nodes.length}`)).toEqual([]);
    // From a tablet up the rule saw the table's buttons: the check is not empty.
    if (!phone) expect(result.passes.flatMap((v) => v.nodes).length).toBeGreaterThan(0);
  });
