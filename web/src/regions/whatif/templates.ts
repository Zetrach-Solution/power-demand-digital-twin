import type { Headroom } from "@/data/types";
import { queryState } from "@/lib/queryState";
import { partOf, type Modification, type Part } from "./whatIf";

// The What-if templates (#2005): six typical projects a member starts a scenario from, then edits. A template is a list of the spec's own modifications, made
// into the form's parts by `partOf`, the one modification-to-part mechanism a re-opened run uses. No size is typed (CLAUDE.md discipline 5): each is the
// focused substation's served indicative headroom on the side the part bears on, and a side with no value leaves the size empty. A template carries no
// round-trip efficiency, so a store keeps the form's own, the API default.

/** The focused substation's headroom in kW on each side, as a template sizes its parts; a side with no value is absent. */
export interface TemplateKw {
  load?: number;
  reverse?: number;
}

export interface Template {
  id: string;
  /** The copy row the picker names it by. */
  row: string;
  modifications: (station: string, kw: TemplateKw) => Modification[];
}

// A size the template has no value for stays undefined: `partOf` leaves its field empty, for the member to type.
const load = (station: string, size_kw: number | undefined, more: object) =>
  ({ type: "add_load", station_id: station, size_kw, ...more }) as Modification;
const store = (station: string, power_kw: number | undefined, duration_h: number, dispatch: string) =>
  ({ type: "add_storage", station_id: station, power_kw, duration_h, dispatch }) as Modification;
const pv = (station: string, size_kw: number | undefined) =>
  ({ type: "add_pv", station_id: station, size_kw }) as Modification;

export const TEMPLATES: readonly Template[] = [
  {
    id: "data_centre_firm",
    row: "What-if, template, data centre firm",
    modifications: (s, kw) => [load(s, kw.load, { profile: "flat", connection: "firm" })],
  },
  {
    id: "data_centre_flexible",
    row: "What-if, template, data centre flexible",
    modifications: (s, kw) => [load(s, kw.load, { profile: "flat", connection: "flexible" })],
  },
  {
    id: "commercial",
    row: "What-if, template, commercial",
    modifications: (s, kw) => [load(s, kw.load, { profile: "demand" })],
  },
  {
    id: "battery_2h",
    row: "What-if, template, battery 2h",
    modifications: (s, kw) => [store(s, kw.load, 2, "peak_shave")],
  },
  {
    id: "battery_4h",
    row: "What-if, template, battery 4h",
    modifications: (s, kw) => [store(s, kw.load, 4, "peak_shave")],
  },
  { id: "pv", row: "What-if, template, pv", modifications: (s, kw) => [pv(s, kw.reverse)] },
  {
    id: "pv_storage",
    row: "What-if, template, pv storage",
    modifications: (s, kw) => [pv(s, kw.reverse), store(s, kw.reverse, 4, "capture")],
  },
];

/** One side's headroom as a template sizes from it: the value reached in 90 percent of hours, MW to whole kW, only for a settled value. */
export const kwOf = (q: { data: Headroom | null | undefined; isError: boolean }): number | undefined =>
  queryState(q) === "value" && q.data ? Math.floor(q.data.reached90 * 1000) : undefined;

/** The template's parts at the station, through `partOf`. */
export const templateParts = (t: Template, station: string, kw: TemplateKw): Part[] =>
  t.modifications(station, kw).map(partOf);

/** True when a part the template makes at these sizes has its size left empty, for the member to type. */
export const sizeMissing = (t: Template, kw: TemplateKw): boolean =>
  t.modifications("", kw).some((m) => (m.type === "add_storage" ? m.power_kw : m.size_kw) === undefined);
