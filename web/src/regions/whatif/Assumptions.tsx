import { useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import { useBuild, useBundle, useRegisterSources, useScenarioHourly, useScenarioStations } from "@/data/hooks";
import type { Lang, ScenarioRunListed } from "@/data/types";
import { button } from "@/lib/controlStyles";
import { assumptionsOf, assumptionsText, priceUsedOf } from "./whatIf";

/**
 * A succeeded run's scenario assumptions (#1643): what it was screened with, as a two-column table inside a closed `<details>`, and a button that copies
 * the rows as plain text for a memo, announcing it in a live region. Every value is one the page already fetches; it waits for the run's status answer and the
 * hourly answer (or its refusal), so no row is guessed.
 */
export function Assumptions({
  run,
  station,
  lang,
}: {
  run: ScenarioRunListed | undefined;
  station: string;
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const hourly = useScenarioHourly(run?.run_id ?? null, station, true);
  const built = useBuild();
  const sources = useRegisterSources();
  const bundle = useBundle();
  // The curve that priced an arbitrage store at the station (#2102), as the stations route names it; no other run asks for it.
  const arbitrage = (run?.modifications ?? []).some((m) => m.type === "add_storage" && m.dispatch === "arbitrage");
  const screened = useScenarioStations(run?.run_id ?? null, "overload_hours", arbitrage && run?.status === "succeeded");
  const [copied, setCopied] = useState(false);
  const rows = useMemo(() => {
    if (!run || hourly.isPending || sources.isPending) return null;
    const names = new Map((bundle.data?.units ?? []).map((u) => [u.key, u.name]));
    const here = screened.data?.stations.find((s) => s.station_id === station);
    const code = bundle.data?.units.find((u) => u.key === station)?.area;
    const area = code ? (bundle.data?.areaNames[code]?.[lang] ?? code) : undefined;
    return assumptionsOf(run, hourly.data ?? null, built.data?.builtAt, sources.data ?? [], t, {
      lang,
      nameOf: (k) => names.get(k),
      price: here ? priceUsedOf(here, area, t) : null,
    });
  }, [
    run,
    hourly.isPending,
    hourly.data,
    sources.isPending,
    sources.data,
    built.data,
    bundle.data,
    screened.data,
    station,
    t,
    lang,
  ]);
  if (rows === null) return null;
  const copy = async () => {
    setCopied(false);
    try {
      await navigator.clipboard.writeText(assumptionsText(rows));
      setCopied(true);
    } catch {
      // A refused clipboard leaves the table to be selected by hand; nothing is announced.
    }
  };
  return (
    <details className="text-xs" data-testid="whatif-assumptions">
      <summary className="cursor-pointer text-sm font-semibold max-desk:min-h-11">{t("What-if, assumptions")}</summary>
      <div className="mt-1 space-y-2">
        <p className="text-mute">{t("What-if, assumptions, intro")}</p>
        {screened.data?.stations.find((s) => s.station_id === station)?.price_curve === "no_market_price_area" && (
          <p data-testid="whatif-price-no-market">{t("What-if, price, no market area")}</p>
        )}
        <table className="w-full text-left" data-testid="whatif-assumptions-table">
          <thead>
            <tr>
              <th scope="col">{t("What-if, assumptions, item")}</th>
              <th scope="col">{t("What-if, assumptions, value")}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r, i) => (
              <tr key={i} className="align-top" data-testid="whatif-assumption">
                <th scope="row" className="w-2/5 pr-3 font-normal text-mute">
                  {r.label}
                </th>
                <td>
                  <span data-testid="whatif-assumption-value">{r.unit ? `${r.value} ${r.unit}` : r.value}</span>
                  {r.source && <span className="block text-mute">{r.source}</span>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <button type="button" className={button()} onClick={() => void copy()} data-testid="whatif-assumptions-copy">
          {t("What-if, assumptions, copy")}
        </button>
        <p aria-live="polite" data-testid="whatif-assumptions-copied">
          {copied ? t("What-if, assumptions, copied") : ""}
        </p>
      </div>
    </details>
  );
}
