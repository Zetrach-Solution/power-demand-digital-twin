import { GeoJsonLayer, PathLayer, PolygonLayer, ScatterplotLayer } from "@deck.gl/layers";
import { MapboxOverlay } from "@deck.gl/mapbox";
import * as maplibregl from "maplibre-gl";
import workerUrl from "maplibre-gl/dist/maplibre-gl-worker.mjs?url";
import { northAnchor } from "@/lib/northAnchor";
import { basemapStyle, MAP_TOKENS, type BasemapTheme, type MapColours } from "@/lib/basemapStyle";
import { ensurePmtilesProtocol } from "@/lib/pmtilesProtocol";
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Link, useLocation } from "react-router-dom";
import { langFromSearch } from "@/i18n";
import { InfoPopover } from "@/shell/InfoPopover";
import { useTranslation } from "react-i18next";
import type { Bundle, ServiceAreas } from "@/data/types";
import { dotOf, placement, unitOfPick } from "@/lib/geo";
import { outlineAt } from "@/lib/outline";
import { hasRoomForPointRing, markedFill, markRings, nearestApart, POINT_RING_RADIUS, ringsAt } from "@/lib/markDraw";
import { hatchShare, noValueColours } from "@/lib/noValueTile";
import {
  hslTripletToRgb,
  mapRamp,
  readDivergingStops,
  readSeqStops,
  sequential,
  sequentialOver,
  type Rgba,
} from "@/lib/color";
import { Credit } from "@/components/Credit";

/** The short credit where its row is not served: the licence asks for the OpenStreetMap credit whatever the copy carries. */
const CREDIT_FALLBACK = "© OpenStreetMap · GSI";
import { AREA_LABELS, attachNationalLabels, type Box, type NationalLabels } from "@/lib/nationalLabels";
import { attachPlaceNames, fontStack, PLACE_NAMES_URL, tokenColour, useNamesDrawn } from "@/lib/placeNames";
import { hatchSegments } from "@/lib/hatch";
import { resolved } from "@/lib/origin";

// MapLibre 6 starts its worker from a file beside the module; a bundler moves the module, so the worker file is named here and the bundler serves it.
maplibregl.setWorkerUrl(workerUrl);

// The basemap is a background colour only. The scaffold loads nothing from a third-party host; the chosen tile source, with its terms, arrives with the design.
// The raster fallback is GSI's blank map (boundaries and coastlines, no names, zoom 5 to 14), so the only names on any build are our own symbol layers with token halos.
// VITE_BASEMAP_URL overrides it; an empty value draws the background only (the end-to-end tests use that, so they need no network). The vector basemap replaces it where named.
const BASEMAP = import.meta.env.VITE_BASEMAP_URL ?? "https://cyberjapandata.gsi.go.jp/xyz/blank/{z}/{x}/{y}.png";
/** The deepest zoom GSI serves the blank map at; MapLibre overzooms beyond it. */
const BASEMAP_MAXZOOM = 14;
/**
 * The self-hosted vector basemap (a PMTiles file on our own host or the loopback), where the build names it: VITE_BASEMAP_PMTILES_URL, or `?basemap=<url>` in a development
 * build. With it the vector style is the basemap, in the theme on screen (`data-theme="dark"` on the page, else light); without it the raster above is.
 */
const VECTOR_BASEMAP = resolved(
  (import.meta.env.DEV && typeof window !== "undefined"
    ? new URLSearchParams(window.location.search).get("basemap")
    : null) ||
    (import.meta.env.VITE_BASEMAP_PMTILES_URL as string | undefined) ||
    undefined,
);
/** How the raster fallback is drawn: opaque, so the tile is not blended with the background colour. It carries no names, so nothing in it needs its contrast raised (#304). */
export const BASEMAP_PAINT = { "raster-opacity": 1 } as const;
/** The basemap style. The credit is not in it: it is an attribution control, replaced when the page's language changes. */
// The theme and the map colours are read where the map is: inside the Control frame the tokens are scoped to the frame, not to the page root.
const themeAt = (from: Element): BasemapTheme =>
  (from.closest<HTMLElement>("[data-theme]") ?? document.documentElement).dataset.theme === "dark" ? "dark" : "light";
const mapColours = (from: Element): MapColours =>
  Object.fromEntries(
    (Object.entries(MAP_TOKENS) as [keyof MapColours, string][]).map(([k, name]) => [
      k,
      tokenColour(name, "#808080", from),
    ]),
  ) as unknown as MapColours;
const styleFor = (from: Element): maplibregl.StyleSpecification => {
  // In the dark theme the pale raster is not drawn (a light sheet on the dark ground): the stations sit on the black-cool ground, with the national names over them.
  if (!VECTOR_BASEMAP)
    return themeAt(from) === "dark"
      ? rasterStyle(tokenColour("--map-water", "#030406", from), false)
      : rasterStyle(tokenColour("--map-land", "#e4e9f0", from));
  ensurePmtilesProtocol();
  return basemapStyle({
    pmtilesUrl: VECTOR_BASEMAP,
    glyphs: `${import.meta.env.BASE_URL}glyphs/{fontstack}/{range}.pbf`,
    theme: themeAt(from),
    colours: mapColours(from),
    font: "NotoSansJP-Regular",
  });
};
const rasterStyle = (ground: string, tiles = true): maplibregl.StyleSpecification => ({
  version: 8,
  sources:
    BASEMAP && tiles
      ? {
          basemap: {
            type: "raster",
            tiles: [BASEMAP],
            tileSize: 256,
            maxzoom: BASEMAP_MAXZOOM,
          },
        }
      : {},
  layers: [
    { id: "bg", type: "background", paint: { "background-color": ground } },
    ...(BASEMAP && tiles
      ? [{ id: "basemap", type: "raster" as const, source: "basemap", paint: { ...BASEMAP_PAINT } }]
      : []),
  ],
});

declare global {
  interface Window {
    /** Present in development builds only: lets the end-to-end tests click a station by its position. */
    __pgdtMap?: MapHandle;
  }
}

/** Room left clear around the stations; the top is the caller's (`padTop`): what lies over the map there depends on the map's own width. */
const FIT_PADDING = { right: 40, bottom: 40, left: 40 };
/** The zoom a picked station is shown at, unless the map is already closer. */
const PICK_ZOOM = 11;
export const PAD_TOP = { beside: 64, stacked: 112 } as const;

export interface MapHandle {
  fitBounds: (bounds: [number, number, number, number]) => void;
  /** Fits again to the current extent with what now lies over the map, unless the member has moved the map. */
  refit: () => void;
  /** Moves the map to a longitude and latitude only when it is outside the current view, so a chosen station is never off the screen. */
  reveal: (lngLat: [number, number]) => void;
  /** Centres the map on a longitude and latitude, zooming in to street-group level when it is further out than that: a chosen station is where the map is looking. */
  flyTo: (lngLat: [number, number]) => void;
  /** The view now, [west, south, east, north]: lets a test say where the map is looking. */
  bounds: () => [number, number, number, number];
  /** Screen position of a longitude and latitude, in CSS pixels within the page viewport. */
  project: (lngLat: [number, number]) => [number, number];
  /** The colour the map fills a unit with now, as drawn: lets a test compare two hours without reading pixels. */
  fillOf: (unit: number) => number[];
  /** The place names placed on the screen now, by the basemap's `places_*` layers or by the name layer: lets a test count each name across both maps. Empty outside development builds. */
  placedNames: () => { source: "basemap" | "names"; text: string }[];
}

interface Props {
  bundle: Bundle;
  /** The geometry the bundle points at. */
  serviceAreas: ServiceAreas;
  /** True while the geometry has not arrived and `serviceAreas` is empty: every unit is drawn as a dot at its register position, in the colour its area will have, so the first view does not wait for the polygons. */
  provisional?: boolean;
  values: Float32Array | undefined;
  cap: number;
  /** Every selected unit, by index. */
  selected: number[];
  /** The focused unit among them, or null. */
  focused: number | null;
  /**
   * The colour token of each selected unit's ring, in the order of `selected` (such as `--series-5`): the station's colour in the time dock and the inspector (#349). Each ring is drawn in its
   * colour with a casing in the ground colour, and the focused one in its colour inside a casing in the ink. Without it every selected unit has the one dark ring and the focused one the ink ring.
   */
  ringColours?: string[];
  /** `additive` is true for a shift-, ctrl- or cmd-click: the station joins the compared set instead of replacing it. */
  onSelect: (index: number | null, additive?: boolean) => void;
  /** Arrow keys on the focused map step the selection through the units. */
  onStep: (delta: 1 | -1) => void;
  /** The sentence a screen reader hears after an arrow key or Escape on the map: the focused unit, or null once the selection is cleared (WCAG 2.2 SC 4.1.3). */
  describe?: (focused: number | null) => string;
  /** "diverging" (net flow: blue below zero, red above) or "sequential" (headroom: pale to accent). */
  palette?: "diverging" | "sequential";
  /** Units with no value are drawn hatched, never blank and never zero: a flag per unit, in unit order. */
  noValue?: boolean[];
  /** Units carrying a size mark: a ring in the ink colour on their symbol, never a pass or fail colour. A flag per unit in unit order. */
  marked?: boolean[];
  /** Units flagged with a corner notch (a small triangle at the upper right of the service area), a flag per unit in unit order. */
  notch?: boolean[];
  /** The extent to show on opening and whenever the map is re-measured before the user has moved it: [west, south, east, north]. */
  fitTo?: [number, number, number, number];
  /** Room to leave clear above the stations: the search box's row, or its row and the legend chip's when it is stacked under the legend. */
  padTop?: number;
  /** Room to leave clear on the left: the legend's width on a wide map where an area is framed (the key's box lies over the map's lower left, open or closed). */
  padLeft?: number;
  /** The national opening: the extent of every station is fitted by a small fixed margin, whatever lies over the map, so the view is the same on every load. */
  tightFit?: boolean;
  /** What lies over the map at fit time, measured by the caller from the screen: the pixels to leave clear at the top and at the bottom (the search box, the key, the attribution). */
  reserve?: () => { top: number; bottom: number };
  /** The camera for a fit to `fit`, planned by the caller from what lies over the map (zoom, centre, and the zoom the margins alone allow), or undefined to fit by padding. */
  plan?: (
    fit: [number, number, number, number],
  ) => { zoom: number; base: number; center: [number, number] } | undefined;
  /** False hides the service-area layer. */
  showAreas?: boolean;
  /**
   * One dot per station with an estimated service area (rule 11 of the shell spec; a station without one draws nothing, #305): drawn instead of the service-area wash. Size and
   * opacity follow the zoom (rule 10); a station with no value is hollow, drawn first.
   */
  dots?: boolean;
  label: string;
  handleRef?: { current: MapHandle | null };
}

/** The boxes of the page's own furniture over the map, in the map container's pixels: the search field, the legend (its chip or its card) and the credit. The national names keep clear of them. */
function clearBoxes(container: HTMLElement): Box[] {
  const base = container.getBoundingClientRect();
  const scope = container.parentElement ?? container;
  const found = [
    ...scope.querySelectorAll('[data-testid="map-search"], [data-testid="legend-toggle"], [data-testid="legend-body"]'),
    ...container.querySelectorAll(".maplibregl-ctrl-attrib"),
  ];
  return found.map((e) => {
    const r = e.getBoundingClientRect();
    return { left: r.left - base.left, top: r.top - base.top, right: r.right - base.left, bottom: r.bottom - base.top };
  });
}

export function MapView({
  bundle,
  serviceAreas,
  provisional = false,
  values,
  cap,
  selected,
  focused,
  ringColours,
  onSelect,
  onStep,
  describe,
  label,
  showAreas = true,
  dots = false,
  palette = "diverging",
  fitTo,
  padTop = PAD_TOP.beside,
  padLeft = FIT_PADDING.left,
  tightFit = false,
  reserve,
  plan,
  noValue,
  notch,
  marked,
  handleRef,
}: Props) {
  const { t, i18n } = useTranslation("shell");
  // The ten area labels' words are served copy rows, "Map, area label, <area code>", in the page language; a code with no row is left out.
  const areaNamesRef = useRef<Record<string, string>>({});
  const nationalRef = useRef<NationalLabels | null>(null);
  /** Where the selection marks are, as longitude and latitude: the national names keep clear of them. */
  const selectedAtRef = useRef<[number, number][]>([]);
  useEffect(() => nationalRef.current?.refresh(), [i18n.language]);
  // The credit is one short mark at the map's bottom right with an info button (docs/design/spec-one-fact-one-place.md, section 1); the other credits and the terms are the button's popover.
  // The names' credit and note stand there only while the names are drawn; a row of the page's own language only (the note has no Japanese row, and the English one must not stand in for it).
  const namesDrawn = useNamesDrawn((s) => s.drawn);
  const [creditHost, setCreditHost] = useState<HTMLElement | null>(null);
  const location = useLocation();
  const creditRows = [
    ...(VECTOR_BASEMAP
      ? [t("Status bar, basemap credit", { ns: "workbench" }), t("Map, attribution, borders")]
      : [t("Map, attribution")]),
    ...(namesDrawn ? [t("Map, attribution, place names")] : []),
    ...(namesDrawn && i18n.getResource(i18n.resolvedLanguage ?? i18n.language, "shell", "Map, place names note")
      ? [t("Map, place names note")]
      : []),
  ];
  const el = useRef<HTMLDivElement>(null);
  const overlay = useRef<MapboxOverlay | null>(null);
  const mapRef = useRef<maplibregl.Map | null>(null);
  const fitRef = useRef(fitTo);
  const fillRef = useRef<((i: number) => number[]) | null>(null);
  const padTopRef = useRef(padTop);
  const padLeftRef = useRef(padLeft);
  const tightRef = useRef(tightFit);
  // The padding can change after the map has first been fitted (the map's width is not known until it is measured): fit again, unless the person has moved the map.
  useEffect(() => {
    handleRef?.current?.refit();
  }, [padLeft, handleRef]);
  const planRef = useRef(plan);
  const reserveRef = useRef(reserve);
  const padding = () => {
    // The national opening is fitted to the stations' bounding box with a small margin that does not depend on what was measured over the map: the same view on every load.
    if (tightRef.current) return { top: padTopRef.current, right: 16, bottom: 16, left: 16 };
    const r = reserveRef.current?.();
    const pad = {
      ...FIT_PADDING,
      left: Math.max(FIT_PADDING.left, padLeftRef.current),
      top: Math.max(padTopRef.current, r?.top ?? 0),
      bottom: Math.max(FIT_PADDING.bottom, r?.bottom ?? 0),
    };
    // In a short or narrow canvas the margins for what lies over the map can exceed the canvas itself, and a fit that cannot be made leaves the map where it was (seen at 150% zoom on a small laptop,
    // 156 px tall, framing North America): the margins give way so that the extent keeps 120 px of each side (or half of it, where the side is shorter than 240 px).
    const box = el.current;
    if (box && box.clientHeight > 0) {
      const keep = Math.min(120, box.clientHeight * 0.5);
      const room = box.clientHeight - keep;
      if (pad.top + pad.bottom > room) {
        const k = room / (pad.top + pad.bottom);
        pad.top = Math.floor(pad.top * k);
        pad.bottom = Math.floor(pad.bottom * k);
      }
    }
    if (box && box.clientWidth > 0) {
      const room = box.clientWidth - Math.min(120, box.clientWidth * 0.5);
      if (pad.left + pad.right > room) {
        const k = room / (pad.left + pad.right);
        pad.left = Math.floor(pad.left * k);
        pad.right = Math.floor(pad.right * k);
      }
    }
    return pad;
  };
  const moved = useRef(false);
  // The extent the map was last sent to by the caller (an area, a municipality): what a refit returns to, instead of the opening extent.
  const sent = useRef<[number, number, number, number] | null>(null);
  // Where the last look-at-this-station request put the camera: a map made again (the development build mounts every effect twice) opens there, not on the default view.
  const looked = useRef<{ center: [number, number]; zoom: number } | null>(null);
  // The point a pick has centred on, until the person moves the map: a re-measure (the phone's sheet grows when a station is selected) puts it back in the middle of the new size.
  const pinned = useRef<[number, number] | null>(null);
  const onSelectRef = useRef(onSelect);
  const describeRef = useRef(describe);
  // The latest props and copy rows, stored after every render and before any effect below reads them.
  useLayoutEffect(() => {
    areaNamesRef.current = Object.fromEntries(
      AREA_LABELS.flatMap((a) =>
        i18n.exists(`Map, area label, ${a.id}`, { ns: "workbench-controls" })
          ? [[a.id, i18n.t(`Map, area label, ${a.id}`, { ns: "workbench-controls" })]]
          : [],
      ),
    );
    fitRef.current = fitTo;
    padTopRef.current = padTop;
    padLeftRef.current = padLeft;
    tightRef.current = tightFit;
    planRef.current = plan;
    reserveRef.current = reserve;
    onSelectRef.current = onSelect;
    describeRef.current = describe;
  });

  // A keyboard step is announced by the polite status beside the map, once the new selection has arrived (the store's update renders with the key's); a pointer click writes nothing to it.
  const [keyed, setKeyed] = useState(0);
  const announce = useRef(false);
  const [stepStatus, setStepStatus] = useState("");
  useEffect(() => {
    if (!announce.current) return;
    announce.current = false;
    setStepStatus(describeRef.current?.(focused) ?? "");
  }, [keyed, focused]);
  const fromKey = (step: () => void) => {
    announce.current = true;
    step();
    setKeyed((n) => n + 1);
  };

  // The outline of the service areas fades in with the zoom (outlineAt): at national zoom about 6,000 areas a pixel or two wide would draw only the line and hide the fill.
  const [outlineShare, setOutlineShare] = useState(0);
  // The zoom a mark's rings are sized at, in half steps, so the rings redraw a few times over a zoom and not on every frame.
  const [markZoom, setMarkZoom] = useState(5);
  // The dots' nearest-neighbour distances a mark's dot rings are judged by, with the units, service areas and dot mode they were measured on.
  const apartRef = useRef<{ units: unknown; areas: unknown; dots: boolean; apart: Float64Array } | null>(null);
  // The dots' size and opacity follow the zoom in quarter steps, so they change smoothly without redrawing on every frame.
  const [dotZoom, setDotZoom] = useState(5);

  useEffect(() => {
    if (!el.current) return;
    const map = new maplibregl.Map({
      container: el.current,
      style: styleFor(el.current),
      // Japanese text of the vector basemap is drawn with the page's own font, as the place names are, not from glyph files.
      localIdeographFontFamily: fontStack(),
      center: looked.current?.center ?? [136, 34.4],
      zoom: looked.current?.zoom ?? 7.2,
      minZoom: 3, // the basemap file carries land and water from zoom 3: below it the source draws nothing
      maxZoom: 13,
      dragRotate: false,
      boxZoom: false, // shift is the compare modifier, not a zoom box
      keyboard: false,
      attributionControl: false,
    });
    mapRef.current = map;
    // A fit goes to the planned camera when the caller has one for this extent, else to the extent with padding. The zoom the map ends on is written on its container, with the
    // zoom the margins alone would give, so that what the boxes over the map cost can be read from the page.
    const go = (b: [number, number, number, number], duration: number) => {
      const c = tightRef.current ? undefined : planRef.current?.(b);
      if (c) {
        map.easeTo({ center: c.center, zoom: c.zoom, duration });
        if (el.current) el.current.dataset.zoomBase = c.base.toFixed(3);
      } else {
        // The national opening on a canvas too short for the whole country at the lowest zoom the basemap draws: anchored north (Hokkaido whole, the crop on the south end) past a fifth of overflow.
        const pad = padding();
        const anchor = tightRef.current ? northAnchor(b, map.getContainer().clientHeight, pad, map.getMinZoom()) : null;
        if (anchor) {
          map.easeTo({
            center: [(b[0] + b[2]) / 2, anchor.lat],
            zoom: map.getMinZoom(),
            padding: { top: 0, right: 0, bottom: 0, left: 0 },
            duration,
          });
        } else {
          const bounds: [[number, number], [number, number]] = [
            [b[0], b[1]],
            [b[2], b[3]],
          ];
          // The national opening keeps the same margin on every load, except that where the canvas has room to spare (the extent is limited by the width) the stations are lifted clear of what lies at the map's foot
          // (the legend pill): it is taken only when it costs no scale.
          let fit = pad;
          const foot = tightRef.current ? (reserveRef.current?.()?.bottom ?? 0) : 0;
          if (foot > pad.bottom) {
            const lifted = { ...pad, bottom: foot };
            const base = map.cameraForBounds(bounds, { padding: pad });
            const clear = map.cameraForBounds(bounds, { padding: lifted });
            if (base?.zoom !== undefined && clear?.zoom !== undefined && clear.zoom >= base.zoom - 0.005) fit = lifted;
          }
          map.fitBounds(bounds, { padding: fit, duration });
        }
        if (el.current) delete el.current.dataset.zoomBase;
      }
    };
    map.on("moveend", () => {
      if (el.current) el.current.dataset.zoom = map.getZoom().toFixed(3);
    });
    const o = new MapboxOverlay({ interleaved: false, layers: [] });
    map.addControl(o as unknown as maplibregl.IControl);
    overlay.current = o;
    // The place names are a second map above the overlay's canvas, only where the build names the tile file; the first map's drawing is untouched.
    const names = PLACE_NAMES_URL ? attachPlaceNames(map, PLACE_NAMES_URL, !VECTOR_BASEMAP) : undefined;
    // Where the names map is on the screen it names the prefectures, so the basemap's own prefecture labels are not drawn: both sources named the same places, one beside the other. They come
    // back the moment the names are not drawn. (Municipalities are the basemap's, except in the Northern Territories: placeNames.ts.)
    const oneName = (drawn: boolean) => {
      if (map.getLayer("places_region"))
        map.setLayoutProperty("places_region", "visibility", drawn ? "none" : "visible");
    };
    const unsubNames = useNamesDrawn.subscribe((st) => oneName(st.drawn));
    map.once("load", () => oneName(useNamesDrawn.getState().drawn));
    // Below zoom 6 the ten utility areas are named, whether or not the place-name file is; the page's own boxes over the map are kept clear.
    const national = attachNationalLabels(map, {
      names: () => areaNamesRef.current,
      keepClear: () => clearBoxes(map.getContainer()),
      marks: () => selectedAtRef.current,
    });
    nationalRef.current = national;
    const handle: MapHandle = {
      fitBounds: (b) => {
        sent.current = b;
        // A fit sends the camera away from a picked station: a later re-measure must not pull it back there.
        pinned.current = null;
        go(b, 600);
      },
      refit: () => {
        const f = sent.current ?? fitRef.current;
        if (f && !moved.current && map.getContainer().clientWidth > 0) go(f, 0);
      },
      reveal: (c) => {
        if (!map.getBounds().contains(c)) map.easeTo({ center: c, duration: 400 });
      },
      flyTo: (c) => {
        moved.current = true;
        pinned.current = c;
        looked.current = { center: c, zoom: Math.max(map.getZoom(), PICK_ZOOM) };
        map.easeTo({ ...looked.current, duration: 600 });
      },
      bounds: () => map.getBounds().toArray().flat() as [number, number, number, number],
      fillOf: (i) => fillRef.current?.(i) ?? [],
      placedNames: () => {
        if (!import.meta.env.DEV) return [];
        const layers = (map.getStyle()?.layers ?? []).filter((l) => /^places_/.test(l.id)).map((l) => l.id);
        return [
          ...(layers.length ? map.queryRenderedFeatures({ layers }) : []).map((f) => ({
            source: "basemap" as const,
            text: String(f.properties?.name ?? ""),
          })),
          ...(names?.placed() ?? []).map((text) => ({ source: "names" as const, text })),
        ];
      },
      project: (c) => {
        const p = map.project(c);
        const r = map.getContainer().getBoundingClientRect();
        return [r.left + p.x, r.top + p.y];
      },
    };
    if (handleRef) handleRef.current = handle;
    // Published by the map itself in development builds, so the handle always belongs to the map on the screen (a parent publishing it can keep a removed map's).
    if (import.meta.env.DEV) window.__pgdtMap = handle;
    // The container changes size when a region is shown again or resized; the map must re-measure itself then.
    // The canvases are not tab stops: the map's own container is the one stop, and it carries the keyboard stepping between stations.
    const noTab = () =>
      el.current?.querySelectorAll("canvas").forEach((c) => {
        if (c.getAttribute("tabindex") !== "-1") c.setAttribute("tabindex", "-1");
      });
    noTab();
    // The map and the overlay add and re-tabindex their canvases as they start; keep them out of the tab order whenever they do.
    const keep = new MutationObserver(noTab);
    if (el.current)
      keep.observe(el.current, { subtree: true, childList: true, attributes: true, attributeFilter: ["tabindex"] });
    const sync = () => {
      setOutlineShare(outlineAt(map.getZoom()));
      setMarkZoom(Math.round(map.getZoom() * 2) / 2);
      setDotZoom(Math.round(map.getZoom() * 4) / 4);
    };
    map.on("zoom", sync);
    map.on("load", sync);
    map.on("dragstart", () => {
      moved.current = true;
      pinned.current = null;
    });
    map.on("zoomstart", (e) => {
      if (e.originalEvent) {
        moved.current = true;
        pinned.current = null;
      }
    });
    const watch = new ResizeObserver(() => {
      map.resize();
      // Until the user moves the map, a re-measure re-fits it, so the whole extent is in view whatever size the region ends up.
      const f = sent.current ?? fitRef.current;
      if (f && !moved.current && map.getContainer().clientWidth > 0) go(f, 0);
      else if (pinned.current && looked.current)
        map.easeTo({ center: pinned.current, zoom: looked.current.zoom, duration: 0 });
      // The overlay takes its view from the map's render events; a fit that no render follows would leave the polygons drawn from the previous view.
      map.triggerRepaint();
    });
    watch.observe(el.current);
    return () => {
      watch.disconnect();
      keep.disconnect();
      names?.remove();
      unsubNames();
      national.remove();
      nationalRef.current = null;
      map.remove();
      mapRef.current = null;
      if (import.meta.env.DEV) window.__pgdtMap = undefined;
    };
  }, [handleRef]);

  // The credit's place: a control of the map's own bottom right, so the fit plan and the legend keep clear of it as before. Its contents are drawn by React through `creditHost`.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || !(BASEMAP || VECTOR_BASEMAP)) return;
    const host = document.createElement("div");
    host.className = "maplibregl-ctrl maplibregl-ctrl-attrib";
    const control = { onAdd: () => host, onRemove: () => host.remove() };
    map.addControl(control, "bottom-right");
    setCreditHost(host);
    return () => {
      if (mapRef.current) map.removeControl(control);
      setCreditHost(null);
    };
  }, []);

  // MapLibre names its canvas with its own English default ("Map"); the canvas is the map region's surface, so it carries that region's row in the page language.
  // It follows the map (rebuilt with `handleRef`) and the language.
  useEffect(() => {
    mapRef.current?.getCanvas().setAttribute("aria-label", i18n.t("Region, map", { ns: "workbench-controls" }));
  }, [handleRef, i18n, i18n.language]);

  useEffect(() => {
    const place = placement(bundle.units, serviceAreas);
    const polygonData: GeoJSON.FeatureCollection = {
      type: "FeatureCollection",
      features: [...place.polygons.values()],
    };
    // Inside the Control frame the headroom ramp is the look's five stops (--seq-0 to --seq-4), the same colours the legend draws; elsewhere it is the older two-colour ramp.
    const stops = palette === "sequential" ? readSeqStops(el.current) : null;
    const { fill: noValueFill, themed } = noValueColours(el.current);
    // The dark theme draws net flow over the theme's own three tokens, blended in OKLab; the light theme keeps its ramp.
    const dark = el.current ? themeAt(el.current) === "dark" : false;
    const colour = palette === "sequential" ? (stops ? sequentialOver(stops) : sequential) : mapRamp(el.current, false);
    // While a mark is set and marks something, the units that have a value and are not marked fade to 35% on the ground; a marked unit's fill is exactly what it is with no mark, and a unit with no value keeps its hatch.
    const anyMarked = marked?.some(Boolean) ?? false;
    const fill = (i: number): [number, number, number, number] => {
      const unit = bundle.units[i];
      const v = values?.[i];
      if (noValue?.[i]) return noValueFill;
      // No value is drawn blank, never as zero.
      if (!(unit?.hasSeries && v !== undefined && Number.isFinite(v))) return [200, 205, 215, 60];
      const c = colour(v, cap) as Rgba;
      return anyMarked
        ? markedFill(c as [number, number, number, number], { hasValue: true, marked: marked?.[i] === true })
        : (c as [number, number, number, number]);
    };
    fillRef.current = fill;
    // A unit with no polygon draws nothing; only while it is selected does a ring mark its place (the outline helper below), and search finds it.
    const layers = [
      new GeoJsonLayer({
        id: "service-areas",
        data: polygonData,
        visible: showAreas && !dots,
        pickable: true,
        autoHighlight: true, // a hovered area lightens, so it reads as clickable
        highlightColor: [255, 255, 255, 90],
        stroked: outlineShare > 0,
        lineWidthMinPixels: 0.5 * outlineShare,
        getLineColor: [60, 70, 90, Math.round(170 * outlineShare)],
        getFillColor: ((f: GeoJSON.Feature) => fill((f.properties as { i: number }).i)) as never,
        updateTriggers: {
          getFillColor: [values, cap, palette, noValue, marked],
          getLineColor: [outlineShare],
        },
        onClick: (info: { index: number; object?: GeoJSON.Feature }) => {
          // The unit is the one the feature names; its position in the collection is not the unit index when some units have no polygon.
          const i = unitOfPick(info.object);
          onSelectRef.current(info.index >= 0 && i !== undefined ? i : null);
        },
      }),
    ];
    // One dot per station (the net-flow map's default): each station with a value is a dot on the diverging scale, a station with none is hollow at 70% and drawn first; the order is the register's,
    // never by value, and nothing is grouped. A station with no estimated service area draws no dot, as it draws no area (#305): a ring marks it only while it is selected. The size and the opacity follow the zoom (rule 10): 1.5 px at zoom 4, 3 at 6, 5 at 8, 6.5 from 10; opacity 0.7 at 4 rising to 0.95 by 8.
    if (dots) {
      const lerp = (z: number, stops: [number, number][]) => {
        if (z <= stops[0]![0]) return stops[0]![1];
        for (let k = 1; k < stops.length; k++) {
          const [z1, v1] = stops[k]!;
          const [z0, v0] = stops[k - 1]!;
          if (z <= z1) return v0 + ((v1 - v0) * (z - z0)) / (z1 - z0);
        }
        return stops[stops.length - 1]![1];
      };
      // The fill is 4 px across at zoom 5 and below: a radius of 2.5 px less the half of the 1 px outline that falls inside it; it grows with the zoom from there.
      const radius = lerp(dotZoom, [
        [4, 2.5],
        [5, 2.5],
        [6, 3],
        [8, 5],
        [10, 6.5],
      ]);
      // The dots are drawn at full opacity in the dark theme and at 0.95 in the light one, at every zoom.
      const alpha = dark ? 1 : 0.95;
      // A dot's colour is the dots' own ramp (the square root of |value| / cap, through the visible zero colour --dot-mid); a mark set on the net-flow map fades the unmarked ones as it does the tiles.
      const dotColour = palette === "diverging" && readDivergingStops(el.current) ? mapRamp(el.current, true) : null;
      const dotFill = (i: number): Rgba => {
        const v = values?.[i];
        if (!dotColour || v === undefined || !Number.isFinite(v)) return fill(i);
        const c = dotColour(v, cap);
        return anyMarked ? markedFill(c, { hasValue: true, marked: marked?.[i] === true }) : c;
      };
      const ground = hslTripletToRgb(
        el.current ? getComputedStyle(el.current).getPropertyValue("--map-water") : "",
      ) ?? [3, 4, 6];
      const mute = hslTripletToRgb(el.current ? getComputedStyle(el.current).getPropertyValue("--mute") : "") ?? [
        128, 136, 148,
      ];
      const has = (i: number) => {
        const v = values?.[i];
        return !noValue?.[i] && !!bundle.units[i]?.hasSeries && v !== undefined && Number.isFinite(v);
      };
      const stations = bundle.units.flatMap((_, i) => {
        const position = dotOf(i, bundle.units, place, { dots, provisional });
        return position ? [{ i, position }] : [];
      });
      const hollow = stations.filter((d) => !has(d.i));
      const solid = stations.filter((d) => has(d.i));
      const pick = (info: { index: number; object?: { i: number } }) =>
        onSelectRef.current(info.index >= 0 && info.object ? info.object.i : null);
      layers.push(
        new ScatterplotLayer({
          id: "station-dots-hollow",
          data: hollow,
          getPosition: (d: { position: [number, number] }) => d.position,
          // Transparent fill, not none: the whole disc answers a click, not only its ring.
          filled: true,
          getFillColor: [0, 0, 0, 0],
          stroked: true,
          radiusUnits: "pixels",
          getRadius: radius,
          lineWidthUnits: "pixels",
          getLineWidth: 1,
          getLineColor: [...mute, Math.round(255 * 0.7)],
          pickable: true,
          updateTriggers: { getRadius: [radius] },
          onClick: pick,
        }) as never,
        new ScatterplotLayer({
          id: "station-dots",
          data: solid,
          getPosition: (d: { position: [number, number] }) => d.position,
          getFillColor: ((d: { i: number }) => {
            const c = dotFill(d.i);
            return [c[0], c[1], c[2], Math.round(255 * alpha * (c[3] / 255))];
          }) as never,
          stroked: true,
          radiusUnits: "pixels",
          getRadius: radius,
          lineWidthUnits: "pixels",
          getLineWidth: 1,
          getLineColor: [...ground, Math.round(255 * 0.6)],
          pickable: true,
          autoHighlight: true,
          highlightColor: [255, 255, 255, 90],
          updateTriggers: { getFillColor: [values, cap, palette, noValue, marked, alpha], getRadius: [radius] },
          onClick: pick,
        }) as never,
      );
    }
    // Until the geometry arrives each unit with a position is a dot in its colour: the map shows the opening hour at once and the polygons replace the dots when they come.
    if (provisional && !dots) {
      const dots = [...place.points].map(([i, position]) => ({ i, position }));
      layers.push(
        new ScatterplotLayer({
          id: "provisional-dots",
          data: dots,
          getPosition: (d: { position: [number, number] }) => d.position,
          getFillColor: ((d: { i: number }) => fill(d.i)) as never,
          radiusUnits: "pixels",
          getRadius: 4,
          pickable: true,
          updateTriggers: { getFillColor: [values, cap, palette, noValue, marked] },
          onClick: (info: { index: number; object?: { i: number } }) =>
            onSelectRef.current(info.index >= 0 && info.object ? info.object.i : null),
        }) as never,
      );
    }
    // No value: diagonal hatch lines over the unit, so it is neither blank nor zero.
    if (noValue?.some(Boolean) && showAreas && !dots) {
      const segments = polygonData.features.flatMap((f) => {
        // A feature is found by the unit it belongs to; units with no polygon have none.
        if (!noValue[(f.properties as { i: number }).i]) return [];
        const g = f.geometry as GeoJSON.Polygon | GeoJSON.MultiPolygon;
        const ring =
          g.type === "Polygon" ? g.coordinates[0] : g.type === "MultiPolygon" ? g.coordinates[0]?.[0] : undefined;
        return ring ? hatchSegments(ring).map((path) => ({ path })) : [];
      });
      layers.push(
        new PathLayer({
          id: "no-value",
          data: segments,
          getPath: (d: { path: [number, number][] }) => d.path,
          // The hatching is drawn at 40% at national zoom in the older look, and not at all in the Control look, where a cell too small to carry it is its fill alone; full once the outline is.
          getColor: [...noValueColours(el.current).hatch, Math.round(230 * hatchShare(themed, outlineShare))],
          widthMinPixels: 1.5 * hatchShare(themed, outlineShare),
          updateTriggers: { getColor: [outlineShare] },
          pickable: false,
        }) as never,
      );
    }
    // Every compared station is outlined; the focused one is outlined heavier.
    // The focused station's ring is drawn in the theme's ink with a casing in the ground colour, so it reads on a bright road and on dark ground alike (a dark ring on the dark theme vanished).
    const cssRgb = (name: string, fallback: [number, number, number]) =>
      hslTripletToRgb(el.current ? getComputedStyle(el.current).getPropertyValue(name) : "") ?? fallback;
    const outline = (
      id: string,
      indices: number[],
      width: number,
      colour: Rgba = [20, 28, 39, 255],
      casing?: Rgba,
      polygonCasing = false,
    ) => {
      // On the station dots the ring alone marks a selection; the service area's outline is drawn only where the area wash is (the tile layers), where it is the mark.
      const features = dots ? [] : indices.flatMap((i) => place.polygons.get(i) ?? []);
      const points = indices.flatMap((i) => {
        const position = place.points.get(i) ?? (dots ? bundle.units[i]?.centre : undefined);
        return position ? [{ position }] : [];
      });
      if (points.length > 0 && casing)
        layers.push(
          new ScatterplotLayer({
            id: `${id}-points-casing`,
            data: points,
            filled: false,
            stroked: true,
            radiusUnits: "pixels",
            getPosition: (d: { position: [number, number] }) => d.position,
            getRadius: 7 + width,
            lineWidthMinPixels: width + 2,
            getLineColor: casing,
            pickable: false,
          }) as never,
        );
      if (points.length > 0)
        layers.push(
          new ScatterplotLayer({
            id: `${id}-points`,
            data: points,
            filled: false,
            stroked: true,
            radiusUnits: "pixels",
            getPosition: (d: { position: [number, number] }) => d.position,
            getRadius: 7 + width,
            lineWidthMinPixels: width,
            getLineColor: colour,
            pickable: false,
          }) as never,
        );
      if (features.length === 0) return;
      // A coloured ring on a service area is cased too, so its colour reads on any fill.
      if (casing && polygonCasing)
        layers.push(
          new GeoJsonLayer({
            id: `${id}-casing`,
            data: { type: "FeatureCollection", features } as GeoJSON.FeatureCollection,
            filled: false,
            stroked: true,
            getLineColor: casing,
            lineWidthMinPixels: width + 2,
            pickable: false,
          }) as never,
        );
      layers.push(
        new GeoJsonLayer({
          id,
          data: { type: "FeatureCollection", features } as GeoJSON.FeatureCollection,
          filled: false,
          stroked: true,
          getLineColor: colour,
          lineWidthMinPixels: width,
          pickable: false,
        }) as never,
      );
    };
    // A mark is a thin ring in the theme's ink (white in dark), and none at national zoom, where the fade alone carries it: drawn inside a unit's outline only where its shorter on-screen side
    // is at least 8 px, and around a station's dot only where the ring clears the nearest other dot. It sits under the selection's own ring.
    if (anyMarked && ringsAt(markZoom)) {
      const ink = hslTripletToRgb(el.current ? getComputedStyle(el.current).getPropertyValue("--ink") : "") ?? [
        20, 28, 39,
      ];
      const indices = marked!.flatMap((m, i) => (m ? [i] : []));
      const rings = markRings(
        indices,
        (i) => {
          const g = place.polygons.get(i)?.geometry as GeoJSON.Polygon | GeoJSON.MultiPolygon | undefined;
          if (!g) return undefined;
          return (g.type === "Polygon" ? [g.coordinates] : g.coordinates).map((q) => q[0]!);
        },
        (i) => bundle.units[i]!.key,
        markZoom,
      );
      if (rings.length > 0)
        layers.push(
          new PathLayer({
            id: "marked",
            data: rings,
            getPath: (d: { path: number[][] }) => d.path as [number, number][],
            getWidth: (d: { width: number }) => d.width,
            widthUnits: "pixels",
            getColor: [...ink, 255],
            pickable: false,
            updateTriggers: { getPath: [markZoom, marked] },
          }) as never,
        );
      // A mark rings a unit's dot only where the unit is drawn as one: a station with no estimated service area carries no standing mark (#305).
      const dotAt = (i: number) => dotOf(i, bundle.units, place, { dots, provisional });
      // Each dot's distance to its nearest neighbour, measured once per set of dots and kept while only the hour, the mark or the zoom changes.
      const cache = apartRef.current;
      const apart =
        cache && cache.units === bundle.units && cache.areas === serviceAreas && cache.dots === dots
          ? cache.apart
          : nearestApart(bundle.units.map((_, i) => dotAt(i)));
      apartRef.current = { units: bundle.units, areas: serviceAreas, dots, apart };
      const points = indices.flatMap((i) => {
        const position = dotAt(i);
        return position && hasRoomForPointRing(apart[i]!, markZoom) ? [{ position }] : [];
      });
      if (points.length > 0)
        layers.push(
          new ScatterplotLayer({
            id: "marked-points",
            data: points,
            filled: false,
            stroked: true,
            radiusUnits: "pixels",
            getPosition: (d: { position: [number, number] }) => d.position,
            getRadius: POINT_RING_RADIUS,
            lineWidthMinPixels: 1,
            getLineColor: [...ink, 255],
            pickable: false,
          }) as never,
        );
    }
    const ground: Rgba = [...cssRgb("--surface", [255, 255, 255]), 255];
    const ink: Rgba = [...cssRgb("--ink", [20, 28, 39]), 255];
    const ringOf = (i: number): Rgba | undefined => {
      const token = ringColours?.[selected.indexOf(i)];
      return token ? [...cssRgb(token, [20, 28, 39]), 255] : undefined;
    };
    if (ringColours)
      selected.forEach((i) => {
        if (i !== focused) outline(`selected-${i}`, [i], 2, ringOf(i), ground, true);
      });
    else outline("selected", selected, 2);
    selectedAtRef.current = selected.flatMap((i): [number, number][] => {
      const at = place.points.get(i) ?? (dots ? bundle.units[i]?.centre : undefined);
      if (at) return [at as [number, number]];
      const f = place.polygons.get(i)?.geometry as GeoJSON.Polygon | GeoJSON.MultiPolygon | undefined;
      const ring = f && (f.type === "Polygon" ? f.coordinates[0] : f.coordinates[0]?.[0]);
      if (!ring?.length) return [];
      const xs = ring.map((p) => p[0]!);
      const ys = ring.map((p) => p[1]!);
      return [[(Math.min(...xs) + Math.max(...xs)) / 2, (Math.min(...ys) + Math.max(...ys)) / 2]];
    });
    nationalRef.current?.refresh();
    const focusRing = focused === null ? undefined : ringOf(focused);
    if (focusRing) outline("focused", [focused!], 3, focusRing, ink, true);
    else outline("focused", focused === null ? [] : [focused], 3, ink, ground);
    // A corner notch: a small triangle at the upper-right vertex of the unit's area, in neutral ink with a pale edge, above the fill, the hatch and the
    // selection ring (drawn last), so a selected or hatched cell still shows it.
    if (notch?.some(Boolean) && showAreas && !dots) {
      const triangles = polygonData.features.flatMap((f) => {
        if (!notch[(f.properties as { i: number }).i]) return [];
        const g = f.geometry as GeoJSON.Polygon | GeoJSON.MultiPolygon;
        const ring =
          g.type === "Polygon" ? g.coordinates[0] : g.type === "MultiPolygon" ? g.coordinates[0]?.[0] : undefined;
        if (!ring || ring.length < 3) return [];
        const xs = ring.map((p) => p[0]!);
        const ys = ring.map((p) => p[1]!);
        const size = 0.36 * Math.min(Math.max(...xs) - Math.min(...xs), Math.max(...ys) - Math.min(...ys));
        const [x, y] = ring.reduce((a, p) => (p[0]! + p[1]! > a[0]! + a[1]! ? p : a));
        return [
          {
            polygon: [
              [x! - size, y!],
              [x!, y!],
              [x!, y! - size],
            ],
          },
        ];
      });
      layers.push(
        new PolygonLayer({
          id: "notch",
          data: triangles,
          getPolygon: (d: { polygon: number[][] }) => d.polygon,
          getFillColor: [30, 38, 52, 235],
          stroked: true,
          getLineColor: [255, 255, 255, 235],
          lineWidthMinPixels: 1,
          pickable: false,
        }) as never,
      );
    }
    overlay.current?.setProps({
      layers,
    });
  }, [
    bundle,
    serviceAreas,
    provisional,
    values,
    cap,
    selected,
    focused,
    ringColours,
    showAreas,
    dots,
    palette,
    noValue,
    notch,
    marked,
    outlineShare,
    markZoom,
    dotZoom,
  ]);

  return (
    <>
      <div
        ref={el}
        onClickCapture={(e) => {
          // deck.gl's own click does not fire with a modifier held, so a modified click is picked here and added to the compared set.
          if (!(e.shiftKey || e.ctrlKey || e.metaKey)) return;
          const r = e.currentTarget.getBoundingClientRect();
          const hit = overlay.current?.pickObject({
            x: e.clientX - r.left,
            y: e.clientY - r.top,
            layerIds: ["service-areas", "station-dots"],
          });
          const unit =
            hit?.object && "position" in (hit.object as object)
              ? (hit.object as { i: number }).i
              : unitOfPick(hit?.object);
          if (hit && hit.index >= 0 && unit !== undefined) {
            e.stopPropagation();
            onSelectRef.current(unit, true);
          }
        }}
        className="absolute inset-0"
        data-testid="map"
        role="application"
        aria-label={label}
        tabIndex={0}
        onKeyDown={(e) => {
          if (e.key === "ArrowRight" || e.key === "ArrowDown") {
            e.preventDefault();
            fromKey(() => onStep(1));
          } else if (e.key === "ArrowLeft" || e.key === "ArrowUp") {
            e.preventDefault();
            fromKey(() => onStep(-1));
          } else if (e.key === "Escape") {
            fromKey(() => onSelect(null));
          }
        }}
      />
      <p role="status" aria-live="polite" className="sr-only" data-testid="map-step-status">
        {stepStatus}
      </p>
      {creditHost &&
        createPortal(
          <span className="inline-flex items-center gap-0.5 text-[11px]" data-testid="map-credit">
            <span data-testid="map-credit-short">
              <Credit
                row={
                  i18n.exists("Map credit, short", { ns: "workbench" })
                    ? t("Map credit, short", { ns: "workbench" })
                    : CREDIT_FALLBACK
                }
              />
            </span>
            {i18n.exists("Map credit, about", { ns: "workbench" }) && (
              <InfoPopover
                name={t("Map credit, about", { ns: "workbench" })}
                side="top"
                align="end"
                testId="map-credit-info"
              >
                {creditRows.map((row) => (
                  <p key={row}>
                    <Credit row={row} />
                  </p>
                ))}
                <p>
                  <Link
                    className="font-medium underline underline-offset-2"
                    to={{
                      pathname: "/docs/sources",
                      search: new URLSearchParams({ lang: langFromSearch(location.search) }).toString(),
                    }}
                  >
                    {t("Map credit, terms link", { ns: "workbench" })}
                  </Link>
                </p>
              </InfoPopover>
            )}
          </span>,
          creditHost,
        )}
    </>
  );
}
