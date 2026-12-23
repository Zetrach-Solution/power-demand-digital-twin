import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it } from "vitest";
import { FIXTURE_YEAR } from "@/data/fixture";
import type { ChartSeries } from "@/lib/seriesColours";
import { useGrid } from "@/state/store";
import { HourlyChart } from "./HourlyChart";

beforeEach(() => useGrid.getState().setYear(FIXTURE_YEAR));

// Two days of hours: the chart shows the second (hours 24 to 47); hour 30 has no value and hour 25 is below zero.
const values = new Float32Array(48).map((_, h) => h + 0.25);
values[25] = -1.5;
values[30] = NaN;
const series: ChartSeries[] = [{ id: "net", key: "net", values }];
const LABEL = "Chart, the test day";

const render = (lang: "en" | "ja") =>
  renderToStaticMarkup(
    <HourlyChart
      series={series}
      domain={[24, 47]}
      cursor={30}
      label={LABEL}
      testId="day-chart"
      lang={lang}
      unit="MW"
    />,
  );

const items = (html: string) => {
  const list = /<ul class="sr-only" data-testid="day-chart-values">(.*?)<\/ul>/.exec(html);
  expect(list).not.toBeNull();
  return [...(list?.[1] ?? "").matchAll(/<li>(.*?)<\/li>/g)].map((m) => m[1] ?? "");
};

describe("the hourly chart", () => {
  it.each(["en", "ja"] as const)("writes every hour of its window as text, in %s", (lang) => {
    const li = items(render(lang));
    expect(li).toHaveLength(24);
    li.forEach((text, i) => expect(text.startsWith(`${String(i).padStart(2, "0")}:00: `)).toBe(true));
    li.forEach((text, i) => {
      if (i === 6) expect(text).toBe("06:00: —");
      else expect(text.endsWith(" MW")).toBe(true);
    });
    expect(li[1]).toBe("01:00: −1.5 MW");
    expect(li[2]).toBe("02:00: 26.3 MW");
    expect(li.join("")).not.toContain(": 0 MW");
  });

  it.each(["en", "ja"] as const)("keeps the list outside the named image, in %s", (lang) => {
    const html = render(lang);
    const image = /<div role="img" aria-label="([^"]*)"[^>]*>(.*?)<\/div>/.exec(html);
    expect(image).not.toBeNull();
    expect(image![1]).toBe(LABEL);
    expect(image![2]).not.toContain("<ul");
    expect(html).toContain('<ul class="sr-only"');
  });
});
