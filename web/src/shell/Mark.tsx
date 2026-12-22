import { Zap } from "lucide-react";

/** The product's name as the top bar shows it; the browser tab ends with it too (documentTitle.ts). */
export const PRODUCT_MARK = "PGDT";

/** The product mark: the accent tile and the name; the name is read by assistive technology only on a phone. */
export function Mark() {
  return (
    <span className="flex shrink-0 items-center gap-2" data-testid="top-mark">
      <span
        className="flex h-[22px] w-[22px] items-center justify-center rounded-[5px] bg-accent text-accent-ink"
        aria-hidden="true"
      >
        <Zap className="h-3.5 w-3.5" />
      </span>
      <span className="text-sm font-semibold max-sm:sr-only">{PRODUCT_MARK}</span>
    </span>
  );
}
