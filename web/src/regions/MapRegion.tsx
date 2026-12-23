import { ChevronRight } from "lucide-react";
import { MapSkeleton } from "@/components/Skeleton";
import { useEffect, useMemo, useRef, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { LEGEND_CLEAR, MapLegend } from "@/components/MapLegend";
import { MapNotesHere } from "@/shell/MapNotes";
import { MapView, type MapHandle } from "@/components/MapView";
import { useBundle, useFrame, useServiceAreas } from "@/data/hooks";
import { areaUnits, centreExtent, fitPoints, inNationalBox, NATIONAL_EXTENT, placement } from "@/lib/geo";
import { useFitPlan } from "@/lib/useFitPlan";
import { nf } from "@/lib/time";
import { useMapLayout } from "@/lib/useMapLayout";
import { useStepSentence } from "@/lib/usePlace";
import { useSlowStartPrompt } from "@/lib/useSlowStart";
import { stationToken } from "@/lib/stationColours";
import type { Lang, ServiceAreas } from "@/data/types";
import { useGrid } from "@/state/store";
import { MapToolbarSlot } from "@/shell/ToolbarSlot";
import { useRunMapCommands } from "@/state/mapCommand";
import { useScreenLegend } from "@/shell/ScreenControl";
import { useScreenResult } from "./useScreenResult";

/** The legend's gradient: the three diverging tokens, blended in OKLab as the dots are in the dark theme. */
const DIVERGING_GRADIENT = "linear-gradient(to right in oklab, hsl(var(--neg)), hsl(var(--dot-mid)), hsl(var(--pos)))";
// The service-area wash colours linearly in the value, through the light zero colour.
const WASH_GRADIENT = "linear-gradient(to right in oklab, hsl(var(--neg)), hsl(var(--mid)), hsl(var(--pos)))";

/** The geometry before it has arrived: no feature, so every unit with a position is a point. */
const NO_AREAS = { type: "FeatureCollection", features: [] } as unknown as ServiceAreas;

/**
 * The net-flow map's colour scale, the value at each end of its legend: the build's fixed value unless the user chose to follow the hour (one colour is one number). The map and every view
 * drawn on the map's scale (the time dock's heat map) read it here, so they share it.
 */
export function useMapScale(): number {
  const cursor = useGrid((s) => s.cursor);
  const followsHour = useGrid((s) => s.layers.legendFollowsHour);
  const bundle = useBundle();
  const frame = useFrame(cursor).data;
  return followsHour ? (frame?.cap ?? 1) : (bundle.data?.legendScale ?? 1);
}

/** The map: reads the cursor, the area filter and the selection from the store, and writes the selection back. It never reads the time window. */
export function MapRegion() {
  const { t, i18n } = useTranslation("shell");
  const lang = i18n.language as Lang;
  const { t: tw } = useTranslation("workbench-controls");
  const { t: tg } = useTranslation("grid-web");
  const bundle = useBundle();
  // A first load past its budget offers one line and a Retry of the bundle, as the headroom map does (spec-shell-control section 11.4).
  const slowStart = useSlowStartPrompt(!bundle.data, () => void bundle.refetch());
  const geometry = useServiceAreas(bundle.data?.serviceAreasHref);
  const { cursor, areas, stations, focus, layers, select } = useGrid();
  const handle = useRef<MapHandle | null>(null);
  useRunMapCommands(handle);
  const layout = useMapLayout();
  // The screen marks the stations within it.
  const screened = useScreenResult();
  const screenLegend = useScreenLegend();
  const frame = useFrame(cursor).data;
  const units = useMemo(() => bundle.data?.units ?? [], [bundle.data]);
  // Each selected station's ring takes its colour in the time dock and the inspector: the colour of its place in the selection.
  const picked = stations.flatMap((k, place) => {
    const i = units.findIndex((u) => u.key === k);
    return i >= 0 ? [{ i, token: stationToken(place) }] : [];
  });
  const selected = picked.map((p) => p.i);
  const ringColours = picked.map((p) => p.token);
  const focused = focus ? units.findIndex((u) => u.key === focus) : -1;

  const scale = useMapScale();

  // A unit outside the area filter is drawn blank, which is not zero.
  const values = useMemo(() => {
    if (!frame) return undefined;
    if (areas.length === 0) return frame.values;
    return Float32Array.from(frame.values, (v, i) => (areas.includes(units[i]?.area ?? "") ? v : NaN));
  }, [frame, areas, units]);

  // Until the geometry arrives the map is drawn from the stations' register positions (an empty geometry puts every unit at its point), and the polygons replace the dots when they come.
  const areas0 = geometry.data ?? NO_AREAS;
  // Open on the four main islands, in all ten areas alike; Okinawa and the remote islands are one pan away.
  const extent = useMemo(() => (units.length > 0 ? NATIONAL_EXTENT : undefined), [units.length]);

  // The map follows the area as the headroom map does: the main body of the chosen areas' units (an outlying island group stays one pan away), else the opening extent.
  const areaKey = areas.join("|");
  const target = useMemo(() => {
    if (areas.length === 0) return extent;
    return centreExtent(units, areaUnits(units, areas), areas0) ?? extent;
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [units, areas0, extent, areaKey]);
  // The fit is planned as the headroom map plans it: the points of the area's units (or of the opening set), clear of the key, the credit and the search box.
  const fitUnits = useMemo(
    () => (areas.length === 0 ? inNationalBox : areaUnits(units, areas)),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [units, areaKey],
  );
  const points = useMemo(() => fitPoints(units, areas0, fitUnits), [units, areas0, fitUnits]);
  const { paneRef, reserve, plan, padTop } = useFitPlan(
    layout,
    areas.length > 0,
    (fit) => (target && fit.every((v, i) => v === target[i]) ? points : undefined),
    handle,
  );
  const lastArea = useRef(areaKey);
  useEffect(() => {
    if (lastArea.current === areaKey) return;
    lastArea.current = areaKey;
    if (target) handle.current?.fitBounds(target);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [areaKey]);

  // Two map notes, each shown only when its count is above zero. The counts are read from the geometry the build served, never typed.
  const place = useMemo(() => (geometry.data ? placement(units, geometry.data) : undefined), [units, geometry.data]);
  const nPoints = place?.points.size ?? 0;
  const nUnplaced = place?.undrawn.size ?? 0;
  // A substation with no estimated service area draws nothing; the count is a note under the map, in the product manager's row (no row, no line).
  const noAreaNote =
    nPoints > 0 && i18n.exists("Map note, no service area", { ns: "grid-web" })
      ? tg("Map note, no service area", { n_points: nPoints, count: nPoints })
      : null;
  const step = (delta: 1 | -1) => {
    if (units.length === 0) return;
    const next =
      ((((focused < 0 ? (delta === 1 ? -1 : 0) : focused) + delta) % units.length) + units.length) % units.length;
    const u = units[next];
    if (u) select(u.key);
  };
  // The keyboard step says the station and its place; the hour's value is the inspector's.
  const sentence = useStepSentence();

  const foldNotes = layout.chip;

  if (!bundle.data) return <MapSkeleton slow={slowStart} />;
  return (
    <div
      className="flex h-full w-full flex-col"
      data-testid="map-region"
      data-selected={focus ?? ""}
      data-stations={stations.join(",")}
      data-ring-colours={ringColours.join(",")}
      data-hour={String(cursor)}
      data-frame-mean={values ? String(meanOf(values)) : ""}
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
          serviceAreas={areas0}
          provisional={!geometry.data}
          values={values}
          cap={scale}
          selected={selected}
          focused={focused >= 0 ? focused : null}
          ringColours={ringColours}
          onSelect={(i, additive) => select(i === null ? null : (units[i]?.key ?? null), additive)}
          onStep={step}
          describe={(i) => sentence(i === null ? undefined : units[i])}
          showAreas={layers.serviceAreas}
          dots={!layers.serviceAreas}
          marked={screened?.noValues ? undefined : screened?.flags}
          label={t("Map, net flow, label", { ns: "workbench-controls" })}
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
          title={tw("Quantity label")}
          layer="net"
          marks={screenLegend ? [screenLegend] : undefined}
          chip={foldNotes}
          swatch={
            <span
              className="h-2 w-10 rounded-full border border-line"
              style={{ background: layers.serviceAreas ? WASH_GRADIENT : DIVERGING_GRADIENT }}
            />
          }
        >
          <div
            className="h-2 w-48 rounded-full border border-line"
            style={{ background: layers.serviceAreas ? WASH_GRADIENT : DIVERGING_GRADIENT }}
          />
          {/* The station dots' bar is laid out in the square root of |value| / cap, so 25% of the cap is halfway to an end: the ticks sit at true values. The wash is linear and has only its ends. */}
          <div className="relative w-48 tabular-nums text-mute">
            <div className="flex justify-between" data-testid="legend-ends">
              <span>{nf(-scale, lang, 1, false, true)}</span>
              <span>0</span>
              <span>{nf(scale, lang, 1, false, true)}</span>
            </div>
            {!layers.serviceAreas && (
              <>
                <span className="absolute left-1/4 top-0 -translate-x-1/2" data-testid="legend-quarter-neg">
                  {nf(-scale / 4, lang, 1, false, true)}
                </span>
                <span className="absolute left-3/4 top-0 -translate-x-1/2" data-testid="legend-quarter-pos">
                  {nf(scale / 4, lang, 1, false, true)}
                </span>
              </>
            )}
          </div>
        </MapLegend>
      </div>
      {/* The notes about stations the map does not draw (no service area, no recorded location) are rows in the legend's body on every width, so the canvas keeps its height; they close with the legend.
          They are one collapsed row, "N substations not drawn", that opens to the two sentences; a build whose copy lacks that row shows the two sentences instead. */}
      {(noAreaNote || nUnplaced > 0) && (
        <MapNotesHere>
          <NotDrawnNotes
            summary={
              i18n.exists("Map note, not drawn, all", { ns: "grid-web" })
                ? tg("Map note, not drawn, all", { n: nPoints + nUnplaced, count: nPoints + nUnplaced })
                : null
            }
          >
            {noAreaNote && <span data-testid="map-note-no-area">{noAreaNote}</span>}
            {nUnplaced > 0 && (
              <span data-testid="map-note-unplaced">
                {tg("Map note, not drawn", { n_unplaced: nUnplaced, count: nUnplaced })}
              </span>
            )}
          </NotDrawnNotes>
        </MapNotesHere>
      )}
    </div>
  );
}

function meanOf(a: Float32Array): number {
  let s = 0;
  let n = 0;
  for (const v of a) {
    if (!Number.isFinite(v)) continue;
    s += v;
    n++;
  }
  return n ? Math.round((s / n) * 1000) / 1000 : 0;
}

/** The not-drawn notes: one collapsed row with the count when its row is served, else the sentences themselves. */
function NotDrawnNotes({ summary, children }: { summary: string | null; children: ReactNode }) {
  const body = "flex shrink-0 flex-wrap items-start gap-x-4 gap-y-1 px-2 py-1 text-[11px] leading-snug text-mute";
  if (!summary)
    return (
      <div className={body} data-testid="map-notes">
        {children}
      </div>
    );
  return (
    <details className="group px-2 py-1 text-[11px] leading-snug text-mute" data-testid="map-notes">
      <summary className="pointer-events-auto flex min-h-6 cursor-pointer items-center" data-testid="map-notes-summary">
        <ChevronRight className="mr-1 h-3 w-3 shrink-0 transition-transform group-open:rotate-90" aria-hidden="true" />
        {summary}
      </summary>
      <div className="mt-1 flex flex-col gap-1">{children}</div>
    </details>
  );
}
