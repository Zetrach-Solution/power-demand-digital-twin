// Runs a TypeScript script through Vite's own module runner (`runnerImport`, the successor of vite-node), so a script resolves the
// same extensionless and `@/` imports the app does. Usage: node scripts/run-ts.mjs <script.ts> [args...]; the script sees its own
// arguments from process.argv[2] on, as if Node had run it directly.
// Product: Vite's `runnerImport` (module runner), from the Vite already in web/package-lock.json; this file only calls it.
// Not vite-node: it left the lock, and Vite's module runner is its successor. Not tsx: a new dependency for a job the locked Vite
// already does, with the same resolution as the app's own build.
import { resolve } from "node:path";
import { runnerImport } from "vite";

const script = process.argv[2];
if (!script) {
  console.error("usage: node scripts/run-ts.mjs <script.ts> [args...]");
  process.exit(2);
}
process.argv.splice(1, 1);
await runnerImport(resolve(script), {
  logLevel: "error",
  resolve: { alias: { "@": resolve(import.meta.dirname, "../src") } },
});
