import { createElement, Fragment, useMemo, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useBundle, useHeadroomMap, useReachedShare } from "@/data/hooks";
import type { Lang } from "@/data/types";
import { nf } from "@/lib/time";
import { useGrid } from "@/state/store";
import { useDirection } from "@/state/useDirection";
import { useHeadroomCounts } from "./useHeadroomCounts";

/** The cell: its text, and whether that text is one substation's MW (a whole-year value on one side, which never stands without its side and its statistic). */
export interface HeadroomCell {
  text: string;
  mw: boolean;
}

/**
 * What the Indicative headroom cell says, following the breadcrumb's scope: Japan or areas, the count of substations with a value (with its denominator); a municipality, the same count for its
 * substations; a substation, its own headroom in MW on the selected side, or "No value". Never blank where the rows exist, and never the national count under a station or an area.
 */
export function useHeadroomCell(): HeadroomCell | undefined {
  const { t, i18n } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  const direction = useDirection();
  const map = useHeadroomMap(direction).data;
  const units = useBundle().data?.units;
  const { focus, place } = useGrid();
  const counts = useHeadroomCounts();
  return useMemo(() => {
    if (!map || !units) return undefined;
    if (focus) {
      const i = units.findIndex((u) => u.key === focus);
      if (i < 0) return undefined;
      const v = map.values[i];
      return v === undefined || !Number.isFinite(v)
        ? { text: t("Legend, no value", { ns: "workbench-controls" }), mw: false }
        : { text: `${nf(v, lang, 1)} ${t("Scope bar, unit, MW")}`, mw: true };
    }
    if (place) {
      const keys = new Set(place.keys);
      let n = 0;
      let withValue = 0;
      units.forEach((u, i) => {
        if (!keys.has(u.key)) return;
        n++;
        if (Number.isFinite(map.values[i] ?? Number.NaN)) withValue++;
      });
      return { text: t("Scope bar, headroom count", { n: nf(withValue, lang), m: nf(n, lang), count: n }), mw: false };
    }
    if (!counts) return undefined;
    return {
      text: t("Scope bar, headroom count", {
        n: nf(counts.withValue, lang),
        m: nf(counts.units, lang),
        count: counts.units,
      }),
      mw: false,
    };
  }, [map, units, focus, place, counts, t, lang]);
}

/**
 * The side and the statistic a headroom MW figure rests on, as visible text (the Validator's condition, 2026-11-17): the side in view and "reached or exceeded in at least {share}% of FY{fy} hours (MW)", {fy} the served fiscal year.
 * Null where the rows are not served, and then the cell shows no MW.
 */
export function useHeadroomStatistic(): ReactNode | null {
  const { t, i18n } = useTranslation("headroom");
  const share = useReachedShare();
  const direction = useDirection();
  const side: string = direction === "load" ? "Headroom, side, load" : "Headroom, side, reverse flow";
  if (!i18n.exists(side, { ns: "headroom" }) || !i18n.exists("Legend, headroom statistic", { ns: "headroom" }))
    return null;
  // Each part is its own text, so that each stays one copy row on the page.
  return createElement(
    Fragment,
    null,
    createElement("span", { "data-testid": "scope-headroom-side" }, t(side)),
    " · ",
    t("Legend, headroom statistic", { share }),
  );
}

/** The side in view alone ("Added generation (reverse flow)" or "Added load"): what a count or "No value" in the headroom cell refers to. Null where the row is not served. */
export function useHeadroomSide(): string | null {
  const { t, i18n } = useTranslation("headroom");
  const direction = useDirection();
  const side: string = direction === "load" ? "Headroom, side, load" : "Headroom, side, reverse flow";
  return i18n.exists(side, { ns: "headroom" }) ? t(side) : null;
}
