import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import { ANALYSES, type AnalysisRow } from "@/analyses/registry";
import { LangLink } from "@/components/LangLink";
import { useSelectedYears } from "@/components/TimeDockChart";
import { useBundle } from "@/data/hooks";
import type { Lang, Variable, Year } from "@/data/types";
import { windowEnds } from "@/lib/time";
import { cn } from "@/lib/utils";
import { InfoPopover } from "@/shell/InfoPopover";
import { useGrid } from "@/state/store";

const pick = (y: Year, v: Variable) => (v === "demand" ? y.gross : y[v]);

/**
 * The time dock's derived views (#349, slice 2; the Designer's proposal of 2026-11-24, section 3): every analysis of the registry, side by side, all over the time window and the dock's
 * variable, so a brush changes the span of all of them together. Each view has its title (with the statistic it draws, where it draws one), an info button with its method, and a caption that
 * names the window. There is no switch between them. In the dock they stand in a row; where the dock has no room for them (below 1100 px, or a short window)
 * they stand one under another in the net-flow details panel instead, so each is drawn once.
 */
export function DerivedViews({ layout = "row" }: { layout?: "row" | "column" }) {
  const { t, i18n } = useTranslation("workbench-controls");
  const { t: tw } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  const focus = useGrid((s) => s.focus);
  const variable = useGrid((s) => s.series[0] ?? "net");
  const window = useGrid((s) => s.timeWindow);
  const cursor = useGrid((s) => s.cursor);
  const units = useBundle().data?.units;
  const selected = useSelectedYears();
  const [from, to] = window;
  const selectedKey = selected.map((s) => `${s.key}@${s.place}`).join(",");

  const rows = useMemo(
    (): AnalysisRow[] =>
      selected.map(({ key, place, year }) => ({
        key,
        place,
        values: pick(year, variable),
        strong: key === focus || selected.length === 1,
      })),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [selectedKey, variable, focus],
  );
  if (rows.length === 0) return null;
  // The highlighted station: the focused one, else the last one added (as the dock's track line takes it).
  const lit = rows.find((r) => r.strong) ?? rows[rows.length - 1]!;
  const litName = units?.find((u) => u.key === lit.key)?.name ?? lit.key;
  const windowText = t("Window, label", windowEnds(window, lang));
  const methodLink = i18n.exists("Footer, method link", { ns: "workbench" });

  return (
    <div
      className={cn("grid min-w-0 gap-2", layout === "row" ? "grid-cols-3" : "grid-cols-1")}
      data-testid="derived-views"
      data-window={`${from},${to}`}
      data-variable={variable}
    >
      {ANALYSES.map((a, i) => {
        const name = t(a.nameKey);
        // The unit is the chart's own (drawn at its top left), so the title does not repeat it.
        // The title names what is drawn: the station of a one-station view, or the statistic a view draws (as the proposal's mock writes it). The caption under it names the window.
        const title =
          a.inputs.stations === "highlighted"
            ? `${name} · ${litName}`
            : a.statisticKey
              ? `${name} · ${t(a.statisticKey)}`
              : name;
        const caption = windowText;
        return (
          <section
            key={a.id}
            className="min-w-0 rounded-card border border-line px-2 pb-1 pt-1.5"
            data-testid={`analysis-${a.id}`}
            data-window={`${from},${to}`}
            data-stations={(a.inputs.stations === "highlighted" ? [lit] : rows).map((r) => r.key).join(",")}
          >
            <div className="flex min-w-0 items-center gap-1">
              <h3 className="truncate text-xs font-medium" data-testid="analysis-title">
                {title}
              </h3>
              <InfoPopover
                name={name}
                side="top"
                // The last view of the row opens its explanation to the left, so the dock's own edge does not cut it.
                align={layout === "row" && i === ANALYSES.length - 1 ? "end" : "start"}
                testId={`analysis-${a.id}-info`}
              >
                <p>{t(a.infoKey)}</p>
                {methodLink && (
                  <p>
                    <LangLink to="/docs/method" className="font-medium underline underline-offset-2">
                      {tw("Footer, method link")}
                    </LangLink>
                  </p>
                )}
              </InfoPopover>
            </div>
            <p className="truncate text-[11px] leading-4 text-mute tabular-nums" data-testid="analysis-caption">
              {caption}
            </p>
            <a.Component
              rows={a.inputs.stations === "highlighted" ? [lit] : rows}
              window={window}
              cursor={cursor}
              lang={lang}
              label={`${title} · ${caption}`}
            />
          </section>
        );
      })}
    </div>
  );
}
