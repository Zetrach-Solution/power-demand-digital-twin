import { useTranslation } from "react-i18next";
import type { Lang } from "@/data/types";
import { useGrid } from "@/state/store";
import { hourParts } from "./time";

/** The time the map shows. Only the hour is built; the time window never enters it, because the map does not depend on the window. */
export type TimeMode = "hour";

/**
 * What the time state says, from one place: the mode and the time as the cursor bar writes it. The time is written in one place on the page, the time card; nothing else on the page
 * repeats it (docs/design/spec-one-fact-one-place.md section 1).
 */
export function useTimeLabel(): { mode: TimeMode; value: string } {
  const { i18n } = useTranslation("workbench-controls");
  const lang = i18n.language as Lang;
  const cursor = useGrid((s) => s.cursor);
  // No time is written until the bundle has named the year its hours count from.
  const known = useGrid((s) => s.year !== null);
  if (!known) return { mode: "hour", value: "" };
  const { date, hh } = hourParts(cursor, lang);
  return { mode: "hour", value: `${date} ${hh}:00` };
}
