// Layer: web (presentation). Single source: the copy rows "Data, tab, download" (workbench) and `Shell, navigation, register` (shell); the routes are App.tsx's.
import { useTranslation } from "react-i18next";
import { useLocation, useMatch } from "react-router-dom";
import { langFromSearch } from "@/i18n";
import { RouteTabs, type RouteTab } from "@/shell/RouteTabs";

/** Which of the Data section's two tabs are drawn: Download needs its tab row and the page's own rows; Register needs its tab row. */
export function useDataTabs(): { download: boolean; register: boolean } {
  const { i18n } = useTranslation("workbench");
  const lang = i18n.language;
  const served = (key: string, ns: string) => i18n.getResource(lang, ns, key) !== undefined;
  return {
    download: served("Data, tab, download", "workbench") && served("Datasets, count", "workbench"),
    register: served("Shell, navigation, register", "shell"),
  };
}

const PANEL = "data-panel";

/** The attributes of the page body under the Data tabs: the tab panel, named by its tab (each page draws its own body, so each spreads these on it). */
export const dataPanel = (tab: "download" | "register") =>
  ({ id: PANEL, role: "tabpanel", "aria-labelledby": `data-tab-${tab}` }) as const;

/**
 * The Data section's tabs: Download (/data, the published datasets) and Register (/data/stations, the station grid). Each is a route, so a link opens on its tab, and the grid is
 * always one press away from the datasets. Only a tab whose rows are served is drawn; the language is carried over, the page's own filters are not.
 */
export function DataTabs() {
  const { t } = useTranslation("workbench");
  const { search } = useLocation();
  const tabs = useDataTabs();
  const onDownload = useMatch("/data") !== null;
  if (!tabs.download && !tabs.register) return null;
  const keep = new URLSearchParams({ lang: langFromSearch(search) }).toString();
  const tab = (pathname: string, label: string, id: string, selected: boolean): RouteTab => ({
    id: `data-tab-${id}`,
    label,
    to: { pathname, search: keep },
    selected,
    testId: `data-tab-${id}`,
  });
  return (
    <RouteTabs
      tabs={[
        ...(tabs.download ? [tab("/data", t("Data, tab, download"), "download", onDownload)] : []),
        ...(tabs.register
          ? [tab("/data/stations", t("Shell, navigation, register", { ns: "shell" }), "register", !onDownload)]
          : []),
      ]}
      panelId={PANEL}
      testId="data-tabs"
    />
  );
}
