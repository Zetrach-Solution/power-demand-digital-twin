import { ghostButton } from "@/lib/controlStyles";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { gridData } from "@/data";
import { useBundle, useServesDefaultYear } from "@/data/hooks";
import type { Lang, SeriesExportScope } from "@/data/types";
import { downloadCsv } from "@/lib/export";
import { exportFailure, type ExportFailure } from "@/lib/exportFailure";

const NS = "workbench-controls";
type State = { phase: "idle" } | { phase: "preparing" } | { phase: "failed"; failure: ExportFailure };

/**
 * The estimated hourly series of one substation or one area, as one file the data side makes (GET /v1/export/series). One button, one content line, and a state line for
 * what is happening or why there is no file. Every word is a PM row and a row that is not served is not drawn: with no button row the component draws nothing, and a state
 * with no row is left blank rather than worded here. "Not available" is a state, not an error, so it carries no alert colour; a failure offers one retry and names no station.
 */
export function SeriesDownload({ scope }: { scope: SeriesExportScope }) {
  const { t, i18n } = useTranslation(NS);
  const lang = i18n.language as Lang;
  const asOf = useBundle().data?.opening.asOf;
  const servesDefault = useServesDefaultYear();
  const [state, setState] = useState<State>({ phase: "idle" });
  const buttonKey: string =
    scope.scope === "station" ? "Series download, button, substation" : "Series download, button, area";
  // GET /v1/export/series takes no `fy` and answers the default year only: on another year there is no button, so no file of one year goes out under another's name.
  if (!i18n.exists(buttonKey, { ns: NS }) || !servesDefault) return null;
  const target = scope.scope === "station" ? scope.key : scope.area;
  const preparing = state.phase === "preparing";

  const run = async () => {
    setState({ phase: "preparing" });
    try {
      const text = await gridData.getSeriesExport(scope, lang);
      // The name carries the scope and the build date, and no run id or version; a register key's slash is not a file-name character.
      downloadCsv(`series_${target.replace(/[^A-Za-z0-9_-]+/g, "_")}${asOf ? `_${asOf}` : ""}.csv`, text);
      setState({ phase: "idle" });
    } catch (e) {
      setState({ phase: "failed", failure: exportFailure(e) });
    }
  };

  const line = (key: string, vars: Record<string, unknown> = {}) =>
    i18n.exists(key, { ns: NS }) ? t(key, vars) : null;
  let message: string | null = null;
  if (state.phase === "preparing") message = line("Series download, preparing");
  if (state.phase === "failed") {
    const f = state.failure;
    // A limit the route did not name cannot fill the too-large row, so that case is told as a failure.
    if (f.kind === "not-available") message = line("Series download, not available");
    else if (f.kind === "too-large" && f.limit !== undefined)
      message = line("Series download, too large", { limit: f.limit });
    else message = line("Series download, failed");
    // A 404 means no file will come, so the line is the failure's and there is no retry below.
  }
  const canRetry =
    state.phase === "failed" &&
    (state.failure.kind === "failed" || (state.failure.kind === "too-large" && state.failure.limit === undefined)) &&
    i18n.exists("Series download, retry", { ns: NS });

  return (
    <div className="space-y-1" data-testid={`series-download-${scope.scope}`}>
      <button className={ghostButton} onClick={() => void run()} disabled={preparing} data-testid="series-download">
        {t(buttonKey)}
      </button>
      {i18n.exists("Series download, hint", { ns: NS }) && (
        <p className="text-xs text-mute" data-testid="series-download-hint">
          {t("Series download, hint")}
        </p>
      )}
      <div role="status" aria-live="polite" className="text-xs" data-testid="series-download-state">
        {message}
        {canRetry && (
          <button
            className="ml-2 inline-flex min-h-11 items-center px-2 text-accent underline"
            onClick={() => void run()}
            data-testid="series-download-retry"
          >
            {t("Series download, retry")}
          </button>
        )}
      </div>
    </div>
  );
}
