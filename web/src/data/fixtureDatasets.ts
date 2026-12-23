// Layer: data (a test double). Single source: the fixture's own units and series (src/data/fixture.ts).
// The dataset catalogue and its files as the data side serves them (GET /v1/datasets, GET /v1/export/dataset), for the page's own tests and the development build.
// The real rows come from dbt's manifest (dbt/models/published/*.yml) through the API; the page holds no dataset list, so these stand-ins are the fixture's only. Every
// count, period and size here is counted from the file the fixture makes, as the data side counts it. A Parquet file is a stand-in of fixed bytes: the page saves a file as it is
// and never reads one.
import type { Dataset, DatasetCatalogue, DatasetFile, DatasetFormat, Unit, Year } from "./types";

const BUILT = "2026-10-20";
// The fixture's FY2024 (fixture.ts FIXTURE_YEAR); its hours are counted from its days, first to last inclusive.
const FY = { start: "2024-04-01", end: "2025-03-31", fiscalYear: 2024 };
const FIRST = Date.parse(`${FY.start}T00:00:00Z`);
const HOURS = (Date.parse(`${FY.end}T00:00:00Z`) - FIRST) / 3600_000 + 24;
const KEY = { name: "station_key", description: "The substation's register key.", type: "text", unit: null };

interface Definition {
  id: string;
  group: Dataset["group"];
  copy: string;
  description: string;
  unit: string | null;
  grain: Dataset["grain"];
  columns: Dataset["columns"];
  /** The file's data lines (no header) and the substations they hold. */
  lines: () => { body: string[]; keys: Set<string> };
  period: Dataset["period"];
}

const enc = new TextEncoder();
const bom = String.fromCharCode(0xfeff);
const cell = (v: string) => (/[",\n]/.test(v) ? `"${v.replace(/"/g, '""')}"` : v);

/**
 * A stand-in for the file's sha256: 64 hex digits from its length and every 251st byte (FNV-1a, four seeds). The page shows no hash; the stand-in only has to differ between files
 * and from the identifier guard's zeros.
 */
function digest(bytes: Uint8Array): string {
  return [0x811c9dc5, 0x01000193, 0x1b873593, 0x85ebca6b]
    .map((seed) => {
      let h = (seed ^ bytes.length) >>> 0;
      for (let i = 0; i < bytes.length; i += 251) h = Math.imul(h ^ bytes[i]!, 0x01000193) >>> 0;
      const g = Math.imul(h ^ 0x9e3779b9, 0x85ebca6b) >>> 0;
      return h.toString(16).padStart(8, "0") + g.toString(16).padStart(8, "0");
    })
    .join("");
}

/** Each hour's start in Japan time, as the data side writes it. */
const HOUR_JST = Array.from(
  { length: HOURS },
  (_, h) => `${new Date(FIRST + h * 3600_000).toISOString().slice(0, 19)}+09:00`,
);

export function fixtureDatasets(
  units: Unit[],
  years: Year[],
  headroom: (u: Unit, i: number) => { kind: string; value: number }[],
) {
  const hourly = (id: string, copy: string, column: string, pick: (y: Year) => Float32Array): Definition => ({
    id,
    group: "estimate",
    copy,
    description: `The fixture's ${column}, every substation, every hour.`,
    unit: "MW",
    grain: "station_hour",
    columns: [
      KEY,
      {
        name: "hour_jst",
        description: "The start of the hour, in Japan time.",
        type: "timestamp with time zone",
        unit: null,
      },
      { name: column, description: "The value in the hour, in MW.", type: "real", unit: "MW" },
    ],
    // Every register substation for every hour; empty where a substation has no series, as the data side writes it.
    lines: () => {
      const body: string[] = [];
      units.forEach((u, i) => {
        const values = pick(years[i]!);
        const key = cell(u.key);
        for (let h = 0; h < HOURS; h++)
          body.push(`${key},${HOUR_JST[h]},${u.hasSeries ? Math.round((values[h] ?? 0) * 1e4) / 1e4 : ""}`);
      });
      return { body, keys: new Set(units.map((u) => u.key)) };
    },
    period: FY,
  });
  const definitions: Definition[] = [
    hourly("estimated_net_flow", "workbench.Dataset, estimated net flow", "estimated_net_mw", (y) => y.net),
    hourly("estimated_pv", "workbench.Dataset, estimated PV", "estimated_pv_mw", (y) => y.pv),
    hourly(
      "estimated_total_demand",
      "workbench.Dataset, estimated total demand",
      "estimated_total_demand_mw",
      (y) => y.gross,
    ),
    {
      id: "indicative_headroom",
      group: "estimate",
      copy: "workbench.Dataset, indicative headroom",
      description: "The fixture's indicative headroom, both sides.",
      unit: "MW",
      grain: "station_year",
      columns: [
        KEY,
        { name: "kind", description: "Which side the row is.", type: "text", unit: null },
        { name: "reached90_mw", description: "The indicative headroom in MW.", type: "real", unit: "MW" },
      ],
      lines: () => {
        const rows = units.flatMap((u, i) => headroom(u, i).map((h) => [u.key, h.kind, String(h.value)]));
        return { body: rows.map((r) => r.map(cell).join(",")), keys: new Set(rows.map((r) => r[0]!)) };
      },
      period: { fiscalYear: 2024 },
    },
    {
      id: "station_register",
      group: "register_grid",
      copy: "workbench.Dataset, station register",
      description: "The fixture's register: one row per substation.",
      unit: null,
      grain: "station",
      columns: [
        KEY,
        { name: "station_name", description: "The substation's name.", type: "text", unit: null },
        { name: "area", description: "The utility area.", type: "text", unit: null },
        { name: "municipality", description: "The municipality.", type: "text", unit: null },
      ],
      lines: () => ({
        body: units.map((u) => [u.key, u.name, u.area, u.municipality ?? ""].map(cell).join(",")),
        keys: new Set(units.map((u) => u.key)),
      }),
      period: { asOf: BUILT },
    },
  ];
  interface Made {
    bytes: Record<DatasetFormat, Uint8Array<ArrayBuffer>>;
    sha: Record<DatasetFormat, string>;
    rows: number;
    stations: number;
    areas: number;
  }
  const made = new Map<string, Made>();
  const files = (d: Definition): Made => {
    const got = made.get(d.id);
    if (got) return got;
    const { body, keys } = d.lines();
    const head = d.columns.map((c) => c.name).join(",");
    const csv = enc.encode(`${bom}# dataset: ${d.id}\n# built: ${BUILT}\n${head}\n${body.join("\n")}\n`);
    const parquet = enc.encode(`PAR1 fixture stand-in for ${d.id}, ${body.length} rows PAR1`);
    const file: Made = {
      bytes: { csv, parquet },
      sha: { csv: digest(csv), parquet: digest(parquet) },
      rows: body.length,
      stations: keys.size,
      areas: new Set(units.filter((u) => keys.has(u.key)).map((u) => u.area)).size,
    };
    made.set(d.id, file);
    return file;
  };
  const media: Record<DatasetFormat, string> = {
    parquet: "application/vnd.apache.parquet",
    csv: "text/csv; charset=utf-8",
  };
  const catalogue = (): DatasetCatalogue => ({
    builtOn: BUILT,
    datasets: definitions.map((d) => {
      const f = files(d);
      return {
        id: d.id,
        group: d.group,
        copy: d.copy,
        description: d.description,
        unit: d.unit,
        grain: d.grain,
        period: d.period,
        areas: f.areas,
        stations: f.stations,
        columns: d.columns,
        files: (["parquet", "csv"] as const).map((format) => ({
          format,
          media: media[format],
          packaging: "file" as const,
          bytes: f.bytes[format].byteLength,
          rows: f.rows,
          sha256: f.sha[format],
          href: `/v1/export/dataset?dataset=${d.id}&format=${format}`,
        })),
      };
    }),
  });
  const file = (id: string, format: DatasetFormat): DatasetFile | null => {
    const d = definitions.find((x) => x.id === id);
    if (!d) return null;
    return {
      blob: new Blob([files(d).bytes[format]], { type: media[format] }),
      filename: `pgdt_${id}_${BUILT}.${format}`,
    };
  };
  return { catalogue, file };
}
