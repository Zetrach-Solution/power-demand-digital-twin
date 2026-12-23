import {
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
  type CSSProperties,
  type ReactNode,
} from "react";
import { sessionExpired, subscribeExpired } from "@/auth/session";
import { useTranslation } from "react-i18next";
import { useLocation } from "react-router-dom";
import { langFromSearch } from "@/i18n";
import { useGrid } from "@/state/store";
import { PhoneTimeRow } from "@/regions/PhoneTimeRow";
import { TimeInSheet } from "@/regions/timeInSheet";
import { useBand, useShortWindow } from "./band";
import { ControlFrame } from "./ControlFrame";
import { DetailsButton } from "./DetailsButton";
import { ControlTopBar, useStatusBar, useRailItems, useRailMore } from "./ControlChrome";
import { StatusClaim } from "./StatusBar";
import { InspectorDock } from "./InspectorDock";
import { Rail } from "./Rail";
import { MapNotesTarget } from "./MapNotes";
import { ToolbarContext } from "./ToolbarSlot";
import { useShellTheme } from "./theme";

/**
 * A map page inside the Control frame (docs/design/spec-shell-control.md): top bar, rail, status bar, and between them the map beside the inspector dock. The net-flow page's function
 * controls are under Display in the map toolbar (section 5; #349, slice 3), and the headroom page's at the head of its inspector's Data tab; the time panel, where a page has one, stays
 * under the map.
 */
export function ControlCanvas({
  map,
  inspector,
  time,
  scopeBar,
  toolbar,
  sheetControls,
  sheetScreen,
  sheetKpi,
  selected,
  selectionKey,
  onClose,
  title = "Navigation, net-flow analysis",
  page = "net",
}: {
  map: ReactNode;
  /** The inspector frame (src/inspector/InspectorFrame.tsx): the header and the body, the selection's sections on the net-flow page and the tabs on the headroom page. */
  inspector: ReactNode;
  /** What the map draws, over its top left: the layer switch and the map's own controls. Empty, the bar is not drawn. */
  toolbar?: ReactNode;
  /** What the phone's sheet carries of the toolbar (a phone has none): the page's own map control, a ghost text button at the head of the sheet's controls. */
  sheetControls?: ReactNode;
  /** What the phone's sheet carries in its head, under the scope head and over the time row: once a screen is set, its one row (the tag, which opens the conditions) in the flow, so the tag is never in a menu and is seen at the peek. */
  sheetScreen?: ReactNode;
  /** The KPI row at the head of the phone's sheet: the page's strip in its compact form. */
  sheetKpi?: ReactNode;
  /** The scope bar's content; absent, the bar is closed. */
  scopeBar?: ReactNode;
  time?: ReactNode;
  selected: boolean;
  /** What is selected, so that a tap which changed it is told from a tap on empty map. */
  selectionKey?: string | null;
  onClose: () => void;
  /** The page's name in the top bar: a copy key of the workbench namespace. */
  title?: string;
  /** Which page this is: the dock keeps a size for each. */
  page?: "net" | "headroom";
}) {
  const { t } = useTranslation("shell");
  const band = useBand();
  const phone = band === "phone";
  // In a short window the time panel is its one row (play, the thin year chart and the hour), so the map keeps its 240 px.
  const short = useShortWindow();
  const { t: tw } = useTranslation("workbench");
  const { search } = useLocation();
  const lang = langFromSearch(search);
  const [theme] = useShellTheme();
  const qs = new URLSearchParams({ lang }).toString();
  const statusBar = useStatusBar(qs);
  const items = useRailItems();
  const more = useRailMore();
  // The tablet's drawer opens on a selection or by the Details panel button, and closes only by Escape, its close control or a tap on the map: a change of scope or filter, which can clear
  // the selection, leaves it open on the new scope. The phone's sheet returns to its peek on such a change.
  // (State adjusted while rendering, when the selection changes.)
  const [drawer, setDrawer] = useState(selected);
  const [lastSelection, setLastSelection] = useState({ selected, selectionKey });
  if (lastSelection.selected !== selected || lastSelection.selectionKey !== selectionKey) {
    setLastSelection({ selected, selectionKey });
    if (selected) setDrawer(true);
  }
  const [notes, setNotes] = useState<HTMLElement | null>(null);
  const slots = useMemo(() => ({ notes, setNotes }), [notes]);
  const peekKey = useGrid((s) => s.areas.join(","));
  const close = () => {
    setDrawer(false);
    onClose();
  };
  // Once the session has ended the map, the inspector, the scope bar and the toolbar are unmounted: the top bar keeps the notice and "Sign in again" (#1665), and nothing of
  // the session stays behind it.
  const ended = useSyncExternalStore(subscribeExpired, sessionExpired);
  // The time panel: its own height, so the map keeps the rest. On a desktop it sits under the map only (the inspector beside it spans the whole height); on a tablet, under the whole canvas.
  // On a desktop of a normal height the time card floats over the map's foot while nothing is selected, and the map takes the whole height between the bars; the first selection opens it as
  // the time dock with the selection's year, docked under the map (#349). In a short window and on a tablet it is a panel of its own.
  const docked = useGrid((s) => s.stations.length > 0);
  const floating = band === "desktop" && !short && !docked;
  const timePanel =
    time && !phone && !floating ? (
      <div
        className={short ? "shrink-0 border-t border-line" : "shrink-0 border-t border-line"}
        data-testid="frame-time"
        data-one-row={short ? "true" : undefined}
      >
        {short ? <PhoneTimeRow compact /> : time}
      </div>
    ) : null;

  return (
    <MapNotesTarget.Provider value={slots}>
      <ToolbarContext.Provider
        value={
          // On a phone there is no toolbar: the layer cells are the sheet's KPI row, and the details are the sheet itself.
          phone || ended ? null : (
            <>
              {toolbar}
              <DetailsButton open={drawer} onClick={() => setDrawer((d) => !d)} />
            </>
          )
        }
      >
        <div className="h-full w-full" data-look="control" data-theme={theme} data-testid="control-canvas">
          <ControlFrame
            theme={theme}
            topBar={<ControlTopBar title={title} map />}
            scopeBar={phone || ended ? undefined : scopeBar}
            rail={<Rail items={items} label={t("Shell, navigation, label")} search={qs} more={more} />}
            main={
              !ended && (
                <div className="flex h-full min-h-0 flex-col">
                  <div className="min-h-0 flex-1">
                    <InspectorDock
                      map={<FloatingTime time={floating ? time : null}>{map}</FloatingTime>}
                      inspector={
                        <div className="flex min-h-0 flex-col sm:h-full">
                          {inspector}
                          {/* Under 1100 the status bar is not drawn: the sheet or the drawer carries the claim once. */}
                          {band !== "desktop" && (
                            <div className="shrink-0 px-3 py-2 text-[11px] text-mute" data-testid="sheet-claim">
                              <StatusClaim />
                            </div>
                          )}
                          {/* The page's own map control sits under the sheet's tab body on a phone: the head is the Designer's order (KPI rows, time row, selection head, tabs) and holds nothing else. */}
                          {phone && sheetControls}
                        </div>
                      }
                      labels={{
                        resize: tw("Inspector, splitter"),
                        collapse: tw("Inspector, collapse"),
                        expand: tw("Inspector, expand"),
                        close: tw("Inspector, close"),
                        sheet: tw("Inspector, sheet"),
                      }}
                      open={drawer}
                      onClose={close}
                      page={page}
                      selectionKey={selectionKey}
                      peekKey={peekKey}
                      mapFooter={band === "desktop" ? timePanel : undefined}
                      sheetHead={
                        phone
                          ? ({ timeOpen, toggleTime }) => (
                              <>
                                {sheetKpi}
                                {sheetScreen}
                                {time && <PhoneTimeRow expanded={timeOpen} onToggle={toggleTime} />}
                                {/* The row above carries play and the hour, so the panel under it leaves out its own (Designer, Zetrach-Solution/power-grid-dt-history#1538 follow-up). */}
                                {timeOpen && <TimeInSheet.Provider value={true}>{time}</TimeInSheet.Provider>}
                              </>
                            )
                          : undefined
                      }
                    />
                  </div>
                  {band === "tablet" && timePanel}
                </div>
              )
            }
            statusBar={statusBar}
          />
        </div>
      </ToolbarContext.Provider>
    </MapNotesTarget.Provider>
  );
}

/**
 * The map's box, with the time card floating over its foot where the page has one: the card is 12 px from the left, right and bottom edges, and the box says how far it reaches
 * (`--map-lift`) so the legend and the credit stand above it (docs/design/spec-one-fact-one-place.md section 3).
 */
function FloatingTime({ time, children }: { time: ReactNode; children: ReactNode }) {
  const card = useRef<HTMLDivElement>(null);
  const [lift, setLift] = useState(0);
  useLayoutEffect(() => {
    const el = card.current;
    if (!el) {
      setLift(0);
      return;
    }
    const measure = () => setLift(el.offsetHeight + 12);
    measure();
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, [time]);
  return (
    <div
      className="relative h-full w-full"
      style={{ "--map-lift": `${lift}px`, "--map-credit-lift": lift ? `${lift + 8}px` : "0px" } as CSSProperties}
    >
      {children}
      {time && (
        <div
          ref={card}
          className="absolute inset-x-3 bottom-3 z-20 overflow-hidden rounded-card border border-line bg-surface/95 shadow-float"
          data-testid="frame-time"
          data-floating=""
        >
          {time}
        </div>
      )}
    </div>
  );
}
