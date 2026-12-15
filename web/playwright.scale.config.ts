import { defineConfig } from "@playwright/test";

// The scale rehearsal: a production build of the app against a production-size synthetic API on the loopback address. Not part of the default run
// (it needs the GPU and takes a minute). Choose the polygon variant with SCALE_POLYGONS=raw|snapped|simple (default simple: about 40 vertices a polygon, the design the budget is set for). See PGDT_state/product_engineer/scale_rehearsal.md.
const API = "http://127.0.0.1:18961";
export default defineConfig({
  testDir: "e2e-scale",
  timeout: 240_000,
  workers: 1,
  reporter: [["line"]],
  use: {
    baseURL: "http://127.0.0.1:18951",
    // Playwright's bundled headless shell, not the installed Chrome (see playwright.config.ts: a fresh Chrome profile probes the OS password and can lock the host account). The GPU flags below keep the GPU path.
    viewport: { width: 1440, height: 900 },
    launchOptions: {
      args: [
        "--enable-gpu",
        "--use-angle=d3d11",
        "--ignore-gpu-blocklist",
        "--enable-gpu-rasterization",
        "--enable-precise-memory-info",
      ],
    },
  },
  webServer: [
    {
      command: "node scripts/run-ts.mjs scripts/scale/server.ts",
      env: {
        SCALE_POLYGONS: process.env.SCALE_POLYGONS ?? "simple",
        SCALE_BUNDLE_DELAY_MS: process.env.SCALE_BUNDLE_DELAY_MS ?? "0",
        SCALE_AREAS_DELAY_MS: process.env.SCALE_AREAS_DELAY_MS ?? "0",
      },
      url: `${API}/healthz`,
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command: "npx vite build --outDir dist-scale --emptyOutDir && npx vite preview --outDir dist-scale --port 18951",
      env: { VITE_API_URL: API, VITE_BASEMAP_URL: "" },
      url: "http://127.0.0.1:18951",
      reuseExistingServer: false,
      timeout: 180_000,
    },
  ],
});
