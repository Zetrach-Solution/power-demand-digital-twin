import { expect, test, type Page } from "./base";
import { SERVED_COPY } from "../src/data/strings.served";

// The Data page's downloads say what is happening while a file is made, and why there is none, on one status line that is in the DOM from the first
// paint (WCAG 2.2 SC 4.1.3), as the series download and the headroom map's file do; the pressed button keeps focus (SC 2.4.3). The words are served rows.

const row = (lang: "en" | "ja", key: string, ns = "workbench") => SERVED_COPY[ns]![lang][key]!;
const buttonOf = (page: Page, phone: boolean, id: string) =>
  page.getByTestId(phone ? `dataset-download-list-${id}` : `dataset-download-${id}`);

for (const lang of ["en", "ja"] as const) {
  test(`a download says it is preparing the file on a status line, then clears it and keeps focus: ${lang}`, async ({
    page,
  }, info) => {
    const phone = info.project.name === "phone";
    await page.goto(`/data?lang=${lang}&datasets=slow`);
    await expect(page.getByTestId("datasets-page")).toBeVisible();
    const state = page.getByTestId("datasets-download-state");
    // Before any press the line is there, a status, and says nothing.
    await expect(state).toBeAttached();
    await expect(state).toHaveAttribute("role", "status");
    await expect(state).toHaveText("");
    const button = buttonOf(page, phone, "station_register");
    await button.focus();
    const saved = page.waitForEvent("download");
    await page.keyboard.press("Enter");
    await expect(state).toHaveText(row(lang, "Series download, preparing", "workbench-controls"));
    await saved;
    await expect(state).toHaveText("");
    await expect(button).toBeFocused();
  });

  test(`a failed download says so inside the status line: ${lang}`, async ({ page }, info) => {
    const phone = info.project.name === "phone";
    await page.goto(`/data?lang=${lang}&datasets=download-500`);
    await expect(page.getByTestId("datasets-page")).toBeVisible();
    await buttonOf(page, phone, "station_register").press("Enter");
    await expect(
      page.getByTestId("datasets-download-state").getByTestId("datasets-download-failed"),
    ).toHaveText(row(lang, "Datasets, download, failed"));
  });
}
