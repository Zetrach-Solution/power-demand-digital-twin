import { readFileSync } from "node:fs";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { leakedIdentifier } from "../src/data/identifierGuard";
import { sizeLabel } from "../src/lib/datasets";
import { SERVED_COPY } from "../src/data/strings.served";

// The Data page v3, slice 1 (#351): one table of the datasets the catalogue route lists, grouped, with a search, group chips, a format switch and one download per row; a phone list.
// The fixture stands in for the route; a development build plays its states with ?datasets=.

const row = (lang: "en" | "ja", key: string, ns = "workbench") => SERVED_COPY[ns]![lang][key]!;
const fill = (text: string, vars: Record<string, string | number>) =>
  Object.entries(vars).reduce((s, [k, v]) => s.replaceAll(`{${k}}`, String(v)), text);
const catalogue = () => createFixtureData("member").getDatasets();
const title = (lang: "en" | "ja", copy: string) => row(lang, `${copy.slice(copy.indexOf(".") + 1)}, title`);

/** The row of a dataset as the page draws it at this width: the table's row from a tablet up, the list's item on a phone. */
const rowOf = (page: Page, phone: boolean, id: string) =>
  page.getByTestId(phone ? `dataset-item-${id}` : `dataset-row-${id}`);
const buttonOf = (page: Page, phone: boolean, id: string) =>
  page.getByTestId(phone ? `dataset-download-list-${id}` : `dataset-download-${id}`);

const open = async (page: Page, query = "", lang: "en" | "ja" = "en") => {
  await page.goto(`/data?lang=${lang}${query}`);
  await expect(page.getByTestId("datasets-page")).toBeVisible();
};

for (const lang of ["en", "ja"] as const)
  test(`the page draws every dataset the route lists, in its groups and order, and nothing else: ${lang}`, async ({
    page,
  }, info) => {
    const phone = info.project.name === "phone";
    const { datasets } = await catalogue();
    await open(page, "", lang);
    await expect(page.getByTestId("datasets-count")).toHaveText(
      fill(row(lang, "Datasets, count"), { n: datasets.length }),
    );
    const drawn = page.locator(phone ? '[data-testid^="dataset-item-"]' : '[data-testid^="dataset-row-"]');
    await expect(drawn).toHaveCount(datasets.length);
    expect(
      await drawn.evaluateAll((els) =>
        els.map((e) => e.getAttribute("data-testid")!.replace(/^dataset-(item|row)-/, "")),
      ),
    ).toEqual(datasets.map((d) => d.id));
    for (const d of datasets) await expect(rowOf(page, phone, d.id)).toContainText(title(lang, d.copy));
    // One chip for All and one per group the route lists; no chip, heading or placeholder for a group with no dataset.
    const groups = [...new Set(datasets.map((d) => d.group))];
    await expect(page.getByTestId("datasets-chips").getByRole("button")).toHaveCount(1 + groups.length);
    await expect(page.getByTestId("datasets-chip-measured")).toHaveCount(0);
    await expect(page.getByTestId("datasets-chip-mesh")).toHaveCount(0);
    // No run id, estimate version or build id anywhere on the page.
    expect(leakedIdentifier(await page.locator("body").innerText())).toBeNull();
    await expect(page.locator("body")).not.toContainText("[missing copy");
    // At this width nothing scrolls sideways.
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth + 1)).toBe(true);
  });

for (const lang of ["en", "ja"] as const)
  test(`while the list loads the page shows a busy loading region under its heading, then the list replaces it: ${lang}`, async ({
    page,
  }, info) => {
    const phone = info.project.name === "phone";
    await open(page, "&datasets=slow", lang);
    const loading = page.getByTestId("datasets-page").getByTestId("panel-loading");
    // Never an empty area under the heading: the region says it is busy, with the loading words for a screen reader (WCAG 2.2 SC 4.1.3).
    await expect(loading).toBeVisible();
    await expect(loading).toHaveAttribute("aria-busy", "true");
    await expect(loading).toHaveAttribute("role", "status");
    await expect(loading).toContainText(row(lang, "Shell, loading", "shell"));
    await expect(rowOf(page, phone, "station_register")).toBeVisible();
    await expect(page.getByTestId("datasets-page").locator('[aria-busy="true"]')).toHaveCount(0);
    await expect(loading).toHaveCount(0);
  });

test("a dataset the route adds appears with no change to the page, and one it drops disappears", async ({
  page,
}, info) => {
  const phone = info.project.name === "phone";
  const { datasets } = await catalogue();
  await open(page, "&datasets=extra");
  await expect(rowOf(page, phone, "fixture_extra")).toBeVisible();
  await expect(page.getByTestId("datasets-chip-mesh")).toBeVisible();
  await expect(page.getByTestId("datasets-count")).toHaveText(
    fill(row("en", "Datasets, count"), { n: datasets.length + 1 }),
  );
  await open(page, "&datasets=less");
  await expect(rowOf(page, phone, "estimated_pv")).toHaveCount(0);
  await expect(page.getByTestId("datasets-count")).toHaveText(
    fill(row("en", "Datasets, count"), { n: datasets.length - 1 }),
  );
});

test("when no dataset can be downloaded the page says so beside a link to the station grid, and draws no table, chip or placeholder", async ({
  page,
}) => {
  const register = row("en", "Shell, navigation, register", "shell");
  for (const state of ["refused", "empty"]) {
    await open(page, `&datasets=${state}`);
    await expect(page.getByTestId("datasets-unavailable")).toHaveText(
      `${row("en", "Datasets, unavailable")} ${register}`,
    );
    await expect(page.getByTestId("datasets-table")).toHaveCount(0);
    await expect(page.getByTestId("datasets-chips")).toHaveCount(0);
    await expect(page.getByTestId("data-tab-register")).toBeVisible();
  }
  // The page is not a dead end: its link opens the grid.
  await page.getByTestId("datasets-to-grid").click();
  await expect(page).toHaveURL(/\/data\/stations\?lang=en$/);
  await expect(page.getByTestId("station-grid")).toBeVisible();
});

test("the Data tabs move between the datasets and the station grid, keeping the language", async ({ page }) => {
  for (const lang of ["en", "ja"] as const) {
    await open(page, "", lang);
    const download = page.getByTestId("data-tab-download");
    const register = page.getByTestId("data-tab-register");
    await expect(download).toHaveText(row(lang, "Data, tab, download"));
    await expect(register).toHaveText(row(lang, "Shell, navigation, register", "shell"));
    await expect(download).toHaveAttribute("aria-selected", "true");
    await register.click();
    await expect(page).toHaveURL(new RegExp(`/data/stations\\?lang=${lang}$`));
    await expect(page.getByTestId("station-grid")).toBeVisible();
    await expect(page.getByTestId("data-tab-register")).toHaveAttribute("aria-selected", "true");
    await page.getByTestId("data-tab-download").click();
    await expect(page.getByTestId("datasets-page")).toBeVisible();
  }
});

test("the search finds a dataset by a column's name, the chips narrow to a group, and both live in the address", async ({
  page,
}, info) => {
  const phone = info.project.name === "phone";
  const { datasets } = await catalogue();
  await open(page);
  await page.getByTestId("datasets-search").fill("estimated_pv_mw");
  await expect(page).toHaveURL(/q=estimated_pv_mw/);
  const drawn = page.locator(phone ? '[data-testid^="dataset-item-"]' : '[data-testid^="dataset-row-"]');
  await expect(drawn).toHaveCount(1);
  await expect(rowOf(page, phone, "estimated_pv")).toBeVisible();
  await expect(page.getByTestId("datasets-result")).toContainText(
    fill(row("en", "Datasets, result"), { shown: 1, total: datasets.length }),
  );
  await expect(page.getByTestId("datasets-chip-all")).toContainText("1");
  await page.getByTestId("datasets-search").fill("no dataset has this");
  await expect(drawn).toHaveCount(0);
  await expect(page.getByTestId("datasets-result")).toContainText(
    fill(row("en", "Datasets, no match"), { text: "no dataset has this" }),
  );
  await page.getByTestId("datasets-clear").click();
  await expect(drawn).toHaveCount(datasets.length);
  // A group chip shows that group's rows only; All shows every row again.
  await page.getByTestId("datasets-chip-register_grid").click();
  await expect(page).toHaveURL(/group=register_grid/);
  await expect(drawn).toHaveCount(datasets.filter((d) => d.group === "register_grid").length);
  await expect(page.getByTestId("datasets-chip-register_grid")).toHaveAttribute("aria-pressed", "true");
  await page.getByTestId("datasets-chip-all").click();
  await expect(drawn).toHaveCount(datasets.length);
});

test("a row's button saves the dataset's file in the chosen format, byte for byte, with the size the row states", async ({
  page,
}, info) => {
  const phone = info.project.name === "phone";
  const { datasets } = await catalogue();
  const register = datasets.find((d) => d.id === "station_register")!;
  await open(page);
  // Parquet is the default format; CSV is one press away and is kept in the address.
  await expect(page.getByTestId("datasets-format-parquet")).toHaveAttribute("aria-pressed", "true");
  await page.getByTestId("datasets-format-csv").click();
  await expect(page).toHaveURL(/format=csv/);
  const csv = register.files.find((f) => f.format === "csv")!;
  const button = buttonOf(page, phone, "station_register");
  // The button's name says what it saves, in which format and how large, before the press.
  await expect(button).toHaveAccessibleName(
    new RegExp(`CSV.*${sizeLabel(csv.bytes, "en").replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}`),
  );
  const [file] = await Promise.all([page.waitForEvent("download"), button.click()]);
  expect(file.suggestedFilename()).toBe("pgdt_station_register_2026-10-20.csv");
  const bytes = readFileSync((await file.path())!);
  expect(bytes.length).toBe(csv.bytes);
  const lines = bytes
    .toString("utf-8")
    .split("\n")
    .filter((l) => l && !(l.charCodeAt(0) === 0xfeff ? l.slice(1) : l).startsWith("#"));
  expect(lines[0]).toBe(register.columns.map((c) => c.name).join(","));
  expect(lines.length - 1).toBe(csv.rows);
  expect(leakedIdentifier(bytes.toString("utf-8"))).toBeNull();
  // An hourly dataset holds every substation for every hour.
  const net = datasets.find((d) => d.id === "estimated_net_flow")!;
  expect(net.files[0]!.rows).toBe(net.stations * 8760);
});

test("a file that fails to download says so, and the next press tries again", async ({ page }, info) => {
  const phone = info.project.name === "phone";
  await open(page, "&datasets=download-500");
  await buttonOf(page, phone, "station_register").click();
  await expect(page.getByTestId("datasets-download-failed")).toHaveText(row("en", "Datasets, download, failed"));
  await expect(buttonOf(page, phone, "station_register")).toBeEnabled();
});

test("on a phone the rows are a list, each with a 44 px download button and no table", async ({ page }, info) => {
  test.skip(info.project.name !== "phone", "the phone's list");
  await open(page);
  await expect(page.getByTestId("datasets-table")).toBeHidden();
  await expect(page.getByTestId("datasets-list")).toBeVisible();
  for (const b of await page.locator('[data-testid^="dataset-download-list-"]').all()) {
    const box = (await b.boundingBox())!;
    expect(box.height).toBeGreaterThanOrEqual(44);
    expect(box.width).toBeGreaterThanOrEqual(44);
  }
});

test("on a phone a file packed as a ZIP has no button, and says to download it on a computer", async ({
  page,
}, info) => {
  test.skip(info.project.name !== "phone", "the phone's list");
  const { datasets } = await catalogue();
  // As the route packs them: an hourly dataset's CSV is a ZIP of a CSV per area.
  await open(page, "&datasets=zip&format=csv");
  for (const d of datasets) {
    const zip = d.grain === "station_hour";
    await expect(page.getByTestId(`dataset-download-list-${d.id}`)).toHaveCount(zip ? 0 : 1);
    if (zip)
      await expect(page.getByTestId(`dataset-phone-zip-${d.id}`)).toHaveText(
        row("en", "Datasets, packaging, zip, phone"),
      );
  }
  expect(datasets.some((d) => d.grain === "station_hour")).toBe(true);
  // The Parquet file of the same dataset is one press away.
  await page.getByTestId("datasets-format-parquet").click();
  await expect(page.getByTestId("dataset-download-list-estimated_net_flow")).toBeVisible();
});

test("the station grid has moved to the Data section's second page, and the Data entry stays current there", async ({
  page,
}) => {
  await page.goto("/data/stations?lang=en");
  await expect(page.getByTestId("station-grid")).toBeVisible();
  await expect(page.getByTestId("rail").locator('[aria-current="page"]')).toHaveText("Data");
});
