import { useEffect, useRef, useState } from "react";
import { EChartBox } from "@/components/EChartBox";
import { tokenColour } from "@/lib/chartTheme";
import { curveInset, curveOption, type CurveInput, type CurvePoint } from "@/lib/curveOption";

/** A point of the curve (a point of a duration curve), drawn by the chart, with the words and the value a reader of the page is given for it. */
export interface CurveMark extends CurvePoint {
  testId: string;
  /** The value, as a data attribute, so a reader of the page sees the number the mark stands on. */
  dataValue?: string;
  /** What the mark is, a copy row as served (none where the row is not served), and its value as the page writes it. The chart's list of points writes each in its own text, so a
   *  reader of the page, and the page's check that every string is a copy row or a data value, meets the row and the value apart. */
  name?: string;
  figure: string;
}

interface Props extends Omit<CurveInput, "colours" | "resolve" | "marks"> {
  label: string;
  testId: string;
  /** The shape of the plot, width over height: the chart keeps it as the panel is resized. */
  plotAspect?: number;
  /** A fixed height of the box in pixels in place of a shape: the year track's line, as high as the track. */
  height?: number;
  /** A horizontal line over the plot in the unit of the values (a capacity), long-dashed. */
  reference?: number;
  referenceTestId?: string;
  marks?: CurveMark[];
  /** Where a vertical line marks the time cursor along the horizontal axis (0 to 1): the cursor's hour of the day on the daily profile. */
  cursorAt?: number;
  cursorTestId?: string;
  /** What the chart draws, as text beside the named image (WCAG 2.2 SC 1.1.1): one list per station, named by the station, one item per point. */
  values?: ChartValueList;
}

/**
 * A chart of curves drawn by the chart library: the duration curves and, bare, the line of the year track (#321). Lines, gridlines, labels and the marked points belong to the chart; the points are also written out in a
 * list for a reader of the page (each with its test id and value). A reference line and the time cursor are drawn over its plot from the same range and the same inset, as on the hourly
 * chart, so each sits where its value is, and keep a test id of their own.
 */
export function CurveChart({
  label,
  testId,
  plotAspect = 1,
  height: fixed,
  reference,
  referenceTestId,
  marks = [],
  cursorAt,
  cursorTestId,
  values = [],
  ...input
}: Props) {
  const { range, xUnit } = input;
  const inset = curveInset(input);
  const root = useRef<HTMLDivElement>(null);
  const [fitted, setFitted] = useState(120);
  useEffect(() => {
    const el = root.current;
    if (!el || fixed !== undefined) return;
    const fit = () =>
      setFitted(Math.round((el.clientWidth - inset.left - inset.right) / plotAspect) + inset.top + inset.bottom);
    fit();
    const watch = new ResizeObserver(fit);
    watch.observe(el);
    return () => watch.disconnect();
  }, [plotAspect, fixed, inset.left, inset.right, inset.top, inset.bottom]);
  const height = fixed ?? fitted;
  const plotH = height - inset.top - inset.bottom;
  const topOf = (v: number) => `${inset.top + ((range[1] - v) / (range[1] - range[0])) * plotH}px`;
  const leftOf = (at: number) => `calc(${inset.left}px + ${at} * (100% - ${inset.left + inset.right}px))`;
  // A caller builds its marks on every render; the chart is drawn again only when what is drawn of them changes.
  const drawnMarks = marks.map((m) => `${m.at}:${m.value}:${m.filled ? 1 : 0}:${m.size}`).join(";");
  return (
    <div ref={root} className="relative">
      <EChartBox
        build={(colours, host) =>
          curveOption({ ...input, marks, colours, resolve: (token, alpha) => tokenColour(host, token, alpha) })
        }
        deps={[
          input.lines,
          input.range,
          input.yTicks,
          input.gridlines,
          input.band,
          input.unit,
          input.xUnit,
          input.xLabels,
          input.bare,
          drawnMarks,
        ]}
        label={label}
        height={height}
        testId={testId}
      />
      {xUnit && (
        <span className="pointer-events-none absolute bottom-0 right-4 text-[10px] text-mute" data-testid="axis-x-unit">
          {xUnit}
        </span>
      )}
      {reference !== undefined && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute h-[1.2px]"
          style={{
            left: inset.left,
            right: inset.right,
            top: topOf(reference),
            backgroundImage: "repeating-linear-gradient(90deg, hsl(var(--ink)) 0 6px, transparent 6px 10px)",
          }}
          data-testid={referenceTestId}
        />
      )}
      {cursorAt !== undefined && (
        <span
          aria-hidden="true"
          className="pointer-events-none absolute w-[1.5px] bg-ink"
          style={{ left: leftOf(cursorAt), top: inset.top, height: plotH }}
          data-testid={cursorTestId}
        />
      )}
      {marks.length > 0 && (
        <ul className="sr-only">
          {marks.map((m) => (
            <li key={m.testId} data-testid={m.testId} data-value={m.dataValue}>
              {m.name && (
                <>
                  <span>{m.name}</span>:{" "}
                </>
              )}
              <span>{m.figure}</span>
            </li>
          ))}
        </ul>
      )}
      <ChartValues testId={testId} values={values} />
    </div>
  );
}

/** What a chart draws, as text beside the named image (WCAG 2.2 SC 1.1.1): one list per station, named by the station, one item per point or period. */
export type ChartValueList = { key: string; name: string; items: string[] }[];

/** The lists of a chart's values, for a reader of the page: placed beside the chart's `role="img"` box, never inside it. */
export function ChartValues({ testId, values }: { testId: string; values: ChartValueList }) {
  return values.map((v) => (
    <ul key={v.key} className="sr-only" aria-label={v.name} data-testid={`${testId}-values`} data-station={v.key}>
      {v.items.map((s, i) => (
        <li key={i}>{s}</li>
      ))}
    </ul>
  ));
}
