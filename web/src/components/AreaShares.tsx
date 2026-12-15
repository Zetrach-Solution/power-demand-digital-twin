import { useTranslation } from "react-i18next";
import { useAreaFrame, useBundle } from "@/data/hooks";
import type { Lang } from "@/data/types";
import { nf } from "@/lib/time";
import { belowZeroCount } from "@/lib/belowZero";
import { useGrid } from "@/state/store";

/**
 * The share of counted substations below zero, by area: a result, so it sits in the display region and not among the controls. The shares are the cursor
 * hour's.
 */
export function AreaShares() {
  const { i18n } = useTranslation("workbench-controls");
  const { t } = useTranslation("workbench");
  const { t: tg } = useTranslation("grid-web");
  const lang = i18n.language as Lang;
  const bundle = useBundle();
  const { areas, cursor } = useGrid();
  const all = bundle.data?.areas ?? [];
  const names = bundle.data?.areaNames ?? {};
  const shownAreas = areas.length === 0 ? all : all.filter((a) => areas.includes(a));
  // The list states the agreed rule: the share of the counted substations below zero at this hour, as the data side serves it (shareBelowZero). The area's
  // sum in MW is a different quantity and is never drawn here. An area with no share served is an empty row: a dash.
  const frame = useAreaFrame(cursor, "net");
  const rowOf = (area: string) => frame.data?.areas.find((r) => r.area === area);
  const shareOf = (area: string) => rowOf(area)?.shareBelowZero ?? null;
  return (
    <section>
      <h2 className="mb-1 text-xs font-medium">{tg("Ranking, heading")}</h2>
      <ul className="space-y-1" data-testid="ranking">
        {shownAreas.map((area) => {
          const share = shareOf(area);
          const m = rowOf(area)?.stations ?? 0;
          // Each bar has its own base at the bar: the area, its share and the counted substations it rests on, as a tooltip and as its accessible name.
          const base = t("Profile, bar, below zero", {
            child: names[area]?.[lang] ?? area,
            share: Math.round((share ?? 0) * 100),
            n: nf(belowZeroCount(share ?? 0, m), lang, 0),
            m: nf(m, lang, 0),
            count: m,
          });
          return (
            <li
              key={area}
              className="flex min-h-9 items-center gap-2 text-xs"
              data-area={area}
              data-testid={share === null ? "ranking-empty" : "ranking-row"}
            >
              <span className="w-20 shrink-0 font-medium">{names[area]?.[lang] ?? area}</span>
              {share === null ? (
                <span className="tabular-nums text-mute">—</span>
              ) : (
                <>
                  <span
                    className="h-2 flex-1 rounded-xs bg-line"
                    role="img"
                    aria-label={base}
                    title={base}
                    data-testid="ranking-bar"
                  >
                    <span className="block h-full rounded-xs bg-ink" style={{ width: `${share * 100}%` }} />
                  </span>
                  <span className="w-10 shrink-0 text-right tabular-nums">{Math.round(share * 100)}%</span>
                </>
              )}
            </li>
          );
        })}
      </ul>
    </section>
  );
}
