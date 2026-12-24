import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { useBundle, useHeadroom, useHeadroomMap } from "@/data/hooks";
import type { HeadroomKind, Lang, NoValueReason } from "@/data/types";
import { Skeleton } from "@/components/Skeleton";
import { queryState, type QueryState } from "@/lib/queryState";
import { nf } from "@/lib/time";
import { cn } from "@/lib/utils";
import { InfoPopover } from "@/shell/InfoPopover";
import { HeadroomLimits } from "./HeadroomLimits";
import { useGrid } from "@/state/store";
import { useDirection } from "@/state/useDirection";

const DASH = "—";
const SIDES: Record<HeadroomKind, { key: string; stationKey: string }> = {
  reverse: { key: "Strip, cell, added generation", stationKey: "Strip, cell, added generation, this substation" },
  load: { key: "Strip, cell, added load", stationKey: "Strip, cell, added load, this substation" },
};
const ORDER: HeadroomKind[] = ["reverse", "load"];

/** The "Why, short" code a station's missing value names: the member-safe reason where the data names one, else the reason behind it. */
export function shortReasonCode(reason: NoValueReason | null, memberReason: string | null): string | null {
  if (memberReason === "noOwnSeries") return "series-shared";
  if (memberReason === "negativeDemand") return "negative-demand";
  return reason;
}

/** The copy key of that reason's full sentence, as the card words it: what a cell's accessible name carries when the cell shows only the short words. */
export function fullReasonKey(reason: NoValueReason | null, memberReason: string | null): string | null {
  if (memberReason) return `memberReason.${memberReason}`;
  if (!reason) return null;
  if (reason === "no-capacity") return "No value, no capacity";
  if (reason === "no-published-flow") return "No value, load, level from capacity";
  return reason === "series-shared" ? "memberReason.noOwnSeries" : "memberReason.negativeDemand";
}

/** The rows the strip's caveat needs: its screening line and the link to the claim. Without them the strip draws its cells and no caveat. */
const CAVEAT_ROWS = ["Headroom, caveat, member, lead", "Claim reference"] as const;

/**
 * The headroom page's KPI strip (docs/design/spec-one-fact-one-place.md section 4): one cell per side the data serves, the side in view underlined, empty (a dash) until a substation is selected
 * and then its own value in MW with "this substation" in the label, or the short reason where it has none. It names no scope, draws no count and never sums MW. At its right end, always, the
 * screening caveat: the line, and the link to what the value is; where the strip narrows the line moves into an info button and the link stays. The cells are also the side switch.
 */
export function HeadroomStrip({ compact = false }: { compact?: boolean }) {
  const { t, i18n } = useTranslation("workbench");
  const { t: th } = useTranslation("headroom");
  const lang = i18n.language as Lang;
  const direction = useDirection();
  const { focus, setDirection } = useGrid();
  const bundle = useBundle().data;
  const reverseQuery = useHeadroomMap("reverse");
  const loadQuery = useHeadroomMap("load");
  const reverse = reverseQuery.data;
  const load = loadQuery.data;
  const kinds = ORDER.filter((k) => bundle?.headroomKinds.includes(k));
  const index = focus && bundle ? bundle.units.findIndex((u) => u.key === focus) : -1;
  const stationScope = index >= 0;
  // A map still loading or failed to load is never drawn as "no value"; with nothing selected each cell reads a dash whatever the map's state.
  const state: Record<HeadroomKind, QueryState> = {
    reverse: stationScope ? queryState(reverseQuery) : "none",
    load: stationScope ? queryState(loadQuery) : "none",
  };
  const pending = kinds.some((k) => state[k] === "pending");
  const failed = kinds.some((k) => state[k] === "error");
  const kindsKey = kinds.join();
  const cells = useMemo(
    () =>
      kinds.map((kind) => {
        const map = kind === "reverse" ? reverse : load;
        if (!stationScope || !map) return { kind, text: DASH, unit: "", full: undefined as string | undefined };
        const v = map.values[index];
        if (v !== undefined && Number.isFinite(v)) return { kind, text: nf(v, lang, 1), unit: "MW", full: undefined };
        const short = shortReasonCode(map.reasons?.[index] ?? null, map.memberReasons?.[index] ?? null);
        const full = fullReasonKey(map.reasons?.[index] ?? null, map.memberReasons?.[index] ?? null);
        return {
          kind,
          text: short && i18n.exists(`Why, short, ${short}`, { ns: "workbench" }) ? t(`Why, short, ${short}`) : DASH,
          unit: "",
          full: full && i18n.exists(full, { ns: "headroom" }) ? th(full) : undefined,
        };
      }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [kindsKey, reverse, load, index, stationScope, lang, i18n.language],
  );
  // The claim the served record names: the selected station's, on the side in view. The map response carries no claim id, and a typed one would outlive a build that changed it.
  const claimId = useHeadroom(stationScope ? focus : null, direction).data?.claimId;
  const caveat = CAVEAT_ROWS.every((k) => i18n.exists(k, { ns: "headroom" }));
  const hint = !stationScope && i18n.exists("KPI strip, hint", { ns: "workbench" });
  return (
    <div
      className={cn(compact ? "border-b border-line" : "flex min-w-0 flex-1 items-center gap-x-1 px-2")}
      data-testid="scope-bar"
      role="group"
      aria-busy={pending || undefined}
      aria-label={
        stationScope || !i18n.exists("KPI strip, no selection", { ns: "workbench" })
          ? undefined
          : t("KPI strip, no selection")
      }
    >
      <div className={compact ? "grid grid-cols-2" : "contents"}>
        {cells.map((c) => {
          const row = SIDES[c.kind];
          // The phone keeps the label whole: the unit and the value are the cell's point, so the "this substation" tail is dropped there.
          const label =
            stationScope && !compact && i18n.exists(row.stationKey, { ns: "headroom" }) ? row.stationKey : row.key;
          return (
            <button
              key={c.kind}
              type="button"
              aria-pressed={direction === c.kind}
              onClick={() => setDirection(c.kind)}
              className={cn(
                "flex min-h-11 min-w-0 cursor-pointer flex-col justify-center border-b-2 px-3 text-left leading-tight hover:bg-ink/[0.06] focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-accent desk:min-h-10",
                direction === c.kind ? "border-accent" : "border-transparent",
                compact && "pb-0.5",
              )}
              data-testid={`strip-cell-${c.kind}`}
            >
              <span className="truncate text-[11px] text-mute">{th(label)}</span>
              <span className="tabular-nums" data-testid={`strip-figure-${c.kind}`}>
                {state[c.kind] === "pending" ? (
                  // A first load shows the figure's shape (components/Skeleton.tsx), never "\u2014"; the strip says it is busy.
                  <span className="block" data-testid="strip-figure-loading">
                    <Skeleton className={compact ? "h-4 w-12" : "h-[17px] w-14"} />
                  </span>
                ) : state[c.kind] === "error" ? null : (
                  <>
                    <span
                      className={cn(
                        "font-medium leading-none",
                        c.unit || c.text === DASH ? "font-mono text-[17px]" : "line-clamp-2 text-[11px] leading-[12px]",
                      )}
                    >
                      {c.text}
                    </span>
                    {c.full && <span className="sr-only">{c.full}</span>}
                    {c.unit && (
                      <span className="ml-0.5 text-[11px] text-mute">
                        {"\u00a0"}
                        {c.unit}
                      </span>
                    )}
                  </>
                )}
              </span>
            </button>
          );
        })}
      </div>
      {hint && (
        <div
          className={compact ? "px-3 pb-1 pt-0.5 text-[11px] text-mute" : "ml-2 min-w-0 truncate text-xs text-mute"}
          data-testid="strip-hint"
        >
          {t("KPI strip, hint")}
        </div>
      )}
      {failed && (
        // The hint slot with a substation selected: a map that failed to load says so as an alert, which wraps and is never cut.
        <div className={compact ? "px-3 pb-1 pt-0.5 text-[11px] text-mute" : "ml-2 min-w-0 text-xs text-mute"}>
          <span role="alert" className="text-ink" data-testid="strip-could-not-load">
            {t("Panel, details could not load", { ns: "shell" })}
          </span>
        </div>
      )}
      {caveat && (
        <div
          className={
            compact
              ? "flex flex-wrap items-center gap-x-2 px-3 pb-1.5 text-[11px] leading-tight text-mute"
              : "ml-auto flex shrink-0 flex-col items-end text-[11px] leading-tight text-mute"
          }
          data-testid="strip-caveat"
        >
          <span className="inline-flex items-center gap-0.5">
            <span className="hidden min-[1280px]:inline" data-testid="strip-caveat-line">
              {th("Headroom, caveat, member, lead")}
            </span>
            <span className="min-[1280px]:hidden">
              <InfoPopover
                name={th("Headroom, caveat, member, lead")}
                side="bottom"
                align="end"
                testId="strip-caveat-info"
              >
                <p>{th("Headroom, caveat, member, lead")}</p>
              </InfoPopover>
            </span>
          </span>
          <InfoPopover
            label={th("Claim reference")}
            name={th("Claim reference")}
            side="bottom"
            align="end"
            testId="strip-caveat-link"
          >
            <HeadroomLimits claimId={claimId} />
          </InfoPopover>
        </div>
      )}
    </div>
  );
}

/** The strip is drawn once a side is served; with none it is closed. */
export function useHeadroomStrip(): boolean {
  const bundle = useBundle().data;
  return Boolean(bundle?.headroomKinds.length);
}
