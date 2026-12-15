import type { EChartsCoreOption } from "echarts/core";
import { useEffect, useLayoutEffect, useRef } from "react";
import { chartColours, type ChartColours } from "@/lib/chartTheme";

/**
 * A chart drawn by the chart library inside a box of our own (Apache ECharts 6, modular, behind a thin wrapper, #321). The library is imported when the box first mounts, so a page that
 * shows no chart never loads it. `build` is given the colours of the theme on screen and returns the option; the box draws again when the inputs of the option change and when the page changes
 * theme. `build` is also given the box, to read a token the colours do not carry. The box is a named image for assistive technology (the label), the same as the SVG charts it replaces.
 */
export function EChartBox({
  build,
  deps,
  label,
  height,
  testId,
}: {
  build: (colours: ChartColours, host: Element) => EChartsCoreOption;
  /** What `build` reads: the chart is drawn again when any of these changes. */
  deps: readonly unknown[];
  label: string;
  height: number;
  testId?: string;
}) {
  const host = useRef<HTMLDivElement>(null);
  const buildRef = useRef(build);
  // The latest `build`, stored after render and before any effect below draws with it.
  useLayoutEffect(() => {
    buildRef.current = build;
  });
  const draw = useRef<(() => void) | null>(null);

  useEffect(() => {
    let disposed = false;
    let cleanup: (() => void) | undefined;
    void import("@/lib/echartsCore").then(({ init }) => {
      const el = host.current;
      if (disposed || !el) return;
      const chart = init(el, undefined, { renderer: "svg" });
      const paint = () => chart.setOption(buildRef.current(chartColours(el), el), true);
      draw.current = paint;
      paint();
      const resize = new ResizeObserver(() => chart.resize());
      resize.observe(el);
      // The theme of the page is an attribute on an ancestor; a change of it draws the chart again in the new colours.
      const themed = el.closest("[data-theme]") ?? document.documentElement;
      const watch = new MutationObserver(paint);
      watch.observe(themed, { attributes: true, attributeFilter: ["data-theme"] });
      el.dataset.drawn = "true";
      cleanup = () => {
        resize.disconnect();
        watch.disconnect();
        draw.current = null;
        chart.dispose();
      };
    });
    return () => {
      disposed = true;
      cleanup?.();
    };
  }, []);

  // eslint-disable-next-line react-hooks/exhaustive-deps
  useEffect(() => draw.current?.(), deps);

  return <div ref={host} role="img" aria-label={label} style={{ height }} className="w-full" data-testid={testId} />;
}
