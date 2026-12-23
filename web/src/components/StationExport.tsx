import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { PlaceName } from "@/components/PlaceName";
import { gridData } from "@/data";
import { ApiError } from "@/data/api";
import { useBundle, useServesDefaultYear } from "@/data/hooks";
import type { Bundle, Lang, StationExportFormat, StationExportScope } from "@/data/types";
import { downloadFile } from "@/lib/export";
import {
  buildOf,
  encodeUnits,
  exportSwitchedOff,
  stationExportFailure,
  type StationExportFailure,
} from "@/lib/stationExport";
import { ghostButton } from "@/lib/controlStyles";
import { cn } from "@/lib/utils";

const NS = "workbench-controls";
type Kind = "list" | "area" | "station";
type Content = "list" | "series";
type State =
  | { phase: "idle" }
  | { phase: "preparing" }
  | { phase: "ready"; file: string }
  | { phase: "failed"; failure: StationExportFailure };

/** What the grid hands the panel for its default scope: the keys of the rows after the filters, the search and the map-view toggle, and the filters in force in words (printed in the file's header only). */
export interface ExportList {
  keys: string[];
  filters: string;
}

/**
 * The substation export (docs/design/spec-station-grid.md, Export): one button, one panel with three scopes (this list, one area, one substation) and two contents (the list as
 * shown, in CSV or GeoJSON; the hourly series of the API's default fiscal year, the only one it is drawn on), the count before the click, the terms and the caveat above the one action, and a line under the button for what is happening
 * or why there is no file. The file is the data side's and is saved as it is. Every word is a PM row and a row that is not served is not drawn: with no button row the component
 * draws nothing. A failure keeps no partial file and offers one retry; "not available" is a state with no retry. The panel names no station and no rule that refused a request.
 */
export function StationExport({
  list,
  station,
  label = "Export, button",
  testid = "station-export",
}: {
  list?: ExportList;
  /** A substation chosen already (the card's action): the panel opens on it, and its scope is fixed. */
  station?: string;
  label?: "Export, button" | "Export, button, substation";
  testid?: string;
}) {
  const { t, i18n } = useTranslation(NS);
  const { t: th } = useTranslation("headroom");
  const { t: tw, i18n: iw } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  const bundle = useBundle().data;
  const servesDefault = useServesDefaultYear();
  const queryClient = useQueryClient();
  const heading = useId();
  const [open, setOpen] = useState(false);
  const [kind, setKind] = useState<Kind>(station ? "station" : list ? "list" : "area");
  const [area, setArea] = useState<string>("");
  const [found, setFound] = useState<string>(station ?? "");
  const [content, setContent] = useState<Content>("list");
  const [format, setFormat] = useState<StationExportFormat>("csv");
  const [state, setState] = useState<State>({ phase: "idle" });
  const root = useRef<HTMLDivElement>(null);
  const has = (k: string): boolean => i18n.exists(k, { ns: NS });

  // State that follows an input is adjusted while rendering, when that input changes (react.dev, "You Might Not Need an Effect").
  const [lastStation, setLastStation] = useState(station);
  if (station !== lastStation) {
    setLastStation(station);
    if (station) setFound(station);
  }
  const firstArea = bundle?.areas[0];
  if (!area && firstArea) setArea(firstArea);
  // What happened to the last file is the answer to that Download press only: opening the panel, or any change of scope, area, substation, contents or format, clears it
  // (a file being prepared is left alone). Nothing about a failure is drawn at rest.
  const inputs = JSON.stringify([open, kind, area, found, content, format]);
  const [lastInputs, setLastInputs] = useState(inputs);
  if (inputs !== lastInputs) {
    setLastInputs(inputs);
    if (open) setState((s) => (s.phase === "preparing" ? s : { phase: "idle" }));
  }
  // Escape closes the panel and returns focus to its button. Closing does not cancel a file being prepared.
  useEffect(() => {
    if (!open) return;
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // The panel takes this Escape: a filter popover or a drawer behind it stays as it is.
      e.stopPropagation();
      setOpen(false);
      root.current?.querySelector<HTMLElement>("[data-export-trigger]")?.focus();
    };
    document.addEventListener("keydown", key, true);
    return () => document.removeEventListener("keydown", key, true);
  }, [open]);

  const scopeOf = (b: Bundle): StationExportScope | null => {
    if (kind === "list") {
      if (!list) return null;
      const at = new Map(b.units.map((u, i) => [u.key, i]));
      const idx = list.keys.flatMap((k) => (at.has(k) ? [at.get(k)!] : []));
      return {
        scope: "list",
        units: encodeUnits(idx, b.units.length),
        build: buildOf(b.serviceAreasHref),
        filters: list.filters || undefined,
      };
    }
    if (kind === "area") return area ? { scope: "area", area } : null;
    // A station scope is a substation of the register: text still being typed is not one, so it makes no request and shows no answer.
    return found && b.units.some((u) => u.key === found) ? { scope: "station", key: found } : null;
  };
  const scope = bundle ? scopeOf(bundle) : null;
  // The stations of the scope that have an hourly series: the series content holds those only.
  const inScope = useMemo(() => {
    if (!bundle) return [];
    if (kind === "list") {
      const keep = new Set(list?.keys);
      return bundle.units.filter((u) => keep.has(u.key));
    }
    if (kind === "area") return bundle.units.filter((u) => u.area === area);
    return bundle.units.filter((u) => u.key === found);
  }, [bundle, kind, list, area, found]);
  // The route holds the hourly series of an area or of one substation; a list's series is not offered.
  const seriesOk = kind !== "list";
  const series = content === "series" && seriesOk;
  // The limits are served with the bundle. A limit the build does not define (null) means that export is not switched on: not available, and no request is made for it.
  const limits = bundle?.exportLimits;
  // How many stations of the scope the series route puts in its file: the route's own per-area count, served with the bundle (the page never counts it from the stations, because the
  // route leaves out the stations that have no series). For one substation it is not known before the click; the route's answer for a station with no file is "series none".
  const seriesCount = kind === "area" ? bundle?.seriesExportableByArea?.[area] : undefined;
  // A build that serves no limits (the key absent), a null limit, or no per-area series count for the area chosen gives the panel nothing to go on: not available, and no request is made (the panel does not guess).
  const switchedOff = exportSwitchedOff(
    limits,
    series ? "series" : "list",
    kind === "area" && bundle?.seriesExportableByArea === undefined ? "area-without-count" : "other",
  );

  const count = useQuery({
    queryKey: ["station-export-count", scope],
    queryFn: () => gridData.getStationExportCount(scope!),
    // The hourly series is counted from the bundle (above); only the list export asks the route.
    enabled: open && scope !== null && !series && !switchedOff,
    staleTime: 60_000,
    retry: false,
  });
  const countFailure = count.error ? stationExportFailure(count.error) : null;
  // A count made against an earlier build (409): the bundle is loaded again once, and the count with the list rebuilt against it.
  const staleCount = countFailure?.kind === "stale";
  const countFailed = countFailure !== null && countFailure.kind !== "not-available" && countFailure.kind !== "stale";
  const reloaded = useRef(false);
  useEffect(() => {
    if (!staleCount || reloaded.current) return;
    reloaded.current = true;
    void queryClient.invalidateQueries({ queryKey: ["bundle"] });
  }, [staleCount, queryClient]);
  const total = series ? inScope.length : count.data?.stations;
  const tooLarge = !series && count.data !== undefined && !count.data.fits;
  const noSeries = series && seriesCount === 0;
  // The hourly series has its own limit; a scope over it is known to be refused before the click, and no request is made for it.
  const seriesLimit = limits?.series ?? undefined;
  const seriesOver = series && seriesLimit !== undefined && seriesCount !== undefined && seriesCount > seriesLimit;
  const busy = state.phase === "preparing";
  const canGo =
    !!scope &&
    !switchedOff &&
    total !== undefined &&
    !tooLarge &&
    !noSeries &&
    !seriesOver &&
    !busy &&
    countFailure === null;

  const run = async (again = false): Promise<void> => {
    if (!bundle) return;
    setState({ phase: "preparing" });
    try {
      let s = scopeOf(bundle);
      if (!s) throw new Error("no scope");
      if (series) {
        if (s.scope === "list") throw new Error("no series for a list");
        const text = await gridData.getSeriesExport(
          s.scope === "area" ? { scope: "area", area: s.area } : { scope: "station", key: s.key },
          lang,
        );
        const name = `pgdt_series_${s.scope === "area" ? s.area : s.key.replace(/[^A-Za-z0-9_-]+/g, "_")}_${count.data?.builtOn ?? bundle.opening.asOf}.csv`;
        downloadFile(name, text, "text/csv");
        setState({ phase: "ready", file: name });
        return;
      }
      const file = await gridData.getStationExport(s, format, lang).catch(async (e) => {
        // A stale build: the page reloads the bundle and asks once more.
        if (!again && stationExportFailure(e).kind === "stale") {
          await queryClient.invalidateQueries({ queryKey: ["bundle"] });
          const fresh = await gridData.getBundle();
          s = scopeOf(fresh) ?? s;
          return gridData.getStationExport(s!, format, lang);
        }
        throw e;
      });
      downloadFile(file.filename, file.text, format === "csv" ? "text/csv" : "application/geo+json");
      setState({ phase: "ready", file: file.filename });
    } catch (e) {
      // For one substation the series route answers 404 (no series) or 403 (the gate refused it): the panel says "series none" for both and does not say which.
      const none = series && kind === "station" && e instanceof ApiError && (e.status === 404 || e.status === 403);
      setState({ phase: "failed", failure: none ? { kind: "none" } : stationExportFailure(e) });
    }
  };

  // The export's routes take no `fy` and answer the default year only: on another year the export is not drawn, so no file of one year goes out under another's name.
  if (!bundle || !has(label) || !servesDefault) return null;

  const word = (key: string, vars: Record<string, unknown> = {}) => (has(key) ? t(key, vars) : null);
  const notAvailable =
    switchedOff ||
    countFailure?.kind === "not-available" ||
    (state.phase === "failed" && state.failure.kind === "not-available");
  const line = (() => {
    if (state.phase === "preparing") return word("Series download, preparing");
    if (state.phase === "ready") return word("Export, ready", { file: state.file });
    if (state.phase === "failed") {
      const f = state.failure;
      // The series route has no file for this substation: the panel's own "none" sentence, not a failure.
      if (f.kind === "none" && series) return word("Export, count, series none");
      if (f.kind === "not-available") return word("Export, not available");
      // The hourly series has its own limit and its own words: "narrow the list" would be false advice to a member who chose one area.
      if (f.kind === "too-large" && f.limit !== undefined)
        return series
          ? (word("Export, series too large", { limit: f.limit }) ?? word("Export, not created"))
          : word("Export, too large", { limit: f.limit });
      return word("Export, not created");
    }
    return null;
  })();
  const retry =
    state.phase === "failed" &&
    (state.failure.kind === "failed" ||
      state.failure.kind === "stale" ||
      (state.failure.kind === "too-large" && state.failure.limit === undefined)) &&
    has("Series download, retry");

  // The count line: the route's count for the list content; for the hourly series, how many of the scope's stations have one.
  const countText = (() => {
    if (notAvailable) return word("Export, not available");
    // The count itself was refused or failed (a bad request, no such scope, a server error): the member is told, with one retry below.
    if (countFailed) return word("Export, not created");
    if (total === undefined) return null;
    if (series) {
      if (seriesOver) return word("Export, series too large", { limit: seriesLimit });
      if (seriesCount === 0) return word("Export, count, series none");
      if (seriesCount !== undefined && seriesCount < total)
        return word("Export, count, series fewer", { n: seriesCount, m: total, count: seriesCount });
      return word("Export, count", { n: total, count: total });
    }
    if (tooLarge) return word("Export, too large", { limit: count.data!.limit });
    return word("Export, count", { n: total, count: total });
  })();

  const radio = "flex min-h-11 items-center gap-2 text-sm";
  const kinds: { id: Kind; key: string; vars?: Record<string, unknown> }[] = [
    ...(list
      ? [{ id: "list" as Kind, key: "Export, scope, list", vars: { n: list.keys.length, count: list.keys.length } }]
      : []),
    ...(station ? [] : [{ id: "area" as Kind, key: "Export, scope, area" }]),
    { id: "station" as Kind, key: "Export, scope, substation" },
  ];
  const matches =
    !station && kind === "station"
      ? bundle.units.filter((u) => `${u.name} ${u.key}`.toLowerCase().includes(found.trim().toLowerCase())).slice(0, 6)
      : [];

  const stateLine = line && (
    <p role="status" aria-live="polite" className="mt-1 text-xs" data-testid={`${testid}-state`}>
      {line}
      {retry && (
        <button
          type="button"
          className="ml-2 inline-flex min-h-11 items-center px-2 text-accent underline"
          onClick={() => void run(true)}
          data-testid={`${testid}-retry`}
        >
          {t("Series download, retry")}
        </button>
      )}
    </p>
  );

  return (
    <div ref={root} className="relative" data-testid={testid}>
      <button
        type="button"
        className="inline-flex min-h-11 items-center rounded-md border border-line bg-surface px-3 text-sm font-medium hover:border-ink"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen(!open)}
        data-export-trigger
        data-testid={`${testid}-button`}
      >
        {t(label)}
      </button>
      {!open && stateLine}
      {open && (
        <div
          role="dialog"
          aria-labelledby={heading}
          className={cn(
            "z-40 space-y-3 border border-line bg-surface p-4 text-sm shadow-float",
            // A phone's panel is a sheet at the bottom of the screen; a wider screen's hangs under the button.
            "max-md:fixed max-md:inset-x-0 max-md:bottom-0 max-md:max-h-[85vh] max-md:overflow-y-auto max-md:rounded-t-card",
            "md:absolute md:right-0 md:top-full md:mt-1 md:w-[26rem] md:rounded-card",
          )}
          data-testid={`${testid}-panel`}
        >
          {has("Export, heading") && (
            <h3 id={heading} className="font-semibold">
              {t("Export, heading")}
            </h3>
          )}
          <fieldset>
            {has("Export, scope, heading") && (
              <legend className="text-xs text-mute">{t("Export, scope, heading")}</legend>
            )}
            {kinds.map((k) =>
              has(k.key) ? (
                <label key={k.id} className={radio}>
                  <input
                    type="radio"
                    name={`${testid}-scope`}
                    checked={kind === k.id}
                    onChange={() => {
                      setKind(k.id);
                      if (k.id === "list") setContent("list");
                    }}
                    data-testid={`${testid}-scope-${k.id}`}
                  />
                  {t(k.key, k.vars ?? {})}
                </label>
              ) : null,
            )}
            {kind === "area" && (
              <select
                className="mt-1 min-h-11 w-full rounded-md border border-line bg-surface px-2"
                value={area}
                onChange={(e) => setArea(e.target.value)}
                aria-label={t("Export, scope, area")}
                data-testid={`${testid}-area`}
              >
                {bundle.areas.map((a) => (
                  <option key={a} value={a}>
                    {bundle.areaNames[a]?.[lang] ?? a}
                  </option>
                ))}
              </select>
            )}
            {kind === "station" && !station && (
              <div className="mt-1">
                <input
                  type="search"
                  className="min-h-11 w-full rounded-md border border-line px-2"
                  value={found}
                  onChange={(e) => setFound(e.target.value)}
                  aria-label={t("Export, scope, substation")}
                  placeholder={word("Grid, search, placeholder") ?? undefined}
                  data-testid={`${testid}-find`}
                />
                {matches.length > 0 && !matches.some((u) => u.key === found) && (
                  <ul>
                    {matches.map((u) => (
                      <li key={u.key}>
                        <button
                          type="button"
                          className="min-h-11 w-full text-left"
                          onClick={() => setFound(u.key)}
                          data-testid={`${testid}-pick-${u.key}`}
                        >
                          <PlaceName text={u.name} /> <span className="text-xs text-mute">{u.key}</span>
                        </button>
                      </li>
                    ))}
                  </ul>
                )}
              </div>
            )}
          </fieldset>
          <fieldset>
            {has("Export, content, heading") && (
              <legend className="text-xs text-mute">{t("Export, content, heading")}</legend>
            )}
            {has("Export, content, list") && (
              <label className={radio}>
                <input
                  type="radio"
                  name={`${testid}-content`}
                  checked={content === "list"}
                  onChange={() => setContent("list")}
                  data-testid={`${testid}-content-list`}
                />
                {t("Export, content, list")}
              </label>
            )}
            {has("Export, content, series") && seriesOk && (
              <label className={radio}>
                <input
                  type="radio"
                  name={`${testid}-content`}
                  checked={content === "series"}
                  onChange={() => setContent("series")}
                  data-testid={`${testid}-content-series`}
                />
                {t("Export, content, series")}
              </label>
            )}
          </fieldset>
          {!series && has("Export, format, heading") && (
            <fieldset>
              <legend className="text-xs text-mute">{t("Export, format, heading")}</legend>
              <div className="flex gap-4">
                {(["csv", "geojson"] as StationExportFormat[]).map((f) => (
                  <label key={f} className={radio}>
                    <input
                      type="radio"
                      name={`${testid}-format`}
                      checked={format === f}
                      onChange={() => setFormat(f)}
                      data-testid={`${testid}-format-${f}`}
                    />
                    {f === "csv" ? "CSV" : "GeoJSON"}
                  </label>
                ))}
              </div>
            </fieldset>
          )}
          {countText && (
            <p role="status" aria-live="polite" data-testid={`${testid}-count`}>
              {countText}
            </p>
          )}
          {iw.exists("Series export, terms", { ns: "workbench" }) && (
            <p className="text-xs text-mute" data-testid={`${testid}-terms`}>
              {tw("Series export, terms")}
            </p>
          )}
          {i18n.exists("Headroom, caveat, member, lead", { ns: "headroom" }) && (
            <p className="text-xs text-mute" data-testid={`${testid}-caveat`}>
              {th("Headroom, caveat, member, lead")}
            </p>
          )}
          {countFailed && has("Series download, retry") && (
            <button
              type="button"
              className="inline-flex min-h-11 items-center px-2 text-accent underline"
              onClick={() => void count.refetch()}
              data-testid={`${testid}-count-retry`}
            >
              {t("Series download, retry")}
            </button>
          )}
          {stateLine}
          <button
            type="button"
            className={ghostButton}
            disabled={!canGo}
            onClick={() => void run()}
            data-testid={`${testid}-go`}
          >
            {t("Export, button")}
          </button>
        </div>
      )}
    </div>
  );
}
