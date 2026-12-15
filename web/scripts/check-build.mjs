// What a production build must and must not be:
//   1. it refuses to build without VITE_API_URL, so it can never fall back to the synthetic fixture;
//   2. built with it, the bundle carries no fixture, no development-only audience switch (the audience comes from the data, never the address) and no held-back copy;
//   3. served on loopback against a stand-in API, it ignores ?audience=internal.
// The stand-in API is the scale rehearsal's server on a few hundred synthetic units; only the processes started here are stopped, by their own pid.
import { spawn, spawnSync } from "node:child_process";
import { readdirSync, readFileSync } from "node:fs";
import { createReadStream, existsSync, rmSync, statSync } from "node:fs";
import { createServer as createHttpServer, request as httpRequest } from "node:http";
import { createServer } from "node:net";
import { extname, join } from "node:path";
import { chromium } from "@playwright/test";

// Two free loopback ports chosen by the operating system when the check starts: a fixed pair collides with whatever else runs on the machine (a preview runner serves on 18960 to 18969), and a
// stranger's server answering on the stand-in's port looks like the stand-in to a wait that only asks for a 200.
const freePort = () =>
  new Promise((resolve, reject) => {
    const s = createServer();
    s.once("error", reject);
    s.listen(0, "127.0.0.1", () => {
      const { port } = s.address();
      s.close(() => resolve(port));
    });
  });
const API_PORT = await freePort();
const API = `http://127.0.0.1:${API_PORT}`;
const PREVIEW_PORT = await freePort();
let bad = 0;
const fail = (m) => {
  console.error(`FAIL ${m}`);
  bad++;
};

// 1. No URL, no build.
const noUrlEnv = { ...process.env };
delete noUrlEnv.VITE_API_URL;
const refused = spawnSync(
  process.execPath,
  ["node_modules/vite/bin/vite.js", "build", "--outDir", "dist-probe", "--emptyOutDir"],
  {
    env: noUrlEnv,
    encoding: "utf8",
  },
);
if (refused.status === 0) fail("a production build succeeded without VITE_API_URL");
else if (!/VITE_API_URL is not set/.test(`${refused.stdout}${refused.stderr}`))
  fail("the build failed, but not with the VITE_API_URL message");

// The stand-in API.
const api = spawn(process.execPath, ["scripts/run-ts.mjs", "scripts/scale/server.ts"], {
  env: { ...process.env, SCALE_PORT: String(API_PORT), SCALE_UNITS: "400", SCALE_POLYGONS: "simple" },
  stdio: "ignore",
});
let preview;
const waitFor = async (url) => {
  for (let i = 0; i < 240; i++) {
    try {
      if ((await fetch(url)).ok) return;
    } catch {
      /* not up yet */
    }
    await new Promise((r) => setTimeout(r, 250));
  }
  throw new Error(`${url} did not come up`);
};
try {
  await waitFor(`${API}/healthz`);
  // It is the stand-in that answered, not another server on that port.
  const hello = await (await fetch(`${API}/healthz`)).text().catch(() => "");
  if (!/"status":\s*"ok"/.test(hello)) throw new Error(`${API} did not answer as the stand-in API`);

  // 2. Built with the URL: no fixture, no switch.
  const built = spawnSync(process.execPath, ["node_modules/vite/bin/vite.js", "build", "--logLevel", "warn"], {
    env: { ...process.env, VITE_API_URL: API, VITE_BASEMAP_URL: "" },
    stdio: "inherit",
  });
  if (built.status !== 0) throw new Error("the production build failed");
  const dir = "dist/assets";
  for (const f of readdirSync(dir).filter((x) => x.endsWith(".js"))) {
    const text = readFileSync(`${dir}/${f}`, "utf-8");
    if (/get\(["']audience["']\)/.test(text)) fail(`${f} reads ?audience=`);
    for (const marker of ["estimate-fixture", "stage2_pvaware_fy2024_fixture"])
      if (text.includes(marker)) fail(`${f} carries the synthetic fixture (${marker})`);
    // A development build's played states (the screen's absent values) are read from the address; the production build carries none of them.
    for (const marker of ["screenValues"])
      if (text.includes(marker)) fail(`${f} carries a development-only address parameter (${marker})`);
  }

  // The licence texts travel with the code (BSD-3 asks for it): the notices file names the BSD-3 packages and carries their copyright line, and no package is left without a text.
  const notices = readFileSync("dist/THIRD_PARTY_NOTICES.txt", "utf-8");
  for (const name of ["@protomaps/basemaps", "maplibre-gl", "pmtiles"])
    if (!notices.includes(`${name} `)) fail(`THIRD_PARTY_NOTICES.txt does not name ${name}`);
  if (!notices.includes("Copyright 2019-2023 Protomaps LLC"))
    fail("THIRD_PARTY_NOTICES.txt has no licence text for @protomaps/basemaps");
  if (notices.includes("carries no licence file")) fail("THIRD_PARTY_NOTICES.txt has a package with no licence text");

  // The member's scripts carry no held-back copy: the text of a row the disclosure rules hold back, as against the name of a row an internal-audience read still names.
  const held = spawnSync(process.execPath, ["scripts/run-ts.mjs", "scripts/heldBackInBundle.ts", dir], {
    encoding: "utf8",
  });
  if (held.status !== 0) fail(`held-back copy in the bundle: ${held.stderr || held.stdout}`);

  // 3. Served, it ignores ?audience=internal.
  preview = spawn(
    process.execPath,
    ["node_modules/vite/bin/vite.js", "preview", "--host", "127.0.0.1", "--port", String(PREVIEW_PORT), "--strictPort"],
    { stdio: "ignore" },
  );
  await waitFor(`http://127.0.0.1:${PREVIEW_PORT}/`);
  const browser = await chromium.launch();
  const page = await browser.newPage();
  await page.goto(`http://127.0.0.1:${PREVIEW_PORT}/headroom?lang=en&audience=internal`);
  await page.getByTestId("map-region").waitFor();
  // The estimate release is shown to an internal caller only; since decision 0038 the direction chips no longer differ by audience.
  const releases = await page.locator('[data-testid="release"]').count();
  const html = await page.content();
  await browser.close();
  if (releases !== 0 || /estimate-fixture/.test(html)) fail("the production build honoured ?audience=internal");

  // 4. Built once with relative addresses, it runs on two origins: every request for the API and the glyphs goes to the origin the page was opened on (127.0.0.1 and localhost are two origins on
  // one port). The host here stands for the gateway: it serves the build and forwards /api to the stand-in API.
  const rel = spawnSync(
    process.execPath,
    ["node_modules/vite/bin/vite.js", "build", "--outDir", "dist-relative", "--emptyOutDir", "--logLevel", "warn"],
    { env: { ...process.env, VITE_API_URL: "/api", VITE_BASEMAP_URL: "" }, stdio: "inherit" },
  );
  if (rel.status !== 0) throw new Error("the build with relative addresses failed");
  const TYPES = {
    ".html": "text/html",
    ".js": "text/javascript",
    ".mjs": "text/javascript",
    ".css": "text/css",
    ".txt": "text/plain",
  };
  const gateway = createHttpServer((req, res) => {
    if (req.url.startsWith("/api/")) {
      const up = httpRequest(
        `${API}${req.url.slice(4)}`,
        { method: req.method, headers: { ...req.headers, host: `127.0.0.1:${API_PORT}` } },
        (r) => {
          res.writeHead(r.statusCode ?? 502, r.headers);
          r.pipe(res);
        },
      );
      up.on("error", () => res.writeHead(502).end());
      req.pipe(up);
      return;
    }
    const file = join("dist-relative", decodeURIComponent(new URL(req.url, "http://x").pathname));
    const target = existsSync(file) && statSync(file).isFile() ? file : join("dist-relative", "index.html");
    res.writeHead(200, { "content-type": TYPES[extname(target)] ?? "application/octet-stream" });
    createReadStream(target).pipe(res);
  });
  const GATEWAY_PORT = await freePort();
  await new Promise((done) => gateway.listen(GATEWAY_PORT, "127.0.0.1", done));
  const browser2 = await chromium.launch({ args: ["--host-resolver-rules=MAP localhost 127.0.0.1"] });
  try {
    for (const host of ["127.0.0.1", "localhost"]) {
      const origin = `http://${host}:${GATEWAY_PORT}`;
      const page2 = await browser2.newPage();
      const asked = [];
      page2.on("request", (r) => asked.push(r.url()));
      await page2.goto(`${origin}/map?lang=en`);
      await page2.getByTestId("map-region").waitFor();
      const api = asked.filter((u) => new URL(u).pathname.startsWith("/api/"));
      if (api.length === 0) fail(`${host}: the page asked the API for nothing`);
      for (const u of api)
        if (!u.startsWith(`${origin}/`)) fail(`${host}: an API request went to ${u}, not to the page's own origin`);
      await page2.close();
    }
  } finally {
    await browser2.close();
    gateway.close();
    rmSync("dist-relative", { recursive: true, force: true });
  }
} catch (e) {
  fail(String(e));
} finally {
  preview?.kill();
  api.kill();
}
if (bad) process.exit(1);
console.log("OK a production build needs VITE_API_URL, carries no fixture, and ignores ?audience=");
