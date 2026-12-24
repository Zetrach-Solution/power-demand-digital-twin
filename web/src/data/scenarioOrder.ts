// The order of a scenario's parts that the API refuses, as `ScenarioSpec._no_pv_after_a_peak_shaving_or_capture_store`
// (packages/scenario-engine/src/pddt_scenarios/spec.py) words it: the What-if form and the fixture both read it, so neither accepts a spec the API refuses.
// The API's 422 stays the authority; tests/fixtures/scenario_order_cases.json holds this and the pydantic rule to the same cases.

/**
 * A rule of the order of parts: an added PV after a peak-shaving, capture or arbitrage store (#2048), a capture store with no added PV before it, a second
 * capture store.
 */
export type OrderRule = "pv_after_store" | "capture_without_pv" | "second_capture";

/** A part's place in the order (from 0) and the rule it breaks there. */
export interface OrderProblem {
  position: number;
  rule: OrderRule;
}

/** A part as the rule reads it: its type, and a store's dispatch (absent for the default, reverse flow). */
export interface OrderedPart {
  type: string;
  dispatch?: string | null | undefined;
}

const STORES = new Set(["peak_shave", "capture", "arbitrage"]);

/**
 * Every problem of the parts' order, in order, with the pydantic validator's checks in its order at each part: a second capture store, then a capture store
 * with no added PV before it, then an added PV after the first peak-shaving, capture or arbitrage store. The first problem is the one the API names; the rest are those a
 * member meets next, as if each refused part were accepted.
 */
export function orderProblems(parts: readonly OrderedPart[]): OrderProblem[] {
  const problems: OrderProblem[] = [];
  let store = false;
  let captured = false;
  let pv = false;
  parts.forEach(({ type, dispatch }, position) => {
    const mode = type === "add_storage" ? dispatch : undefined;
    if (mode === "capture") {
      if (captured) problems.push({ position, rule: "second_capture" });
      else if (!pv) problems.push({ position, rule: "capture_without_pv" });
      captured = true;
    }
    if (mode && STORES.has(mode)) store = true;
    else if (store && type === "add_pv") problems.push({ position, rule: "pv_after_store" });
    pv ||= type === "add_pv";
  });
  return problems;
}
