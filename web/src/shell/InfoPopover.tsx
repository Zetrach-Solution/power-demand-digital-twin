import { Info } from "lucide-react";
import { useEffect, useId, useLayoutEffect, useRef, useState, type ReactNode } from "react";

/**
 * The info button of the laptop frame (docs/design/spec-one-fact-one-place.md, section 1 and acceptance 7a): a small button that opens its explanation in place. It works by hover-free
 * means only: a tap or a click, Enter or Space opens it; Escape or a press outside closes it, and focus returns to the button. `name` is the button's accessible name (a served row);
 * `children` is the explanation, so the text lives where the caller reads its row. `side` is where the panel opens from the button.
 */
export function InfoPopover({
  name,
  children,
  side = "top",
  align = "start",
  testId,
  label,
}: {
  name: string;
  children: ReactNode;
  side?: "top" | "bottom";
  align?: "start" | "end";
  testId?: string;
  /** A text trigger in place of the info icon: the link-styled words of a row, which open the explanation in place. */
  label?: string;
}) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLSpanElement>(null);
  const button = useRef<HTMLButtonElement>(null);
  const panel = useRef<HTMLDivElement>(null);
  const [shift, setShift] = useState(0);
  const id = useId();
  // The panel hangs from its button, so near a screen edge it can reach past it: slide it back inside the 12 px gutters, measured once it is drawn. On a phone it is not hung at all: it
  // stands fixed between the gutters just above the bar of the five places, where no sheet or card can clip it.
  if (!open && shift !== 0) setShift(0);
  useLayoutEffect(() => {
    if (!open) return;
    const r = panel.current?.getBoundingClientRect();
    if (!r) return;
    const gutter = 12;
    const room = document.documentElement.clientWidth;
    const dx = r.left < gutter ? gutter - r.left : r.right > room - gutter ? room - gutter - r.right : 0;
    setShift(dx);
  }, [open]);
  useEffect(() => {
    if (!open) return;
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      setOpen(false);
      button.current?.focus();
    };
    const down = (e: PointerEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("keydown", key);
    document.addEventListener("pointerdown", down);
    return () => {
      document.removeEventListener("keydown", key);
      document.removeEventListener("pointerdown", down);
    };
  }, [open]);
  return (
    <span ref={root} className="relative inline-flex" data-testid={testId}>
      <button
        ref={button}
        type="button"
        className={
          label
            ? "inline-flex min-h-6 items-center text-accent-text underline focus-visible:outline focus-visible:outline-2 max-sm:min-h-11"
            : "inline-flex h-6 w-6 items-center justify-center rounded-ctl text-mute hover:text-ink focus-visible:outline focus-visible:outline-2 max-sm:h-11 max-sm:w-11"
        }
        aria-label={label ? undefined : name}
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        aria-haspopup="dialog"
        onClick={() => setOpen((v) => !v)}
        data-testid={testId ? `${testId}-button` : "info-popover-button"}
      >
        {label ?? <Info className="h-3.5 w-3.5" aria-hidden="true" />}
      </button>
      {open && (
        <div
          id={id}
          ref={panel}
          style={shift ? { transform: `translateX(${shift}px)` } : undefined}
          role="dialog"
          aria-label={name}
          className={`absolute z-40 max-h-[calc(100vh-7rem)] w-[min(22rem,calc(100vw-1.5rem))] max-sm:!fixed max-sm:inset-x-3 max-sm:!bottom-[4.5rem] max-sm:!top-auto max-sm:!mb-0 max-sm:!mt-0 max-sm:max-h-[55vh] max-sm:!w-auto space-y-1 overflow-auto rounded-ctl border border-line bg-surface p-3 text-xs leading-snug text-ink shadow-float ${
            side === "top" ? "bottom-full mb-1" : "top-full mt-1"
          } ${align === "end" ? "right-0" : "left-0"}`}
          data-testid={testId ? `${testId}-popover` : "info-popover-panel"}
        >
          {children}
        </div>
      )}
    </span>
  );
}
