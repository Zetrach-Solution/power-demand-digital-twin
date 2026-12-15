import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { useBundle, useFrame } from "@/data/hooks";
import type { Lang } from "@/data/types";
import { nf } from "@/lib/time";
import { cn } from "@/lib/utils";
import { AreaList } from "@/regions/AreaList";
import { checkBox, listRow } from "@/lib/controlStyles";
import { useBand } from "@/shell/band";
import { useWindowCap } from "@/shell/useWindowCap";
import { useGrid } from "@/state/store";

/** The net-flow map's own tools: the area filter, the layers and the colour scale. Controls only; results sit in the details panel and the time dock. */
export function FunctionRegion() {
  const { t, i18n } = useTranslation("workbench-controls");
  const { t: tg } = useTranslation("grid-web");
  const lang = i18n.language as Lang;
  const bundle = useBundle();
  const { layers, cursor, setLayer } = useGrid();
  const hourFrame = useFrame(cursor);
  return (
    <div className="flex flex-col gap-4 p-3" data-testid="function-region">
      <section>
        <h2 className="mb-1 text-xs font-medium">{t("Areas, heading")}</h2>
        <AreaList />
      </section>
      <section>
        <h2 className="mb-1 text-xs font-medium">{t("Layers, heading")}</h2>
        <label className={listRow}>
          <input
            type="checkbox"
            className={checkBox}
            checked={layers.serviceAreas}
            onChange={() => setLayer("serviceAreas", !layers.serviceAreas)}
            data-testid="layer-service-areas"
          />
          {t("Layer, service areas")}
        </label>
        <label className={listRow}>
          <input
            type="checkbox"
            className={checkBox}
            checked={layers.legendFollowsHour}
            onChange={() => setLayer("legendFollowsHour", !layers.legendFollowsHour)}
            data-testid="layer-legend-follow"
          />
          {tg("Legend, follows the hour, toggle")}
        </label>
        <p className="text-[11px] text-mute" data-testid="legend-scale-note">
          {layers.legendFollowsHour
            ? tg("Legend, follows the hour, note", { scale: nf(hourFrame.data?.cap ?? 0, lang) })
            : tg("Legend, fixed scale", {
                period: t("Period, FY2024"),
                scale: nf(bundle.data?.legendScale ?? 0, lang),
              })}
        </p>
      </section>
    </div>
  );
}

/**
 * Display in the map toolbar (#349, slice 3; the Designer's proposal, section 3): a button that opens the map's own tools (`FunctionRegion`) under it, so the details panel holds the selection
 * only. It is reached by the keyboard as every toolbar control is: Tab to the button, Enter or Space opens it and moves the focus into it, Tab walks the area filter, the layers and the scale,
 * and Escape closes it and returns the focus to the button; a press outside closes it too. On a phone, where there is no toolbar, the button heads the sheet's controls and the tools open
 * as a sheet over the bottom of the screen.
 */
export function DisplayControl() {
  const { t, i18n } = useTranslation("workbench-controls");
  const phone = useBand() === "phone";
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement | null>(null);
  const id = useId();
  // The panel's height is capped at its room, so its bottom stays in view; the phone's sheet keeps its own 70% cap.
  const [capRef, cap] = useWindowCap(open && !phone);
  useEffect(() => {
    if (!open) return;
    panel.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // Escape closes this panel only: the time dock's window and the drawer stay as they are.
      e.stopPropagation();
      setOpen(false);
      button.current?.focus();
    };
    const onDown = (e: PointerEvent) => {
      if (!root.current?.contains(e.target as Node)) setOpen(false);
    };
    window.addEventListener("keydown", onKey, true);
    window.addEventListener("pointerdown", onDown, true);
    return () => {
      window.removeEventListener("keydown", onKey, true);
      window.removeEventListener("pointerdown", onDown, true);
    };
  }, [open]);
  if (!i18n.exists("Region, display", { ns: "workbench-controls" })) return null;
  const name = t("Region, display");
  return (
    <div ref={root} className={phone ? undefined : "md:relative"} data-testid="display-control">
      <button
        ref={button}
        type="button"
        className="inline-flex min-h-11 items-center rounded-ctl border border-transparent px-2 text-sm text-mute hover:text-ink focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent desk:min-h-8"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen((o) => !o)}
        data-testid="display-button"
      >
        {name}
      </button>
      {open && (
        <div
          ref={(el) => {
            panel.current = el;
            capRef(el);
          }}
          id={id}
          role="dialog"
          aria-label={name}
          tabIndex={-1}
          className={cn(
            "z-30 overflow-y-auto border border-line bg-surface text-sm shadow-float outline-hidden",
            phone
              ? "fixed inset-x-0 bottom-0 max-h-[70vh] rounded-t-ctl"
              : "absolute left-0 top-full mt-1 w-[380px] max-w-[calc(100vw-1.5rem)] rounded-ctl",
          )}
          style={cap === null ? undefined : { maxHeight: cap }}
          data-testid="display-panel"
          data-sheet={phone ? "true" : "false"}
        >
          <FunctionRegion />
        </div>
      )}
    </div>
  );
}
