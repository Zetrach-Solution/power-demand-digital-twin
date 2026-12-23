import { Info, X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router-dom";
import { returnFocusTo } from "@/lib/returnFocus";
import { useModal } from "@/lib/useModal";
import { AboutPage } from "@/pages/AboutPage";
import { useDocsTabs } from "@/pages/docsTabs";
import { useBand } from "./band";

/**
 * The top bar's info button (docs/design/spec-shell-control.md section 3): the existing About content, as a popover under the button on a tablet and a desktop and as a sheet over the lower part
 * of the screen on a phone. Its foot is a link to the Documentation, named by the rail's own row. No row for the button's name, no button.
 * The panel is a dialog (the WAI-ARIA APG Dialog pattern, made responsive; WCAG 2.2 SC 2.4.3 and 4.1.2), as the Data page's station drawer is: on a phone the sheet is modal (`useModal` makes the
 * page behind inert, wraps Tab, focuses Close and closes on Escape); at tablet and desktop this component's own effect focuses Close on open and closes on Escape. Close and Escape give the focus
 * back to the info button; a press outside closes the panel and leaves the focus where the pointer put it.
 */
export function InfoButton({ search }: { search: string }) {
  const { t, i18n } = useTranslation("workbench");
  const { sources, validation } = useDocsTabs();
  const phone = useBand() === "phone";
  const [open, setOpen] = useState(false);
  const wrap = useRef<HTMLSpanElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const [root, setRoot] = useState<HTMLDivElement | null>(null);
  const id = useId();
  const close = useModal(phone ? root : null, () => {
    setOpen(false);
    returnFocusTo(button.current, null)?.focus();
  });
  useEffect(() => {
    if (!open) return;
    const down = (e: PointerEvent) => {
      if (wrap.current && !wrap.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("pointerdown", down);
    return () => document.removeEventListener("pointerdown", down);
  }, [open]);
  useEffect(() => {
    if (phone || !root) return;
    closeButton.current?.focus();
    const key = (e: KeyboardEvent) => {
      if (e.key === "Escape") close();
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [phone, root, close]);
  if (!i18n.exists("Top bar, info, name", { ns: "workbench" })) return null;
  const name = t("Top bar, info, name");
  return (
    <span ref={wrap} className="relative flex" data-testid="info">
      <button
        ref={button}
        type="button"
        className="inline-flex min-h-11 min-w-11 items-center justify-center desk:min-h-10 text-mute hover:text-ink focus-visible:outline focus-visible:outline-2"
        aria-label={name}
        title={name}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-haspopup="dialog"
        onClick={() => setOpen((v) => !v)}
        data-testid="info-button"
      >
        <Info className="h-[18px] w-[18px]" aria-hidden="true" />
      </button>
      {open && (
        <div
          id={id}
          ref={setRoot}
          role="dialog"
          aria-modal={phone ? "true" : undefined}
          aria-label={name}
          className={
            phone
              ? "fixed inset-x-0 bottom-0 z-50 flex max-h-[75vh] flex-col rounded-t-lg border-t border-line bg-surface shadow-lg"
              : "absolute right-0 top-full z-50 mt-1 flex max-h-[70vh] w-[440px] flex-col rounded-card border border-line bg-surface shadow-float"
          }
          data-testid="info-popover"
          data-mode={phone ? "sheet" : "popover"}
        >
          <div className="flex shrink-0 items-center justify-end">
            <button
              ref={closeButton}
              type="button"
              className="inline-flex min-h-11 min-w-11 items-center justify-center text-mute hover:text-ink focus-visible:outline focus-visible:outline-2"
              aria-label={t("Top bar, info, close")}
              onClick={close}
              data-testid="info-close"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
          {/* Focusable, so a keyboard scrolls the About text where it has no link to stop on (axe's scrollable-region-focusable). */}
          <div className="min-h-0 flex-1 overflow-auto focus-visible:outline focus-visible:outline-2" tabIndex={0}>
            <AboutPage sourcesTab={sources} validationTab={validation} />
          </div>
          <div className="shrink-0 border-t border-line px-4 py-2 text-sm">
            <Link
              className="font-medium underline underline-offset-2"
              to={{ pathname: "/docs", search }}
              onClick={() => setOpen(false)}
            >
              {t("Rail, docs")}
            </Link>
          </div>
        </div>
      )}
    </span>
  );
}
