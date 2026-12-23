import AxeBuilder from "@axe-core/playwright";
import { SERVED_COPY } from "../src/data/strings.served";
import { expect, test, type Page } from "./base";
import { open } from "./helpers";

// The screen's number fields (docs/design/spec-screening.md, #1773): a field the screen cannot read says under itself what to type, in a message linked to the field and announced once
// through a polite live region, and screens nothing; full-width digits typed with a Japanese IME are read as numbers. In en and ja, on the synthetic fixture.

/** The field's message: shown, the field's aria-describedby and aria-errormessage, inside a polite live region, with the row's text. */
async function expectMessage(page: Page, field: string, text: string) {
  const message = page.getByTestId(`${field.replace(/-(\d+)$/, "-error-$1")}`);
  await expect(message).toHaveText(text);
  const id = await message.getAttribute("id");
  expect(id).toBeTruthy();
  const input = page.getByTestId(field);
  await expect(input).toHaveAttribute("aria-invalid", "true");
  await expect(input).toHaveAttribute("aria-describedby", id!);
  await expect(input).toHaveAttribute("aria-errormessage", id!);
  await expect(message.locator("xpath=..")).toHaveAttribute("aria-live", "polite");
}

async function expectNoMessage(page: Page, field: string) {
  await expect(page.getByTestId(`${field.replace(/-(\d+)$/, "-error-$1")}`)).toHaveCount(0);
  const input = page.getByTestId(field);
  await expect(input).toHaveAttribute("aria-invalid", "false");
  await expect(input).not.toHaveAttribute("aria-describedby", /.*/);
  await expect(input).not.toHaveAttribute("aria-errormessage", /.*/);
}

for (const lang of ["en", "ja"] as const) {
  const W = SERVED_COPY["workbench"]![lang];

  test(`${lang}: an invalid number field says why under itself, screens nothing, and full-width digits are read`, async ({
    page,
  }, info) => {
    test.skip(info.project.name !== "desktop", "one width for the fields");
    await open(page, `/map?lang=${lang}`);
    await page.getByTestId("screen-button").click();
    // The live region is there before any message, so the message is announced when it appears.
    await expect(page.getByTestId("screen-value-error-0-live")).toHaveAttribute("aria-live", "polite");

    await page.getByTestId("screen-value-0").fill("abc");
    await expectMessage(page, "screen-value-0", W["Screen, value, invalid"]!);
    await expect(page.getByTestId("screen-strip")).toHaveCount(0);
    // No violation at WCAG 2.2 AA in the open panel with a message shown.
    const axe = await new AxeBuilder({ page })
      .include('[data-testid="screen-panel"]')
      .withTags(["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"])
      .analyze();
    expect(axe.violations.map((v) => `${v.id}: ${v.nodes.map((n) => n.target.join(" ")).join(" | ")}`)).toEqual([]);
    await page.getByTestId("screen-panel").screenshot({ path: info.outputPath(`screen-field-message-${lang}.png`) });

    // Full-width digits, as a Japanese IME types them, are a number: the message goes and the screen is set.
    await page.getByTestId("screen-value-0").fill("１２０");
    await expectNoMessage(page, "screen-value-0");
    await expect(page.getByTestId("screen-strip")).toHaveCount(1);

    // The statistic's own number says its own row.
    await page.getByTestId("screen-statistic-0").selectOption("percentile");
    await page.getByTestId("screen-arg-0").fill("100");
    await expectMessage(page, "screen-arg-0", W["Screen, statistic, percentile, invalid"]!);
    await page.getByTestId("screen-arg-0").fill("５０");
    await expectNoMessage(page, "screen-arg-0");
    await page.getByTestId("screen-statistic-0").selectOption("hours above");
    await page.getByTestId("screen-arg-0").fill("1e3");
    await expectMessage(page, "screen-arg-0", W["Screen, statistic, hours above, invalid"]!);

    // The second value of "between" says the value row under itself, not under the first.
    await page.getByTestId("screen-statistic-0").selectOption("hour");
    await page.getByTestId("screen-operator-0").selectOption("between");
    await page.getByTestId("screen-high-0").fill("x");
    await expectMessage(page, "screen-high-0", W["Screen, value, invalid"]!);
    await expectNoMessage(page, "screen-value-0");
  });
}
