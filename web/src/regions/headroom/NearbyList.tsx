import { useTranslation } from "react-i18next";
import { PlaceName } from "@/components/PlaceName";
import type { Lang, Unit } from "@/data/types";
import { nearby } from "@/lib/nearby";
import { nf } from "@/lib/time";
import { MW } from "@/lib/units";

const OF_TOTAL = "Card, nearby, no value, of total";
const ROWS = ["Card, nearby, heading", "Card, nearby, note", "Card, nearby, no value"] as const;

/**
 * The other substations of the municipality, on the same value (docs/product/copy/headroom.md, "Station panel"). The Validator cleared it on four conditions, and it is all or nothing: one
 * fixed order (the register's, never the value's), the municipality as the neighbourhood, the count of the others with no value on this side, and the basis chip on every row.
 * Without its three copy rows, or where a row would have no chip, nothing is drawn.
 */
export function NearbyList({
  units,
  focus,
  values,
  lang,
  onSelect,
}: {
  units: Unit[];
  focus: string;
  values: ArrayLike<number> | undefined;
  lang: Lang;
  onSelect: (key: string) => void;
}) {
  const { t, i18n } = useTranslation("headroom");
  if (!ROWS.every((k) => i18n.exists(k, { ns: "headroom" }))) return null;
  const list = nearby(units, focus, values);
  const municipality = units.find((u) => u.key === focus)?.municipality;
  // Where rows are listed above the line, the line gives the denominator; where it stands alone it already counts every other substation. The row is optional: without it the line stays as it was.
  const ofTotal = !!list && list.rows.length > 0 && i18n.exists(OF_TOTAL, { ns: "headroom" });
  // Where no other substation of the municipality shows a value, the section is the count line alone: no heading, no note, no empty list.
  if (!list || !municipality || (list.rows.length === 0 && list.noValue === 0)) return null;
  return (
    <section data-testid="nearby">
      {list.rows.length > 0 && (
        <>
          <h3 className="text-xs font-medium [overflow-wrap:anywhere] [word-break:keep-all]">
            {t("Card, nearby, heading", { municipality })}
          </h3>
          <p className="text-[11px] text-mute [overflow-wrap:anywhere] [word-break:keep-all]" data-testid="nearby-note">
            {t("Card, nearby, note")}
          </p>
          <ul className="mt-1 divide-y divide-line text-xs">
            {list.rows.map((r) => (
              <li
                key={r.unit.key}
                className="flex min-h-11 flex-wrap items-center justify-between gap-x-2 gap-y-0.5 py-1"
                data-testid="nearby-row"
              >
                <button
                  type="button"
                  className="min-w-[9rem] max-w-full flex-1 whitespace-normal break-words text-left underline-offset-2 hover:underline"
                  onClick={() => onSelect(r.unit.key)}
                >
                  <PlaceName text={r.unit.name} />
                </button>
                <span className="flex shrink-0 items-center gap-2">
                  <span
                    className="rounded-full border border-line bg-surface-2 px-2 py-0.5 text-[11px]"
                    data-testid="nearby-chip"
                  >
                    {t(r.chip === "model estimate" ? "Basis marker, model estimate" : "Basis marker, published flow")}
                  </span>
                  <span className="tabular-nums">
                    {nf(r.value, lang, 1, true)} <span className="text-mute">{MW}</span>
                  </span>
                </span>
              </li>
            ))}
          </ul>
        </>
      )}
      {list.noValue > 0 && (
        <p
          className="mt-1 text-balance text-[11px] text-mute [overflow-wrap:anywhere] [word-break:keep-all]"
          data-testid="nearby-no-value"
        >
          {t(ofTotal ? OF_TOTAL : "Card, nearby, no value", {
            n: list.noValue,
            count: list.noValue,
            total: list.rows.length + list.noValue,
            municipality,
          })}
        </p>
      )}
    </section>
  );
}
