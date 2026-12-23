// The numeric bounds of the scenario spec's modifications, read from the API description (dt/api/openapi.yaml, components.schemas.ScenarioSpec) into
// src/data/scenarioBounds.json, so the What-if form offers the bounds the API holds and types none. openapi-typescript keeps no bound, hence this step of `gen:api`.
// The API's 422 stays the authority; the form only spares a member a refusal.
//   node scripts/scenario-bounds.mjs            writes the file
//   node scripts/scenario-bounds.mjs --check    fails if the file differs from what the description gives
import { readFileSync, writeFileSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const here = dirname(fileURLToPath(import.meta.url));
const SPEC = resolve(here, "../../dt/api/openapi.yaml");
const OUT = resolve(here, "../src/data/scenarioBounds.json");
const KEYS = ["minimum", "exclusiveMinimum", "maximum", "default"];

export function render() {
  // The schema is the pydantic model's JSON Schema, written as one flow mapping on its own line: JSON, so no YAML reader is needed.
  const lines = readFileSync(SPEC, "utf8").split(/\r?\n/);
  const line = lines.find((l) => l.startsWith("    ScenarioSpec: {"));
  if (!line) throw new Error(`${SPEC}: no one-line components.schemas.ScenarioSpec`);
  // The multi-site screening's bounds (#1940): one JSON line on the submit operation, x-screening.
  const screening = lines.find((l) => l.startsWith("      x-screening: {"));
  if (!screening) throw new Error(`${SPEC}: no one-line x-screening on the submit operation`);
  const defs = JSON.parse(line.slice(line.indexOf("{")))["$defs"];
  const out = {};
  for (const name of ["AddLoad", "AddPV", "AddStorage"]) {
    const props = defs[name].properties;
    const fields = {};
    const pick = (p) => Object.fromEntries(KEYS.filter((k) => k in p).map((k) => [k, p[k]]));
    for (const [field, p] of Object.entries(props)) {
      // A list of numbers, such as added load's custom profile (shape_kw, #1910): its items' bounds and its longest length.
      const list = (p.anyOf ?? [p]).find((s) => s.type === "array" && s.items?.type === "number");
      if (p.type === "number") fields[field] = pick(p);
      else if (list) fields[field] = { ...pick(list.items), maxItems: list.maxItems };
    }
    out[props.type.const] = fields;
  }
  out.screening = JSON.parse(screening.slice(screening.indexOf("{")));
  return `${JSON.stringify(out, null, 2)}\n`;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const text = render();
  if (process.argv.includes("--check")) {
    if (readFileSync(OUT, "utf8").replace(/\r\n/g, "\n") !== text) {
      console.error("FAIL src/data/scenarioBounds.json differs from dt/api/openapi.yaml. Run: npm run gen:api");
      process.exitCode = 1;
    } else console.log("OK src/data/scenarioBounds.json matches dt/api/openapi.yaml");
  } else writeFileSync(OUT, text);
}
