import { readFileSync } from "node:fs";
import { expect, test, type Page } from "./base";
import { createFixtureData } from "../src/data/fixture";
import { SERVED_COPY } from "../src/data/strings.served";
import { open, show } from "./helpers";

// A flexible load's firm size and curtailment in the result file a member takes away (#1694): on the fixture, the downloaded CSV holds the part's
// connection rows after its KPIs, labelled "What-if, file, part" with the "What-if, flexible" rows. English and Japanese. The fixture's figures are
// synthetic: the test reads the rows, never a typed figure. The printed report does not carry them yet: with them it no longer fits one A4 page (#1694).

const data = createFixtureData("member");
async function stationWithLoad(): Promise<string> {
  for (const u of (await data.getBundle()).units) if (await data.getHeadroom(u.key, "load")) return u.key;
  throw new Error("the fixture has no station with a load headroom value");
}

async function signInWithOrganisation(page: Page) {
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    m.setSignedIn({ account: "Test User", organisation: "fixture-org", signOut: async () => undefined });
  });
}

for (const lang of ["en", "ja"] as const)
  test(`a flexible load's firm size and curtailment are in the downloaded result file: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "one layout carries the download");
    const rows = SERVED_COPY.headroom![lang]!;
    await open(page, `/map?layer=headroom&lang=${lang}&st=${encodeURIComponent(await stationWithLoad())}`);
    await show(page, "display");
    await signInWithOrganisation(page);
    await page.getByTestId("inspector-tab-whatif").click();
    await page.getByTestId("whatif-size_kw").fill("5000");
    await page.getByTestId("whatif-connection").selectOption("flexible");
    await page.getByTestId("whatif-submit").click();
    await expect(page.getByTestId("whatif-status")).toHaveAttribute("data-status", "succeeded", { timeout: 30_000 });

    const [file] = await Promise.all([page.waitForEvent("download"), page.getByTestId("whatif-download-csv").click()]);
    const lines = readFileSync((await file.path())!, "utf-8").split("\r\n");
    const energy = lines.find((l) => l.includes('"part1.load_curtailed_energy_kwh"'));
    expect(energy, lines.join("\n")).toBeDefined();
    const label = rows["What-if, file, part"]!.replace("{n}", "1")
      .replace("{kind}", rows["What-if, kind, demand"]!)
      .replace("{kpi}", rows["What-if, flexible, energy"]!);
    expect(energy).toContain(label);
    expect(lines.flatMap((l) => /"(part1\.[a-z_]+)"/.exec(l)?.[1] ?? [])).toEqual([
      "part1.firm_size_kw",
      "part1.load_curtailed_hours",
      "part1.load_curtailed_energy_kwh",
      "part1.load_curtailed_share",
    ]);
    await expect(page.getByTestId("whatif-download-failed")).toHaveCount(0);
  });
