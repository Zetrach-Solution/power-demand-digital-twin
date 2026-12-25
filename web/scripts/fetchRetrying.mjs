// A GET that rides out a rate limit: the glyph fetch (fetch-glyphs.mjs) asks GitHub's raw host for 256 files, and several image builds of main start
// together after a burst of merges, each with a cold glyph cache. GitHub answers that with 429 or 5xx. The client follows GitHub's own guidance for a
// rate limit: honour Retry-After, else back off exponentially, with jitter so concurrent builds do not retry in step (exponential backoff with jitter).
// The body of an answer that is retried is discarded, so its connection is released. A wait the remaining budget cannot cover ends the retries: then
// the last answer (or the network error) stands, and the caller fails on it.

const RETRIED = (status) => status === 429 || status >= 500;

/**
 * @param {number} attempts
 * @param {number} budgetMs
 * @param {{fetch?: typeof fetch, sleep?: (ms: number) => Promise<void>, random?: () => number, log?: (line: string) => void}} [io]
 */
export function makeFetchRetrying(attempts, budgetMs, io = {}) {
  const get = io.fetch ?? ((url) => fetch(url));
  const sleep = io.sleep ?? ((ms) => new Promise((r) => setTimeout(r, ms)));
  const random = io.random ?? Math.random;
  const log = io.log ?? ((line) => console.log(line));
  let budget = budgetMs;
  return async function fetchRetrying(url) {
    for (let attempt = 1; ; attempt++) {
      let res, err;
      try {
        res = await get(url);
        if (!RETRIED(res.status)) return res;
      } catch (e) {
        err = e;
      }
      const after = parseFloat(res?.headers.get("retry-after") ?? "");
      // Retry-After in seconds when given; else 2^attempt seconds (at most 64), of which a random half is jitter.
      const backoff = Math.min(2 ** attempt, 64) * 1000;
      const wait = Number.isFinite(after) ? after * 1000 : Math.round(backoff / 2 + random() * (backoff / 2));
      if (attempt >= attempts || wait > budget) {
        if (err) throw err;
        return res;
      }
      await res?.body?.cancel();
      budget -= wait;
      log(
        `fetch-glyphs: ${url.split("/").pop()}: ${err ? err.message : res.status}, retrying in ${wait / 1000} s (attempt ${attempt + 1} of ${attempts})`,
      );
      await sleep(wait);
    }
  };
}
