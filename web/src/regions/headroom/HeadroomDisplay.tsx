import { CalendarDays, ChevronLeft, ChevronRight } from "lucide-react";
import { useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { CurveChart } from "@/components/CurveChart";
import { PlaceName } from "@/components/PlaceName";
import { YearProfile } from "@/components/YearProfile";
import { NearbyList } from "./NearbyList";
import { queryState } from "@/lib/queryState";
import { PanelSkeleton } from "@/components/Skeleton";
import { HourlyChart } from "@/components/HourlyChart";
import { SeriesDownload } from "@/components/SeriesDownload";
import { HeadroomNational } from "./HeadroomNational";
import { useBundle, useOutline, useHeadroom, useHeadroomMap, useHeadroomSeries, useReachedShare } from "@/data/hooks";
import type { Headroom, Lang } from "@/data/types";
import { focusInspectorName } from "@/inspector/InspectorFrame";
import { sampleCurve } from "@/lib/curveOption";
import { niceTicks } from "@/lib/ticks";
import { button } from "@/lib/controlStyles";
import { cn } from "@/lib/utils";
import { detailDomain, hourParts, longDate, nf } from "@/lib/time";
import { MW } from "@/lib/units";
import { useGrid, yearHours, yearStart } from "@/state/store";
import { useDirection } from "@/state/useDirection";

const DURATION_POINTS = 241;

/** The duration curve of the year's hours, sorted, with the build's gridlines, the capacity line, and the 90-percent and median points marked. */
function DurationChart({ h, label, lang }: { h: Headroom; label: string; lang: Lang }) {
  const { t, i18n } = useTranslation("headroom");
  const share = useReachedShare();
  // The axis reaches the first build gridline above the curve and the capacity; it states no maximum.
  const needed = Math.max(h.operatingCapacityMw, h.duration[0] ?? 0);
  const top = h.gridlines.find((g) => g >= needed) ?? needed;
  const chart = useMemo(
    () => ({
      lines: [
        {
          values: sampleCurve(h.duration, DURATION_POINTS).map((v) => Math.min(v, top)),
          colour: "accent" as const,
          width: 2,
        },
      ],
      range: [0, top] as [number, number],
      yTicks: niceTicks(0, top, 3),
      gridlines: h.gridlines.filter((g) => g <= top),
      xLabels: new Map(
        // The curve holds one value per hour of the year, so its length is the year's hours.
        [0, 0.5, 1].map((f) => [Math.round(f * (DURATION_POINTS - 1)), nf(Math.round(f * h.duration.length), lang, 0)]),
      ),
    }),
    [h.duration, h.gridlines, top, lang],
  );
  const reached =
    share === undefined ? undefined : t("Chart, share-of-hours marker", { share, ns: "workbench-controls" });
  return (
    <CurveChart
      {...chart}
      yFormat={(v) => nf(v, lang, 0)}
      unit={MW}
      xUnit={
        i18n.exists("Chart axis, hours of the year", { ns: "workbench-controls" })
          ? t("Chart axis, hours of the year", { ns: "workbench-controls" })
          : undefined
      }
      label={label}
      testId="duration-chart"
      plotAspect={640 / 180}
      reference={h.operatingCapacityMw}
      referenceTestId="duration-capacity"
      marks={[
        {
          at: 0.9,
          value: Math.min(h.reached90, top),
          testId: "duration-marker-90",
          dataValue: String(h.reached90),
          name: reached,
          figure: `${nf(h.reached90, lang, 1, true)} ${MW}`,
          filled: true,
          size: 5,
        },
        {
          at: 0.5,
          value: Math.min(h.median, top),
          testId: "duration-marker-median",
          name: t("Chart, median marker", { ns: "workbench-controls" }),
          figure: `${nf(h.median, lang, 1, true)} ${MW}`,
          filled: false,
          size: 5,
        },
      ]}
    />
  );
}

/** The date of the day shown, as the date control writes it: the fiscal year's first day plus the day index. */
const isoDay = (day: number) => new Date(yearStart() + day * 86_400_000).toISOString().slice(0, 10);

/**
 * The panel's own control for the day chart: a stepper around the date written in the page's language (never the browser's), with a small calendar button that opens the
 * native date picker for a jump. "Chart, day control" labels it and names the calendar button; a step button is named by the date it goes to. The map is a
 * whole-year value and has no time of its own.
 */
function DayControl({ day, onDay }: { day: number; onDay: (n: number) => void }) {
  const { t, i18n } = useTranslation("workbench-controls");
  const lang = i18n.language as Lang;
  const picker = useRef<HTMLInputElement>(null);
  if (!i18n.exists("Chart, day control", { ns: "workbench-controls" })) return null;
  const last = yearHours() / 24 - 1;
  const written = (n: number) => hourParts(n * 24, lang).date;
  const step =
    "inline-flex min-h-11 min-w-11 items-center justify-center rounded-ctl border border-line bg-surface disabled:opacity-40";
  return (
    <div className="relative mb-1 flex flex-wrap items-center gap-1 text-xs" data-testid="day-control">
      <span className="font-medium">{t("Chart, day control")}</span>
      <button
        type="button"
        className={step}
        disabled={day <= 0}
        aria-label={day > 0 ? written(day - 1) : undefined}
        onClick={() => onDay(day - 1)}
        data-testid="day-prev"
      >
        <ChevronLeft className="h-4 w-4" aria-hidden="true" />
      </button>
      <span className="min-w-[9rem] text-center text-sm tabular-nums" data-testid="day-text" aria-live="polite">
        {written(day)}
      </span>
      <button
        type="button"
        className={step}
        disabled={day >= last}
        aria-label={day < last ? written(day + 1) : undefined}
        onClick={() => onDay(day + 1)}
        data-testid="day-next"
      >
        <ChevronRight className="h-4 w-4" aria-hidden="true" />
      </button>
      <button
        type="button"
        className={step}
        aria-label={t("Chart, day control")}
        onClick={() => picker.current?.showPicker?.()}
        data-testid="day-calendar"
      >
        <CalendarDays className="h-4 w-4" aria-hidden="true" />
      </button>
      {/* The native control is the jump: it is not shown, so its own format never appears. */}
      <input
        ref={picker}
        type="date"
        className="pointer-events-none absolute left-0 top-full h-px w-px opacity-0"
        tabIndex={-1}
        aria-hidden="true"
        value={isoDay(day)}
        min={isoDay(0)}
        max={isoDay(last)}
        onChange={(e) => {
          const n = Math.round((Date.parse(`${e.target.value}T00:00:00Z`) - yearStart()) / 86_400_000);
          if (Number.isFinite(n) && n >= 0 && n <= last) onDay(n);
        }}
        data-testid="day-date"
      />
    </div>
  );
}

/**
 * The display region of the headroom module. It never shows a maximum and never ranks: the card holds the level reached in most hours with its
 * caveat beside it, the median, the hours above capacity, the duration curve, the lowest hour, and the basis (capacity and its field, run, as-of, claim).
 */
export function HeadroomDisplayRegion() {
  const { t, i18n } = useTranslation("headroom");
  const { t: tg } = useTranslation("grid-web");
  // The hours-above count's unit is the screen's row for the same count ("Screen, unit, hours"), reused rather than repeated: the word for hours in each language.
  const { t: tw } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  const bundle = useBundle();
  const direction = useDirection();
  const { focus, setDirection, place, select } = useGrid();
  const hr = useHeadroom(focus, direction);
  // A station picked from the card's own lists (the municipality's, the nearby one) replaces the button pressed, so the focus goes to the inspector's name.
  const pick = (key: string) => {
    select(key);
    focusInspectorName();
  };
  // The day the chart shows is the panel's own: it starts at the day of the station's lowest hour (the smallest value on the card) and changes with the date control.
  const lowestDay = hr.data ? Math.floor(hr.data.lowest.hour / 24) : undefined;
  const [pickedDay, setPickedDay] = useState<{ key: string | null; day: number } | null>(null);
  // A new station or direction returns the chart to its lowest day (state adjusted while rendering, when the input changes).
  const [lastPick, setLastPick] = useState({ focus, direction });
  if (lastPick.focus !== focus || lastPick.direction !== direction) {
    setLastPick({ focus, direction });
    setPickedDay(null);
  }
  const day = pickedDay && pickedDay.key === focus ? pickedDay.day : (lowestDay ?? 0);
  const outline = useOutline(focus);
  const series = useHeadroomSeries(focus, direction);
  const map = useHeadroomMap(direction);
  const unit = bundle.data?.units.find((u) => u.key === focus);
  const index = bundle.data?.units.findIndex((u) => u.key === focus) ?? -1;
  // The station's own record says it where there is one; a unit with no value has none, so the map's per-unit flag speaks for it. Its absence is not a clearance.
  const longFeeder = hr.data?.longFeederLikely ?? (index >= 0 ? map.data?.longFeederLikely?.[index] : null) ?? false;
  const noteId = useId();
  // The jump's row says "added generation", so it is offered only from the load side, where that is where it goes. The copy has no row for a jump to load.
  const other = direction === "load" && bundle.data?.headroomKinds.includes("reverse") ? "reverse" : undefined;
  if (!unit) {
    return (
      <div data-testid="display-region">
        {!place && <HeadroomNational />}
        <p className="p-3 text-sm text-mute" data-testid="selection-none">
          {i18n.exists("Panel, nothing selected, headroom", { ns: "headroom" })
            ? t("Panel, nothing selected, headroom")
            : tg("Panel, nothing selected")}
        </p>
        {place && (
          <section className="mt-3 space-y-1" data-testid="place-list">
            {/* The heading is the PM's row; with none served the list stands under no heading. */}
            {i18n.exists("Panel, municipality, substations", { ns: "headroom" }) && (
              <h3 className="text-sm font-semibold">
                {t("Panel, municipality, substations", { municipality: place.name })}
              </h3>
            )}
            <ul>
              {place.keys.map((k) => {
                const u = bundle.data?.units.find((x) => x.key === k);
                return u ? (
                  <li key={k}>
                    <button
                      type="button"
                      className="flex min-h-11 w-full items-center text-left text-sm underline-offset-2 hover:underline"
                      onClick={() => pick(k)}
                      data-testid="place-station"
                    >
                      <PlaceName text={u.name} />
                    </button>
                  </li>
                ) : null;
              })}
            </ul>
          </section>
        )}
      </div>
    );
  }
  // The name, the place and the scope's label line are the inspector frame's header; what stays here is what the card says about this value: the long-feeder flag, the notes on the outline, and the screening label.
  const header = (
    <section>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          {longFeeder && (
            // The caveat changes how the figure is read, so it is visible text under the chip (never a tooltip) and the chip's description, read once.
            <div className="mt-1" data-testid="long-feeder">
              <span
                className="inline-block rounded-full border border-dashed border-ink px-2 py-0.5 text-xs"
                aria-describedby={noteId}
                data-testid="long-feeder-chip"
              >
                {t("Flag, long feeder, chip")}
              </span>
              <p id={noteId} data-testid="long-feeder-note" className="mt-1 text-xs text-mute">
                {t("Flag, long feeder")}
              </p>
            </div>
          )}
          {outline === "point" && i18n.exists("Station, no service area", { ns: "workbench-controls" }) && (
            <p className="text-xs" data-testid="no-outline">
              {t("Station, no service area", { ns: "workbench-controls" })}
            </p>
          )}
          {outline === "none" && (
            <p className="text-xs" data-testid="not-drawn">
              {t("Station, not drawn", { ns: "workbench-controls" })}
            </p>
          )}
        </div>
      </div>
    </section>
  );

  const state = queryState(hr);
  // A first load shows the panel's shape (components/Skeleton.tsx); a failed call says so as an alert. Neither is "no value", so neither offers the jump or the neighbours.
  if (state === "pending") {
    return (
      <div className="flex flex-col gap-3 p-3" data-testid="display-region">
        {header}
        <PanelSkeleton />
      </div>
    );
  }
  if (state === "error") {
    return (
      <div className="flex flex-col gap-3 p-3" data-testid="display-region">
        {header}
        <p role="alert" className="text-sm" data-testid="headroom-could-not-load">
          {t("Panel, details could not load", { ns: "shell" })}
        </p>
      </div>
    );
  }
  if (!hr.data) {
    return (
      <div className="flex flex-col gap-3 p-3" data-testid="display-region">
        {header}
        {/* The reason a station has no value is the strip's: its cell says it short and carries the whole sentence, so the inspector repeats it nowhere (docs/design/spec-one-fact-one-place.md section 1).
            What stays here is the way to the other side's map. */}
        {other && (
          <section data-testid="no-value-card">
            <button className={cn(button(), "w-auto")} onClick={() => setDirection(other)} data-testid="no-value-jump">
              {t("No value, show reverse flow", { ns: "workbench-controls" })}
            </button>
          </section>
        )}
        {/* The neighbours are the same list the card with a value has, after the reason and the way to the other side: only the others that show a value are listed, the rest are counted. */}
        {bundle.data && focus && (
          <NearbyList units={bundle.data.units} focus={focus} values={map.data?.values} lang={lang} onSelect={pick} />
        )}
      </div>
    );
  }

  const h = hr.data;
  const domain = detailDomain(day * 24, 24, h.duration.length);
  const lowest = hourParts(h.lowest.hour, lang);
  return (
    <div className="flex flex-col gap-3 p-3" data-testid="display-region">
      {header}
      <section data-testid="headroom-figures">
        {/* The value itself is the strip's cell and the key's statistic; what stays is the label of what was screened and the card's own figures. The caveat is the strip's, once. */}
        {i18n.exists("Card, screened on", { ns: "headroom" }) && (
          <p className="text-[11px]" data-testid="screened-on" data-peek-end="">
            {t("Card, screened on")}
          </p>
        )}
        <dl
          className="mt-2 grid grid-cols-[minmax(0,1fr)_auto] items-baseline gap-x-3 gap-y-1.5 text-xs"
          data-testid="lowest-and-capacity"
          data-mid-end=""
        >
          <dt className="text-mute">{t("Card label, median")}</dt>
          <dd className="text-right text-base font-bold tabular-nums" data-testid="median">
            {nf(h.median, lang, 1, true)} <span className="text-[11px] font-normal text-mute">{MW}</span>
          </dd>
          <dt className="text-mute">{t("Card label, hours above capacity")}</dt>
          <dd className="text-right text-base font-bold tabular-nums" data-testid="hours-above">
            {nf(h.hoursAbove, lang, 0)}{" "}
            <span className="text-[11px] font-normal text-mute">{tw("Screen, unit, hours")}</span>
          </dd>
          <dt className="text-mute">
            {t("Card label, lowest hour")}
            <span className="block" data-testid="lowest-when">
              {lowest.date} {lowest.hh}:00
            </span>
          </dt>
          <dd className="text-right text-base font-bold tabular-nums" data-testid="lowest">
            {nf(h.lowest.value, lang, 1, true)} <span className="text-[11px] font-normal text-mute">{MW}</span>
          </dd>
        </dl>
        {(h.aboveCapacity || h.hoursAbove > 0) && (
          // A quiet disclosure: the headline, the tier and the hours-above figure below carry the meaning; the sentences are behind the control, muted and regular.
          <details className="mt-1 text-[11px] text-mute" data-testid="above-capacity">
            <summary className="inline-flex min-h-6 cursor-pointer items-center" data-testid="above-capacity-toggle">
              {t("Card, details")}
            </summary>
            {h.hoursAbove > 0 && (
              <p className="mt-0.5" data-testid="exceeds">
                {t("Mark, flow exceeds capacity", { hours: h.hoursAbove, count: h.hoursAbove })}
              </p>
            )}
            {h.aboveCapacity && (
              <p className="mt-0.5" data-testid="above-capacity-text">
                {t("Detail, above capacity")}
              </p>
            )}
          </details>
        )}
      </section>

      <section>
        <div className="mb-0.5 text-xs font-medium">{t("Detail, duration curve, heading")}</div>
        <DurationChart h={h} label={t("Detail, duration curve, heading")} lang={lang} />
      </section>

      <section className="rounded-ctl border border-line p-2" data-testid="capacity-block">
        <div className="text-[11px] text-mute">{t("Card label, capacity")}</div>
        <div className="text-lg font-bold tabular-nums" data-testid="capacity">
          {nf(h.operatingCapacityMw, lang)} <span className="text-[11px] font-normal text-mute">{MW}</span>
        </div>
        <div className="text-[11px] text-mute" data-testid="capacity-source">
          {t("Card, capacity source")}
        </div>
      </section>

      <section>
        <div className="mb-0.5 text-xs font-medium">
          {t("Chart, headroom on the day", { ns: "workbench-controls" })}
        </div>
        <DayControl day={day} onDay={(n) => setPickedDay({ key: focus, day: n })} />
        {!(pickedDay && pickedDay.key === focus) &&
          i18n.exists("Chart, day control, opening day", { ns: "workbench-controls" }) && (
            <p className="mb-1 text-[11px] text-mute" data-testid="day-opening">
              {t("Chart, day control, opening day", { ns: "workbench-controls" })}
            </p>
          )}
        {series.data && (
          <HourlyChart
            series={[{ id: "net", key: "headroom", values: series.data }]}
            domain={domain}
            cursor={h.lowest.hour}
            reference={h.operatingCapacityMw}
            label={t("Chart, headroom on the day", { ns: "workbench-controls" })}
            testId="day-chart"
            lang={lang}
            unit={MW}
          />
        )}
      </section>

      {/* The year profile is for a member build only (the Validator's condition), and only where its heading row is served. */}
      {series.data &&
        bundle.data?.audience === "member" &&
        i18n.exists("Card, year profile, heading", { ns: "headroom" }) && (
          <section data-testid="year-profile-card">
            <div className="mb-0.5 text-xs font-medium">{t("Card, year profile, heading")}</div>
            <YearProfile
              values={series.data}
              lowestHour={h.lowest.hour}
              label={t("Card, year profile, heading")}
              lang={lang}
            />
            {/* The same card says the hourly values are not validated, never behind a hover or a fold. */}
            <p className="text-[11px] text-mute" data-testid="year-profile-note">
              {t("Detail, lowest hour", { value: nf(h.lowest.value, lang, 1, true) })}
            </p>
          </section>
        )}

      {bundle.data && focus && (
        <NearbyList units={bundle.data.units} focus={focus} values={map.data?.values} lang={lang} onSelect={pick} />
      )}

      {focus && unit?.hasSeries && (
        <section>
          <SeriesDownload key={focus} scope={{ scope: "station", key: focus }} />
        </section>
      )}

      <section className="rounded-ctl border border-line p-2 text-xs" data-testid="basis">
        {bundle.data?.audience === "internal" && (
          <h3 className="mb-1 font-medium">{t("Basis, heading", { ns: "workbench-controls" })}</h3>
        )}
        {/* The card's only date is the build date (the read model's as_of); the operating capacity has no date of its own, so no row gives it one. */}
        <p className="text-mute" data-testid="as-of">
          {t("Card, estimate built", { built: longDate(h.asOf, lang) })}
        </p>
      </section>
    </div>
  );
}
