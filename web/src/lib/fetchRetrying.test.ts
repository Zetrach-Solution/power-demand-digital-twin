import { describe, expect, it } from "vitest";
import { makeFetchRetrying } from "../../scripts/fetchRetrying.mjs";

// The glyph fetch's client (scripts/fetchRetrying.mjs, #2167): a rate limit is ridden out, not turned into a red image build.
function answers(...items: (number | Error | [number, string])[]) {
  const calls: string[] = [];
  const cancelled: number[] = [];
  const fetch = async (url: string) => {
    calls.push(url);
    const item = items.shift();
    if (item instanceof Error) throw item;
    if (item === undefined) throw new Error("answers: no answer left");
    const [status, retryAfter] = Array.isArray(item) ? item : [item, undefined];
    const body = new ReadableStream({ cancel: () => void cancelled.push(status) });
    return new Response(body, { status, headers: retryAfter ? { "retry-after": retryAfter } : {} });
  };
  return { fetch, calls, cancelled };
}

function client(attempts: number, budgetMs: number, io: ReturnType<typeof answers>, random = () => 0.5) {
  const waits: number[] = [];
  const fetchRetrying = makeFetchRetrying(attempts, budgetMs, {
    fetch: io.fetch,
    sleep: async (ms) => void waits.push(ms),
    random,
    log: () => {},
  });
  return { fetchRetrying, waits };
}

describe("fetchRetrying", () => {
  it("returns a first answer that is not a rate limit or a server error, without waiting", async () => {
    const io = answers(404);
    const { fetchRetrying, waits } = client(8, 600_000, io);
    expect((await fetchRetrying("https://x/a.pbf")).status).toBe(404);
    expect(waits).toEqual([]);
  });

  it("retries 429, 5xx and network errors with jittered exponential backoff and cancels each retried body", async () => {
    const io = answers(429, 503, new Error("ECONNRESET"), 200);
    const { fetchRetrying, waits } = client(8, 600_000, io, () => 0);
    expect((await fetchRetrying("https://x/a.pbf")).status).toBe(200);
    expect(io.calls).toHaveLength(4);
    expect(waits).toEqual([1000, 2000, 4000]); // half of 2, 4 and 8 s: the jitter's floor
    expect(io.cancelled).toEqual([429, 503]);
  });

  it("spreads concurrent builds over the backoff window by its jitter", async () => {
    const low = client(8, 600_000, answers(429, 200), () => 0);
    const high = client(8, 600_000, answers(429, 200), () => 0.999);
    await low.fetchRetrying("https://x/a.pbf");
    await high.fetchRetrying("https://x/a.pbf");
    expect(low.waits[0]).toBe(1000);
    expect(high.waits[0]).toBe(1999);
  });

  it("honours Retry-After in seconds", async () => {
    const io = answers([429, "60"], 200);
    const { fetchRetrying, waits } = client(8, 600_000, io);
    expect((await fetchRetrying("https://x/a.pbf")).status).toBe(200);
    expect(waits).toEqual([60_000]);
  });

  it("stops after its attempts and gives the last answer", async () => {
    const io = answers(429, 429, 429);
    const { fetchRetrying, waits } = client(3, 600_000, io);
    expect((await fetchRetrying("https://x/a.pbf")).status).toBe(429);
    expect(io.calls).toHaveLength(3);
    expect(waits).toHaveLength(2);
  });

  it("stops when the wait would overrun the budget it shares across files", async () => {
    const io = answers([429, "90"], 200, [429, "60"]);
    const { fetchRetrying, waits } = client(8, 120_000, io);
    expect((await fetchRetrying("https://x/a.pbf")).status).toBe(200);
    expect((await fetchRetrying("https://x/b.pbf")).status).toBe(429); // 60 s asked, 30 s of budget left: the answer stands
    expect(waits).toEqual([90_000]);
  });

  it("rethrows the network error of its last attempt", async () => {
    const io = answers(new Error("ECONNRESET"), new Error("ETIMEDOUT"));
    const { fetchRetrying } = client(2, 600_000, io);
    await expect(fetchRetrying("https://x/a.pbf")).rejects.toThrow("ETIMEDOUT");
  });
});
