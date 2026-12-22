import { createReadStream, statSync } from "node:fs";
import type { IncomingMessage, ServerResponse } from "node:http";
import path from "node:path";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { loadEnv, type Plugin } from "vite";
import { defineConfig } from "vitest/config";
import { readsMissing } from "./scripts/copyReads";
import { copyFiles, nest, readCopy, type CopyRead } from "./scripts/publishedCopy";
import { thirdPartyNotices } from "./scripts/thirdPartyNotices";

// A production build serves what the publication API serves and nothing else. Without VITE_API_URL the page would fall back to the synthetic
// fixture (labelled with a made-up estimate), so the build refuses instead. An empty value is allowed: it means the page's own origin.
const requireApiUrl = (): Plugin => ({
  name: "require-api-url",
  config(_, { command, mode }) {
    if (command !== "build") return;
    const env = loadEnv(mode, process.cwd(), "VITE_");
    if (env.VITE_API_URL === undefined)
      throw new Error(
        "VITE_API_URL is not set. A production build reads the publication API and refuses to fall back to the synthetic fixture. " +
          "Set it (an empty value means the page's own origin).",
      );
  },
});

// A development and preview aid: the basemap file lives outside the repository (it is hundreds of MB), so it is read from PGDT_BASEMAP_FILE and served at /basemap/japan.pmtiles
// with HTTP range requests, which is how a browser reads a PMTiles file. Nothing is copied; with the variable unset the route does not exist. The production host serves the same
// path as a static file (the gateway's file server answers range requests).
const servePmtiles = (): Plugin => ({
  name: "serve-pmtiles",
  configureServer: (server) => attach(server.middlewares),
  configurePreviewServer: (server) => attach(server.middlewares),
});
const attach = (app: { use: (path: string, fn: (req: IncomingMessage, res: ServerResponse) => void) => void }) => {
  const file = process.env.PGDT_BASEMAP_FILE;
  if (!file) return;
  app.use("/basemap/japan.pmtiles", (req, res) => {
    const size = statSync(file).size;
    const m = /^bytes=(\d*)-(\d*)$/.exec(String(req.headers.range ?? ""));
    res.setHeader("Accept-Ranges", "bytes");
    res.setHeader("Content-Type", "application/octet-stream");
    if (!m) {
      res.setHeader("Content-Length", size);
      createReadStream(file).pipe(res);
      return;
    }
    const start = m[1] === "" ? size - Number(m[2]) : Number(m[1]);
    const end = m[1] === "" || m[2] === "" ? size - 1 : Math.min(Number(m[2]), size - 1);
    res.statusCode = 206;
    res.setHeader("Content-Range", `bytes ${start}-${end}/${size}`);
    res.setHeader("Content-Length", end - start + 1);
    createReadStream(file, { start, end }).pipe(res);
  });
};

// The published product copy ships in the build (issue #323): `virtual:published-copy` is the rows dt/publish/product_text.py published_rows() gives from this tree's
// docs/product/copy, read at build time by the one reader's rule, placeholders unresolved. The held-back rows never enter it. Wherever the reader stops, the build stops; and a
// production build also stops on a copy row the page's code reads that the bundle lacks (scripts/copyReads.ts).
const PUBLISHED_COPY_ID = "virtual:published-copy";
const publishedCopy = (): Plugin => {
  let production = false;
  let read: CopyRead | undefined;
  const copy = () => (read ??= readCopy());
  return {
    name: "published-copy",
    configResolved: (c) => {
      production = c.command === "build" && !c.build.ssr;
    },
    watchChange: (id) => {
      if (id.endsWith(".md")) read = undefined;
    },
    buildStart() {
      if (!production) return;
      const missing = readsMissing(path.resolve(__dirname, "src"), nest(copy().published));
      if (missing.length)
        this.error(
          `the page reads copy rows the published copy lacks (ask the product manager for them):\n  ${missing.join("\n  ")}`,
        );
    },
    resolveId: (id) => (id === PUBLISHED_COPY_ID ? `\0${PUBLISHED_COPY_ID}` : undefined),
    load(id) {
      if (id !== `\0${PUBLISHED_COPY_ID}`) return;
      for (const f of copyFiles()) this.addWatchFile(f);
      return `export const PUBLISHED_COPY = ${JSON.stringify(nest(copy().published))};\n`;
    },
  };
};

// The dev and preview servers bind the loopback address only. The scaffold reads fixtures; no data is served from anywhere else.
// Dev proxy to staging (issue #598): only when PGDT_DEV_PROXY_TARGET is set (in the shell or in .env.development.local), /api is forwarded to that target. Unset, there is no
// proxy and the page reads fixtures as before. Certificate checks stay on: staging's internal CA is trusted through NODE_EXTRA_CA_CERTS (README, "Data source").
const devProxy = (mode: string) => {
  const target =
    loadEnv(mode, process.cwd(), "PGDT_DEV_PROXY_").PGDT_DEV_PROXY_TARGET || process.env.PGDT_DEV_PROXY_TARGET;
  return target ? { "/api": { target, changeOrigin: true } } : undefined;
};

export default defineConfig(({ mode }) => ({
  plugins: [react(), tailwindcss(), requireApiUrl(), servePmtiles(), thirdPartyNotices(), publishedCopy()],
  resolve: { alias: { "@": path.resolve(__dirname, "src") } },
  // The chart library is imported only when a chart first shows, so the dev server would find it late and reload the page once; naming it here has it bundled at start.
  optimizeDeps: { include: ["echarts/core", "echarts/charts", "echarts/components", "echarts/renderers"] },
  // In CI the dev server watches no files (watch: null). Every runner container on the ESI pool runs as one host user, and that user's
  // inotify instances (128 on that host) ran out when the end-to-end shards started their servers at once: EMFILE, too many open files
  // (2026-12-04). Nothing edits files during a CI run, so nothing needs a reload. Locally the watcher stays.
  server: {
    host: "127.0.0.1",
    port: 18950,
    strictPort: true,
    watch: process.env.CI ? null : undefined,
    proxy: devProxy(mode),
  },
  // The end-to-end run starts three dev servers in this folder at once (playwright.config.ts), and each names its own dependency cache here. In Vite's one default
  // folder they raced to rename node_modules/.vite/deps_temp_* to deps (ENOTEMPTY, a shard of 2026-12-04), and that shard's first map test lost its page to a
  // navigation at the same moment. Unset, Vite's default.
  cacheDir: process.env.PGDT_VITE_CACHE_DIR || undefined,
  preview: { host: "127.0.0.1", port: 18950, strictPort: true },
  test: { environment: "node", include: ["src/**/*.test.{ts,tsx}"] },
}));
