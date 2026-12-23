import { useSyncExternalStore, type ReactNode } from "react";
import { sessionExpired, subscribeExpired } from "@/auth/session";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router-dom";
import { langFromSearch } from "@/i18n";
import { ControlTopBar, useStatusBar, useRailItems, useRailMore } from "./ControlChrome";
import { ControlFrame } from "./ControlFrame";
import { Rail } from "./Rail";
import { useShellTheme } from "./theme";

/**
 * A page that is not a map, inside the Control frame: the same top bar, rail and status bar as the map pages, and the page's own content in the main place, scrolling there. It is how
 * Overview, Data and Documentation sit in the one shell.
 */
export function ControlPage({ title, children }: { title: string; children: ReactNode }) {
  const { t } = useTranslation("shell");
  const { search } = useLocation();
  const lang = langFromSearch(search);
  const [theme] = useShellTheme();
  const items = useRailItems();
  const more = useRailMore();
  const qs = new URLSearchParams({ lang }).toString();
  const statusBar = useStatusBar(qs);
  // Once the session has ended its pages are unmounted: the top bar keeps the notice and "Sign in again", and nothing of the session stays behind it.
  const ended = useSyncExternalStore(subscribeExpired, sessionExpired);
  return (
    <ControlFrame
      theme={theme}
      topBar={<ControlTopBar title={title} />}
      rail={<Rail items={items} label={t("Shell, navigation, label")} search={qs} more={more} />}
      main={
        !ended && (
          <div
            className="flex h-full min-h-0 min-w-0 flex-col overflow-auto print:block print:overflow-visible"
            data-testid="control-page"
          >
            {children}
          </div>
        )
      }
      statusBar={statusBar}
    />
  );
}
