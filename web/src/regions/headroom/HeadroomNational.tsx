import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { useBundle, useHeadroomMap } from "@/data/hooks";
import type { Lang } from "@/data/types";
import { Skeleton } from "@/components/Skeleton";
import { queryState } from "@/lib/queryState";
import { nf } from "@/lib/time";
import { InfoPopover } from "@/shell/InfoPopover";
import { useGrid } from "@/state/store";
import { useDirection } from "@/state/useDirection";
import { useHeadroomCounts } from "./useHeadroomCounts";
import { headroomByArea } from "./headroomByArea";
import { NoValueCount } from "./NoValueCount";
import { NoValueDemand } from "./NoValueDemand";

/** For each area, the substations eligible for the side in view and how many of them have a value. On the load side the eligible are those whose level a published flow sets (decision 0038). */
export function useHeadroomByArea() {
  const direction = useDirection();
  const map = useHeadroomMap(direction).data;
  const units = useBundle().data?.units;
  return useMemo(() => headroomByArea(units, map, direction), [map, units, direction]);
}

/**
 * The national and area face of the Headroom tab (docs/design/spec-one-fact-one-place.md section 4): one quiet line with the count of substations with a value over those eligible for the side in
 * view, with an info button that opens the full wording and the no-value counts; then, for each area in scope, a bar of its substations with a value, each with its own count over its base at the bar ("{n} / {m}",
 * and as its tooltip and accessible name). No sum of MW and no order by value: the areas keep their register order.
 */
export function HeadroomNational() {
  const { t, i18n } = useTranslation("headroom");
  const { t: tw } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  const direction = useDirection();
  const { areas } = useGrid();
  const bundle = useBundle().data;
  const mapQuery = useHeadroomMap(direction);
  const by = useHeadroomByArea();
  const counts = useHeadroomCounts();
  const all = bundle?.areas ?? [];
  const names = bundle?.areaNames ?? {};
  const shown = areas.length === 0 ? all : all.filter((a) => areas.includes(a));
  let n = 0;
  let m = 0;
  for (const a of shown) {
    n += by.get(a)?.n ?? 0;
    m += by.get(a)?.m ?? 0;
  }
  const head = i18n.exists("Inspector, head, with a value, short", { ns: "headroom" });
  const full = i18n.exists("Inspector, head, with a value", { ns: "headroom" });
  const about = i18n.exists("Inspector, head, about", { ns: "workbench" });
  const bar = i18n.exists("Strip, bar, with a value", { ns: "headroom" });
  // A map still loading or failed to load is never drawn as no line; only a settled map with no rows draws nothing.
  const state = queryState(mapQuery);
  if (state === "pending")
    return (
      <div className="p-3 pb-0" aria-busy="true" data-testid="headroom-national-loading">
        <Skeleton className="h-4 w-3/4" />
      </div>
    );
  if (state === "error")
    return (
      <p role="alert" className="p-3 pb-0 text-xs" data-testid="headroom-national-could-not-load">
        {tw("Panel, details could not load", { ns: "shell" })}
      </p>
    );
  if (by.size === 0) return null;
  const args = { n: nf(n, lang), m: nf(m, lang), count: n };
  return (
    <div className="flex flex-col gap-2 p-3 pb-0" data-testid="headroom-national">
      {head && (
        <div className="flex items-center gap-1 text-xs text-mute" data-testid="headroom-head">
          {full ? (
            <>
              <span aria-hidden="true">{t("Inspector, head, with a value, short", args)}</span>
              <span className="sr-only">{t("Inspector, head, with a value", args)}</span>
            </>
          ) : (
            <span>{t("Inspector, head, with a value, short", args)}</span>
          )}
          {full && about && (
            <InfoPopover name={tw("Inspector, head, about")} side="bottom" testId="headroom-head-info">
              <p>{t("Inspector, head, with a value", args)}</p>
              {counts && direction === "reverse" && <NoValueCount counts={counts} lang={lang} />}
              {counts && direction === "load" && <NoValueDemand counts={counts} lang={lang} />}
            </InfoPopover>
          )}
        </div>
      )}
      {bar && (
        <ul className="space-y-1" data-testid="headroom-bars">
          {shown.map((a) => {
            const row = by.get(a) ?? { n: 0, m: 0 };
            const base = t("Strip, bar, with a value", {
              area: names[a]?.[lang] ?? a,
              n: nf(row.n, lang),
              m: nf(row.m, lang),
              count: row.n,
            });
            return (
              <li key={a} className="flex min-h-9 items-center gap-2 text-xs" data-area={a}>
                <span className="w-24 shrink-0 truncate font-medium" title={names[a]?.[lang] ?? a}>
                  {names[a]?.[lang] ?? a}
                </span>
                {/* The track's 1 px edge in the muted ink reaches 3:1 against the dock in both themes (WCAG 2.2 SC 1.4.11): it marks where 100 % ends. */}
                <span
                  className="h-2 min-w-0 flex-1 rounded-xs border border-mute bg-line"
                  role="img"
                  aria-label={base}
                  title={base}
                  data-testid="headroom-bar"
                >
                  <span
                    className="block h-full rounded-xs bg-ink"
                    style={{ width: `${row.m === 0 ? 0 : (row.n / row.m) * 100}%` }}
                  />
                </span>
                {/* The count over its base, readable without hover; the bar's accessible name already says it, so it is read once. */}
                <span
                  className="min-w-20 shrink-0 whitespace-nowrap text-right tabular-nums"
                  aria-hidden="true"
                  data-testid="headroom-bar-figure"
                >
                  {`${nf(row.n, lang)} / ${nf(row.m, lang)}`}
                </span>
              </li>
            );
          })}
        </ul>
      )}
    </div>
  );
}
