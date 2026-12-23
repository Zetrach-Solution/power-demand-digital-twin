// The one place the chart library is loaded from, and only what the product's charts use (a modular import, never the whole package): line, scatter and bar series (the
// What-if tornado's), a grid with its axes, a title for the unit, and the SVG renderer, so the text on a chart is text. It is imported dynamically by `EChartBox`, so it is a
// chunk of its own that loads when a chart first appears.
import { BarChart, LineChart, ScatterChart } from "echarts/charts";
import { GridComponent, TitleComponent } from "echarts/components";
import { init, use as register } from "echarts/core";
import { SVGRenderer } from "echarts/renderers";

register([BarChart, LineChart, ScatterChart, GridComponent, TitleComponent, SVGRenderer]);

export { init };
