import AxeBuilder from "@axe-core/playwright";
// Playwright's own test, not ./base: base's goto waits 10 s for the map region, which a failed bundle never draws.
import { expect, test } from "@playwright/test";
import { SERVED_COPY } from "../src/data/strings.served";
import { goByRail } from "./helpers";

// A route whose page fails to load keeps the page frame and says so (WCAG 2.2 SC 4.1.3 and 2.4.2, #1841): the map's on-demand module is refused, the frame, its title and the rail stay,
// the failure is an alert holding the served row, and following the rail away clears it.

for (const lang of ["en", "ja"] as const)
  test(`the map's module refused: the frame stays and says so, and the rail leads away, ${lang}`, async ({ page }) => {
    await page.route(/src\/pages\/MapPage\.tsx/, (route) => route.abort());
    await page.goto(`/map?lang=${lang}`);

    const alert = page.getByTestId("route-load-failed");
    await expect(alert).toHaveText(SERVED_COPY["shell"]![lang]!["Shell, load failed"]!);
    await expect(alert).toHaveAttribute("role", "alert");
    await expect(page.getByTestId("page-title")).toHaveText(
      SERVED_COPY["workbench"]![lang]!["Navigation, net-flow analysis"]!,
    );
    await expect(page.getByTestId("rail")).toBeVisible();
    await expect(page).toHaveTitle(/PGDT$/);
    expect((await new AxeBuilder({ page }).analyze()).violations).toEqual([]);

    await goByRail(page, "/data");
    await expect(page.getByTestId("datasets-page")).toBeVisible();
    await expect(alert).toHaveCount(0);
  });
