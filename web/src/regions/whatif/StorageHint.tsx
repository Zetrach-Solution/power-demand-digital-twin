import { useId } from "react";
import { useTranslation } from "react-i18next";
import type { Lang, ScenarioKpiRow } from "@/data/types";
import { nf } from "@/lib/time";
import { storageHintOf } from "./whatIf";

/**
 * The storage sizing hint of a succeeded run at the station (#1585): the battery power, energy, hours at full power and round-trip efficiency that
 * pddt_scenarios.sizing computed with the run, as a short table. A size beyond what a run takes, a year that cannot recharge the store and a run from before
 * the hint each get one row; the caveat says which run reproduces it (added storage, peak-shaving dispatch, listed last). A screening figure by a stated rule: no verdict, and no button adds it.
 */
export function StorageHint({ rows, station, lang }: { rows: ScenarioKpiRow[]; station: string; lang: Lang }) {
  const { t } = useTranslation("headroom");
  const heading = useId();
  const hint = storageHintOf(rows, station);
  const body = (() => {
    if (hint === null) return <p data-testid="whatif-storage-hint-none">{t("What-if, storage hint, none")}</p>;
    if ("shortMwh" in hint)
      return (
        <p data-testid="whatif-storage-hint-short">
          {t("What-if, storage hint, short", {
            short: nf(hint.shortMwh, lang, 1),
            unit: t("What-if, unit, energy, large"),
          })}
        </p>
      );
    return (
      <>
        <p className="text-xs text-mute">{t("What-if, storage hint, intro")}</p>
        <table className="w-full text-left text-xs" data-testid="whatif-storage-hint-table" aria-labelledby={heading}>
          <thead>
            <tr>
              <th scope="col">{t("What-if, storage hint, power")}</th>
              <th scope="col">{t("What-if, storage hint, energy")}</th>
              <th scope="col">{t("What-if, storage hint, duration")}</th>
              <th scope="col">{t("What-if, storage hint, efficiency")}</th>
            </tr>
          </thead>
          <tbody>
            <tr>
              <td>{nf(hint.powerMw, lang, 2)}</td>
              <td>{nf(hint.energyMwh, lang, 2)}</td>
              <td>{nf(hint.durationH, lang, 1)}</td>
              <td>{`${nf(hint.efficiency * 100, lang, 0)}%`}</td>
            </tr>
          </tbody>
        </table>
        {hint.beyondBounds && <p data-testid="whatif-storage-hint-beyond">{t("What-if, storage hint, beyond")}</p>}
      </>
    );
  })();
  return (
    <section className="space-y-2" data-testid="whatif-storage-hint" aria-labelledby={heading}>
      <h4 id={heading} className="font-semibold">
        {t("What-if, storage hint")}
      </h4>
      {body}
      <p className="text-xs text-mute" data-testid="whatif-storage-hint-caveat">
        {t("What-if, storage hint, caveat")}
      </p>
    </section>
  );
}
