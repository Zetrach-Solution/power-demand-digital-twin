// Writes one example response per operation of the contract, for each audience, from the synthetic fixtures through the contract mock.
// Usage: node scripts/run-ts.mjs scripts/export-api-examples.ts <output directory>
// The examples are synthetic (invented stations and values); none of them is an estimate.
import { mkdirSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { setupServer } from "msw/node";
import { mockHandlers } from "../src/data/mockApi";
import type { Audience } from "../src/data/types";

const out = process.argv[2];
if (!out) throw new Error("give an output directory");
mkdirSync(out, { recursive: true });

const BASE = "http://127.0.0.1:18960";
const KEY = encodeURIComponent("AREA_A/S01");
const NO_CAPACITY = encodeURIComponent("AREA_C/S16");
const calls: [operationId: string, path: string][] = [
  ["getHealth", "/healthz"],
  ["getVersion", "/v1/version"],
  ["getBundle", "/v1/bundle"],
  ["getFrame_hour", "/v1/frames?hour=500"],
  ["getFrame_range", "/v1/frames?from=10&to=400"],
  ["getYear", `/v1/stations/${KEY}/series`],
  ["getTypicalDays", `/v1/stations/${KEY}/typical`],
  ["getDurationCurve", `/v1/stations/${KEY}/duration?variable=pv`],
  ["getAggregate", "/v1/aggregate?variable=net&areas=AREA_A,AREA_B&eligibleOnly=true"],
  ["getHeadroomMap_reverse", "/v1/headroom/map?kind=reverse"],
  ["getHeadroomMap_load", "/v1/headroom/map?kind=load"],
  ["getHeadroom_reverse", `/v1/stations/${KEY}/headroom?kind=reverse`],
  ["getHeadroom_load", `/v1/stations/${KEY}/headroom?kind=load`],
  ["getHeadroom_no_capacity", `/v1/stations/${NO_CAPACITY}/headroom?kind=reverse`],
  ["getHeadroomSeries", `/v1/stations/${KEY}/headroom/series?kind=reverse`],
  ["getOpeningFinding", "/v1/findings/opening"],
  ["getCopy", "/v1/copy"],
  ["getKeyNumbers", "/v1/key-numbers"],
];

for (const audience of ["member", "internal"] as Audience[]) {
  const server = setupServer(...mockHandlers(audience, BASE));
  server.listen({ onUnhandledRequest: "error" });
  for (const [name, path] of calls) {
    const res = await fetch(BASE + path);
    const body = await res.json();
    writeFileSync(join(out, `${name}.${audience}.json`), JSON.stringify({ status: res.status, body }, null, 1) + "\n");
  }
  server.close();
}
console.log(`wrote ${calls.length * 2} examples to ${out}`);
