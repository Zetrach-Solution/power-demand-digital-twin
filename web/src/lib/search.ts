import type { Unit } from "@/data/types";

// Lookup over the bundle's own fields: substation name, register key and municipality. This is matching, not computation: nothing here reads a value,
// and the results are ordered by how well the text matches, then by name, never by any figure.

const norm = (s: string) => s.normalize("NFKC").toLocaleLowerCase().trim();

/** 0 is the best match. Exact, then the start of a field, then the start of a word in it, then anywhere in it. */
function quality(field: string | null, q: string): number | null {
  if (!field) return null;
  const f = norm(field);
  if (f === q) return 0;
  if (f.startsWith(q)) return 1;
  if (f.split(/[\s/_\-,.]+/).some((w) => w.startsWith(q))) return 2;
  return f.includes(q) ? 3 : null;
}

export interface SearchHit {
  index: number;
  unit: Unit;
}

export function searchUnits(units: Unit[], text: string, limit = 8): SearchHit[] {
  const q = norm(text);
  if (q === "") return [];
  const hits: { index: number; unit: Unit; q: number }[] = [];
  units.forEach((unit, index) => {
    const qs = [unit.name, unit.key, unit.municipality]
      .map((f) => quality(f, q))
      .filter((x): x is number => x !== null);
    if (qs.length) hits.push({ index, unit, q: Math.min(...qs) });
  });
  hits.sort((a, b) => a.q - b.q || a.unit.name.localeCompare(b.unit.name) || a.unit.key.localeCompare(b.unit.key));
  return hits.slice(0, limit).map(({ index, unit }) => ({ index, unit }));
}

/** A municipality the text names: its name as the register writes it, and the units in it. */
export interface MunicipalityHit {
  name: string;
  units: Unit[];
}

/** The municipalities whose name is the text or starts with it (a whole-word lookup, not a fuzzy one), at most `limit`, in name order. */
export function searchMunicipalities(units: Unit[], text: string, limit = 3): MunicipalityHit[] {
  const q = norm(text);
  if (q === "") return [];
  const by = new Map<string, Unit[]>();
  for (const u of units) {
    if (!u.municipality) continue;
    const quality0 = quality(u.municipality, q);
    if (quality0 === null || quality0 > 1) continue;
    by.set(u.municipality, [...(by.get(u.municipality) ?? []), u]);
  }
  return [...by.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .slice(0, limit)
    .map(([name, us]) => ({ name, units: us }));
}

/** One rendered result of the search list, a municipality or a station, with a suffix for its element id that stays put while the list does. */
export type SearchOption =
  { kind: "municipality"; id: string; municipality: MunicipalityHit } | { kind: "station"; id: string; hit: SearchHit };

/** The options in the order the list draws them: municipalities, then stations. The arrows and Enter move over this one list (the APG combobox). */
export function searchOptions(towns: MunicipalityHit[], hits: SearchHit[]): SearchOption[] {
  return [
    ...towns.map((municipality, k): SearchOption => ({ kind: "municipality", id: `m${k}`, municipality })),
    ...hits.map((hit, k): SearchOption => ({ kind: "station", id: `s${k}`, hit })),
  ];
}

/** The active index after a navigation key, clamped to a list of `count` options; null for any other key. An empty list stays at 0. */
export function nextActive(key: string, active: number, count: number): number | null {
  const last = Math.max(count - 1, 0);
  if (key === "ArrowDown") return Math.min(active + 1, last);
  if (key === "ArrowUp") return Math.max(active - 1, 0);
  if (key === "Home") return 0;
  if (key === "End") return last;
  return null;
}
