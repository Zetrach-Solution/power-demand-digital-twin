// The glyph files the place-name layer draws its text from (docs/design/spec-place-name-layer.md): Noto Sans JP Regular (SIL OFL), 256 range files, about 11.6 MB, from GSI's
// optimal_bvmap repository at one pinned commit. They are written into public/glyphs at build time and are not committed; the page requests them from its own host, never from
// GitHub. Run where the build names the place-name tile file (VITE_PLACE_NAMES_URL) or the self-hosted vector basemap (VITE_BASEMAP_PMTILES_URL): both draw their text from these glyphs on our own host; with neither there is nothing to fetch. Each file is checked against the git blob hash in
// glyphs.manifest.json (committed text; the font is under the SIL Open Font License 1.1), and any mismatch fails the build.
import { createHash } from "node:crypto";
import { existsSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const manifest = JSON.parse(
  readFileSync(join(dirname(fileURLToPath(import.meta.url)), "glyphs.manifest.json"), "utf8"),
);
const { commit: COMMIT, font: FONT, repository: REPO } = manifest;
const OUT = join(dirname(fileURLToPath(import.meta.url)), "..", "public", "glyphs", FONT);

// The page may name no host but GSI's for the tile file: a build that points elsewhere fails here, so the claim that the only third party is GSI is a check.
// A path ("/names/japan.pmtiles") names our own origin, which the page resolves when it runs (src/lib/origin.ts); it is allowed.
if (process.env.VITE_PLACE_NAMES_URL && !process.env.VITE_PLACE_NAMES_URL.startsWith("/")) {
  const host = new URL(process.env.VITE_PLACE_NAMES_URL).host;
  if (host !== "cyberjapandata.gsi.go.jp")
    throw new Error(`fetch-glyphs: VITE_PLACE_NAMES_URL names ${host}, not cyberjapandata.gsi.go.jp`);
}
if (!process.env.VITE_PLACE_NAMES_URL && !process.env.VITE_BASEMAP_PMTILES_URL) {
  console.log(
    "fetch-glyphs: neither VITE_PLACE_NAMES_URL nor VITE_BASEMAP_PMTILES_URL is set; no layer draws text, nothing to fetch.",
  );
  process.exit(0);
}
const blobSha = (buf) => createHash("sha1").update(`blob ${buf.length}\0`).update(buf).digest("hex");
// GitHub's raw host answers a burst of 256 requests with 429 or 5xx now and then: those and network errors are retried, 5 attempts each with
// exponential backoff (Retry-After when it gives seconds), and at most about 2 minutes of waiting in all; then the last answer stands.
let waitBudget = 120_000;
async function fetchRetrying(url) {
  for (let attempt = 1; ; attempt++) {
    let res, err;
    try {
      res = await fetch(url);
      if (res.status !== 429 && res.status < 500) return res;
    } catch (e) {
      err = e;
    }
    const after = parseFloat(res?.headers.get("retry-after"));
    const wait = (Number.isFinite(after) ? after : 2 ** attempt) * 1000;
    if (attempt === 5 || wait > waitBudget) {
      if (err) throw err;
      return res;
    }
    waitBudget -= wait;
    console.log(
      `fetch-glyphs: ${url.split("/").pop()}: ${err ? err.message : res.status}, retrying in ${wait / 1000} s`,
    );
    await new Promise((r) => setTimeout(r, wait));
  }
}
const files = Object.entries(manifest.files);
if (files.length !== 256) throw new Error(`fetch-glyphs: the manifest lists ${files.length} files, expected 256`);
mkdirSync(OUT, { recursive: true });
let fetched = 0;
for (const [name, sha] of files) {
  const target = join(OUT, name);
  // A file already there is checked too: a changed or truncated file fails the build.
  let buf;
  if (existsSync(target)) buf = readFileSync(target);
  else {
    // The release image builds with PGDT_GLYPHS=offline: the folder is a pinned input prepared outside the build, so a missing file is an error and the build never reaches GitHub.
    if (process.env.PGDT_GLYPHS === "offline")
      throw new Error(
        `fetch-glyphs: ${name} is not in public/glyphs/${FONT} and PGDT_GLYPHS=offline forbids fetching it`,
      );
    const res = await fetchRetrying(`https://raw.githubusercontent.com/${REPO}/${COMMIT}/glyphs/${FONT}/${name}`);
    if (!res.ok) throw new Error(`fetch-glyphs: ${name}: ${res.status}`);
    buf = Buffer.from(await res.arrayBuffer());
    fetched++;
  }
  if (blobSha(buf) !== sha) throw new Error(`fetch-glyphs: ${name} does not match the manifest's hash`);
  if (!existsSync(target)) writeFileSync(target, buf);
}
console.log(
  `fetch-glyphs: ${files.length} files in public/glyphs/${FONT}, all checked against the manifest (${fetched} fetched)`,
);
