import { MapSkeleton } from "@/components/Skeleton";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { gradientOver, readSeqStops } from "@/lib/color";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router-dom";
import { NoValueCount } from "./NoValueCount";
import { useHeadroomCounts } from "./useHeadroomCounts";
import { useSizeMarks } from "./useSizeMarks";
import { combineMarks } from "@/lib/screen";
import { useScreenLegend } from "@/shell/ScreenControl";
import { useSizeMark } from "@/state/sizeMark";
import { useScreenResult } from "../useScreenResult";
import { MapToolbarSlot } from "@/shell/ToolbarSlot";
import { useSlowStartPrompt } from "@/lib/useSlowStart";
import { NoValueDemand } from "./NoValueDemand";
import { MAP_MARKS, type HeadroomMark } from "@/lib/legendMarks";
import { LEGEND_CLEAR, MapLegend, type LegendMark } from "@/components/MapLegend";
import { MapView, type MapHandle } from "@/components/MapView";
import { useBundle, useHeadroomMap, useKeyNumbers, useServiceAreas } from "@/data/hooks";
import { reachedShare } from "@/lib/reachedShare";
import type { Lang } from "@/data/types";
import { areaUnits, centreExtent, centresView, fitPoints, inNationalBox, NATIONAL_EXTENT, placement } from "@/lib/geo";
import { useFitPlan } from "@/lib/useFitPlan";
import { withMW } from "@/lib/units";
import { nf } from "@/lib/time";
import { screeningFill } from "../whatif/whatIf";
import { useMapLayout } from "@/lib/useMapLayout";
import { useStepSentence } from "@/lib/usePlace";
import { useRunMapCommands } from "@/state/mapCommand";
import { useGrid } from "@/state/store";
import { MapNotesHere } from "@/shell/MapNotes";
import { useDirection } from "@/state/useDirection";

/**
 * The headroom map: one direction at a time, coloured by the level reached in at least 90 percent of the year's hours. It is a whole-year value,
 * so it does not follow the cursor. A unit with no value is hatched and explains itself on selection.
 */
export function HeadroomMapRegion() {
  const { t, i18n } = useTranslation("headroom");
  const { t: tg } = useTranslation("grid-web");
  const lang = i18n.language as Lang;
  const bundle = useBundle();
  const geometry = useServiceAreas(bundle.data?.serviceAreasHref);
  const direction = useDirection();
  const kn = useKeyNumbers().data;
  const { areas, stations, shown, screening, screeningLayer, focus, select, showLongFeeder } = useGrid();
  const map = useHeadroomMap(direction);
  // Only the loads that have not arrived are asked again.
  const slowStart = useSlowStartPrompt(!bundle.data || !map.data || !geometry.data, () => {
    if (!bundle.data) void bundle.refetch();
    if (!map.data) void map.refetch();
    if (!geometry.data) void geometry.refetch();
  });
  const layout = useMapLayout();
  const handle = useRef<MapHandle | null>(null);
  // Arriving from the grid's Show on map: the map zooms to the chosen stations once, then leaves the camera to the person.
  const arrival = useLocation();
  const showPending = useRef((arrival.state as { show?: boolean } | null)?.show === true);
  const units = useMemo(() => bundle.data?.units ?? [], [bundle.data]);

  // While the what-if run's "Colour the map by firm size" or "by trading revenue" is pressed (#2034, #2073), its layer is the fill, in place of the
  // headroom; the one fill path. `revenue` picks the layer's rows: its unit, title, no-value row and step.
  const revenue = screeningLayer?.measure === "revenue";
  const layerFill = useMemo(
    () =>
      screeningLayer
        ? screeningFill(
            units,
            Object.entries(screeningLayer.values).map(([station_id, value]) => ({
              station_id,
              counted: screeningLayer.counted[station_id] === true,
              value,
            })),
            screeningLayer.measure,
          )
        : null,
    [screeningLayer, units],
  );
  const layerUnit = (v: number) => `${nf(v, lang, 0)} ${t(revenue ? "What-if, unit, yen" : "What-if, unit, power")}`;
  // The layer's no-value row, short and long, is its own: not counted, or no firm size; or no revenue or one below zero.
  const layerNoValue = t(revenue ? "Legend mark, revenue, no value" : "Legend mark, firm size, no value", {
    ns: "workbench-controls",
  });
  const values = useMemo(() => {
    const v = layerFill ? layerFill.values : map.data?.values;
    if (!v) return undefined;
    if (areas.length === 0) return v;
    // A unit outside the area filter is drawn as an unfiltered neutral, not as a value.
    return Float32Array.from(v, (x, i) => (areas.includes(units[i]?.area ?? "") ? x : Number.NaN));
  }, [map.data, layerFill, areas, units]);
  const noValue = useMemo(() => {
    const inArea = (i: number) => areas.length === 0 || areas.includes(units[i]?.area ?? "");
    if (layerFill) return layerFill.noValue.map((v, i) => v && inArea(i));
    return map.data ? Array.from(map.data.values, (v, i) => Number.isNaN(v) && inArea(i)) : undefined;
  }, [map.data, layerFill, areas, units]);

  const counts = useHeadroomCounts();
  const sizeMarks = useSizeMarks();
  const size = useSizeMark((s) => s.size);
  // A screen marks by the same rule; with the size mark also set, a station is marked when it meets both.
  const screened = useScreenResult();
  const screenLegend = useScreenLegend();

  const notch = useMemo(
    () => (showLongFeeder ? map.data?.longFeederLikely?.map((v) => v === true) : undefined),
    [map.data, showLongFeeder],
  );
  const indexOf = useMemo(() => new Map(units.map((u, i) => [u.key, i])), [units]);
  // The rings: the selection, the stations the grid sent here and those of the what-if run's screening, all alike (no order, number or colour).
  const selected = [...new Set([...stations, ...shown, ...screening])].flatMap((k) => {
    const i = indexOf.get(k);
    return i !== undefined ? [i] : [];
  });
  const focusIndex = focus ? units.findIndex((u) => u.key === focus) : -1;
  const focusValue = focusIndex >= 0 ? map.data?.values[focusIndex] : undefined;

  // The opening fit is the four main islands, in all ten areas alike; Okinawa and the remote islands are one pan away.
  const extent = useMemo(() => (geometry.data ? NATIONAL_EXTENT : undefined), [geometry.data]);
  // The map follows the area: with areas chosen the view is the extent of the main body of their units (an area's outlying islands stay one pan away; an area with only outlying units fits to its largest cluster of them), else the opening extent.
  const areaKey = areas.join("|");
  const target = useMemo(() => {
    if (!geometry.data || areas.length === 0) return extent;
    return centreExtent(units, areaUnits(units, areas), geometry.data) ?? extent;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [units, geometry.data, extent, areaKey]);

  // The fit is planned: the largest zoom at which no unit (its label point or the corners of its own outline) lies under the closed key or the basemap credit, the view sliding
  // inside its slack first. The search box and the edges are margins. Where an extent is not the one the map is following (a municipality), the fit is by padding.
  const fitUnits = useMemo(
    () => (areas.length === 0 ? inNationalBox : areaUnits(units, areas)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [units, areaKey],
  );
  const points = useMemo(
    () => (geometry.data ? fitPoints(units, geometry.data, fitUnits) : []),
    [units, geometry.data, fitUnits],
  );
  // The stations the grid sent here: the one-time fit's extent and points, planned like an area's so the key and the credit stay clear of them.
  const shownFit = useRef<{ box: [number, number, number, number]; points: ReturnType<typeof fitPoints> } | null>(null);
  // The screening's stations: its "Show on map" fits to their box (one rule, `centresView`), planned the same way.
  const screeningKey = screening.join("|");
  const screenFit = useMemo(() => {
    if (!geometry.data || screening.length === 0) return null;
    const keep = new Set(screening);
    const view = centresView(units, (u) => keep.has(u.key));
    return view?.kind === "fit"
      ? { box: view.box, points: fitPoints(units, geometry.data, (u) => keep.has(u.key)) }
      : null;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [units, geometry.data, screeningKey]);
  const same = (a: number[], b: number[]) => a.length === b.length && a.every((v, i) => v === b[i]);
  const { paneRef, reserve, plan, padTop } = useFitPlan(
    layout,
    areas.length > 0,
    (fit) =>
      target && same(fit, target)
        ? points
        : shownFit.current && same(fit, shownFit.current.box)
          ? shownFit.current.points
          : screenFit && same(fit, screenFit.box)
            ? screenFit.points
            : undefined,
    handle,
  );

  useRunMapCommands(handle);
  const ready = !!(bundle.data && map.data && geometry.data);
  useEffect(() => {
    // The map exists once its data has arrived (MapView mounts then, and sets its handle before this effect runs).
    if (!showPending.current || !ready || !handle.current || !geometry.data || shown.length === 0) return;
    const keep = new Set(shown);
    const view = centresView(units, (u) => keep.has(u.key));
    if (!view) return;
    showPending.current = false;
    // One station, or several on one spot, has no extent to fit: look at it. Otherwise the planned fit.
    if (view.kind === "fly") handle.current.flyTo(view.to);
    else {
      shownFit.current = { box: view.box, points: fitPoints(units, geometry.data, (u) => keep.has(u.key)) };
      handle.current.fitBounds(view.box);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready]);

  // Choosing an area moves the map to it and drops a selection that lies outside it; the opening view is not a move.
  const lastArea = useRef(areaKey);
  useEffect(() => {
    if (lastArea.current === areaKey) return;
    lastArea.current = areaKey;
    if (target) handle.current?.fitBounds(target);
    if (areas.length > 0 && focus) {
      const u = units.find((x) => x.key === focus);
      if (u && !areas.includes(u.area)) select(null);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [areaKey]);

  const step = (delta: 1 | -1) => {
    if (units.length === 0) return;
    const next =
      ((((focusIndex < 0 ? (delta === 1 ? -1 : 0) : focusIndex) + delta) % units.length) + units.length) % units.length;
    const u = units[next];
    if (u) select(u.key);
  };
  // The keyboard step says the station, its place and its value in the side in view, or the no-value row.
  const sentence = useStepSentence();
  const describe = (i: number | null) => {
    const u = i === null ? undefined : units[i];
    // The screening's layer says the station and its value, its no-value row where hatched, the station alone outside the run.
    if (layerFill && u && i !== null) {
      const v = layerFill.values[i];
      const said =
        v !== undefined && Number.isFinite(v)
          ? t(revenue ? "Map, step, revenue" : "Map, step, firm size", {
              ns: "workbench-controls",
              value: layerUnit(v),
            })
          : layerFill.noValue[i]
            ? layerNoValue
            : "";
      return [sentence(u), said].filter(Boolean).join(" ");
    }
    const v = i === null ? undefined : map.data?.values[i];
    const value =
      v !== undefined && Number.isFinite(v) ? withMW(v, lang) : t("Legend, no value", { ns: "workbench-controls" });
    return sentence(u, value);
  };

  const place = useMemo(() => (geometry.data ? placement(units, geometry.data) : undefined), [units, geometry.data]);
  const nPoints = place?.points.size ?? 0;
  const wc = (k: string) => i18n.exists(k, { ns: "workbench-controls" });
  // A substation with no estimated service area draws nothing; the count is a note under the map, in the product manager's row (no row, no line).
  const noAreaNote =
    nPoints > 0 && i18n.exists("Map note, no service area", { ns: "grid-web" })
      ? tg("Map note, no service area", { n_points: nPoints, count: nPoints })
      : null;
  const noValueText = layerFill
    ? layerNoValue
    : wc("Legend mark, no value")
      ? t("Legend mark, no value", { ns: "workbench-controls" })
      : t("Legend, no value", { ns: "workbench-controls" });
  const rows: Record<HeadroomMark, Omit<LegendMark, "id">> = {
    "from-list": {
      inView: shown.length > 0,
      short: wc("Legend mark, from the list, short") ? (
        <span data-testid="legend-from-list-short">
          {t("Legend mark, from the list, short", { ns: "workbench-controls" })}
        </span>
      ) : undefined,
      sample: <span className="inline-block h-3 w-5 rounded-xs border-2 border-ink" />,
      text: wc("Legend mark, from the list") ? (
        <span data-testid="legend-from-list">{t("Legend mark, from the list", { ns: "workbench-controls" })}</span>
      ) : null,
    },
    screened: {
      inView: screening.length > 0,
      short: wc("Legend mark, screened, short") ? (
        <span data-testid="legend-screened-short">
          {t("Legend mark, screened, short", { ns: "workbench-controls" })}
        </span>
      ) : undefined,
      sample: <span className="inline-block h-3 w-5 rounded-xs border-2 border-ink" />,
      text: wc("Legend mark, screened") ? (
        <span data-testid="legend-screened">{t("Legend mark, screened", { ns: "workbench-controls" })}</span>
      ) : null,
    },
    "no-value": {
      inView: noValue?.some(Boolean) ?? false,
      // The open key's short row; the count and the sentence are behind "All symbols".
      short: (
        <span data-testid="legend-no-value-short">
          {layerFill ? layerNoValue : t("Legend, no value", { ns: "workbench-controls" })}
        </span>
      ),
      sample: (
        <span
          className="inline-block h-3 w-5 rounded-xs border border-line"
          style={{
            background:
              "repeating-linear-gradient(135deg, hsl(var(--mute)) 0 2px, hsl(var(--no-value, var(--surface-2))) 2px 5px)",
          }}
        />
      ),
      text: (
        <>
          <span data-testid="legend-no-value">{noValueText}</span>
          {!layerFill && direction === "reverse" && <NoValueCount counts={counts} lang={lang} />}
          {!layerFill && direction === "load" && <NoValueDemand counts={counts} lang={lang} />}
        </>
      ),
    },
    "long-feeder": {
      inView: notch?.some(Boolean) ?? false,
      short: <span data-testid="legend-long-feeder-short">{t("Flag, long feeder, chip")}</span>,
      sample: (
        <span
          className="inline-block h-3 w-3 border border-line bg-surface-2"
          style={{ backgroundImage: "linear-gradient(225deg, hsl(var(--ink)) 0 45%, transparent 45%)" }}
        />
      ),
      text: (
        <span data-testid="legend-long-feeder">
          <span className="font-medium">{t("Flag, long feeder, chip")}</span>
          <br />
          {t("Legend, long feeder, note")}
        </span>
      ),
    },
  };
  // The ring of the stations the grid sent is listed only while such a set is on the map; the long-feeder mark only while its layer is on.
  const marks: LegendMark[] = MAP_MARKS.headroom
    // No row, no line: the ring's row is drawn only with both of its labels served.
    .filter(
      (id) =>
        (id !== "from-list" ||
          (shown.length > 0 && wc("Legend mark, from the list, short") && wc("Legend mark, from the list"))) &&
        (id !== "screened" ||
          (screening.length > 0 && wc("Legend mark, screened, short") && wc("Legend mark, screened"))) &&
        (id !== "long-feeder" || showLongFeeder),
    )
    .map((id) => ({ id, ...rows[id] }));

  // The key's title carries the statistic and the year: the page has no sentence bar over the map to say it.
  // With a screening's layer, the part's firm size in kW or the store's trading revenue in yen in this run, its ramp from 0 to the run's largest coloured
  // value (computed, never typed).
  const keyTitle = layerFill
    ? t(revenue ? "Legend, revenue" : `Legend, firm size, ${screeningLayer?.part === "add_pv" ? "pv" : "demand"}`, {
        ns: "workbench-controls",
      })
    : reachedShare(kn) === undefined
      ? ""
      : t("Legend, headroom statistic", { share: reachedShare(kn) });

  if (!bundle.data || !map.data || !geometry.data) return <MapSkeleton slow={slowStart} />;
  const scale = map.data.scale;
  // All zeros give a cap of 0: drawn over a scale of 1, so nothing divides by zero and every value is the ramp's foot.
  const cap = layerFill ? (layerFill.cap > 0 ? layerFill.cap : 1) : scale;
  const top = layerFill ? layerUnit(layerFill.cap) : withMW(scale, lang);
  return (
    <div
      className="flex h-full w-full flex-col"
      data-testid="map-region"
      data-direction={direction}
      data-selected={focus ?? ""}
      data-shown={shown.length}
      data-screened={screening.length}
      // What the fill draws and its ramp's top (#2034): "data-fill", as a member page carries no "data-layer" (headroom.spec.ts, the estimate layer).
      data-fill={layerFill ? (revenue ? "revenue" : "firm-size") : "headroom"}
      data-fill-cap={layerFill ? String(layerFill.cap) : String(scale)}
      data-focus-value={focusValue !== undefined && Number.isFinite(focusValue) ? String(focusValue) : ""}
    >
      <div
        ref={(e) => {
          paneRef.current = e;
          layout.ref(e);
        }}
        className="relative min-h-0 flex-1"
        data-testid="map-canvas-area"
      >
        <MapView
          bundle={bundle.data}
          serviceAreas={geometry.data}
          values={values}
          cap={cap}
          palette="sequential"
          noValue={noValue}
          notch={notch}
          marked={combineMarks(
            size !== null ? sizeMarks?.flags : undefined,
            screened?.noValues ? undefined : screened?.flags,
          )}
          selected={selected}
          focused={focusIndex >= 0 ? focusIndex : null}
          onSelect={(i, additive) => select(i === null ? null : (units[i]?.key ?? null), additive)}
          onStep={step}
          describe={describe}
          label={t("Map, headroom, label", { ns: "workbench-controls" })}
          handleRef={handle}
          fitTo={target}
          padTop={padTop}
          padLeft={areas.length > 0 && !layout.chip && layout.width >= 700 ? LEGEND_CLEAR : undefined}
          tightFit={areas.length === 0}
          reserve={reserve}
          plan={plan}
        />
        <MapToolbarSlot />
        <MapLegend
          marks={screenLegend ? [...marks, screenLegend] : marks}
          chip={layout.chip}
          title={keyTitle}
          layer="headroom"
          swatch={<RampBar className="h-2 w-10 rounded-full border border-line" />}
        >
          <RampBar className="mt-1 h-2 w-40 rounded-full border border-line" />
          <div className="flex w-40 justify-between tabular-nums text-mute" data-testid="legend-ends">
            <span>0</span>
            <span>{top}</span>
          </div>
        </MapLegend>
      </div>
      {noAreaNote && (
        <MapNotesHere>
          <p className="shrink-0 px-2 py-1 text-[11px] leading-snug text-mute" data-testid="map-note-no-area">
            {noAreaNote}
          </p>
        </MapNotesHere>
      )}
    </div>
  );
}

/** The legend's ramp: the colours the map is drawn with. Inside the Control frame that is the look's five stops; elsewhere the older surface-to-accent pair. */
function RampBar({ className }: { className: string }) {
  const ref = useRef<HTMLSpanElement>(null);
  const [background, setBackground] = useState("linear-gradient(to right, hsl(var(--surface-2)), hsl(var(--accent)))");
  useLayoutEffect(() => {
    const stops = readSeqStops(ref.current);
    if (stops) setBackground(gradientOver(stops));
  }, []);
  return <span ref={ref} className={`block ${className}`} style={{ background }} />;
}
