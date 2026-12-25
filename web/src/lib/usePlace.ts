import { useTranslation } from "react-i18next";
import { useBundle } from "@/data/hooks";
import type { Unit } from "@/data/types";

/** An area's served name in the page language (it carries the area word); empty where the bundle names none. The one lookup of an area's name for a place. */
export function useAreaName(): (area: string) => string {
  const { i18n } = useTranslation();
  const areaNames = useBundle().data?.areaNames;
  const lang = i18n.language === "ja" ? "ja" : "en";
  return (area) => areaNames?.[area]?.[lang] ?? "";
}

/**
 * Where a station is, in the page language: the served area name and the municipality, through the row "Search, result, place".
 * The register key is never part of it. The map search's results and the map's keyboard step both say the place this way.
 */
export function usePlace(): (u: Unit) => string {
  const { t, i18n } = useTranslation("workbench-controls");
  const areaName = useAreaName();
  return (u) => {
    const area = areaName(u.area);
    if (!u.municipality) return area;
    return i18n.exists("Search, result, place", { ns: "workbench-controls" })
      ? t("Search, result, place", { area, municipality: u.municipality })
      : area;
  };
}

/**
 * The map's keyboard-step sentence: the station now selected and its place, then `value` where the caller gives one; the cleared row when there is no station.
 * Each row is said only where it is served (no row, no line).
 */
export function useStepSentence(): (u: Unit | undefined, value?: string) => string {
  const { t, i18n } = useTranslation("workbench-controls");
  const place = usePlace();
  const served = (k: string) => i18n.exists(k, { ns: "workbench-controls" });
  return (u, value) => {
    if (!u) return served("Map, step, cleared") ? t("Map, step, cleared") : "";
    const parts = [
      served("Map, step, selected") ? t("Map, step, selected", { name: u.name, place: place(u) }) : "",
      value !== undefined && served("Map, step, headroom") ? t("Map, step, headroom", { value }) : "",
    ];
    return parts.filter(Boolean).join(" ");
  };
}
