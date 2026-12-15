# web/ — the grid product's front end

An application shell and an analysis module, on synthetic fixtures. It reads data only through the `GridData` interface in
`src/data/types.ts`; today one implementation exists (`src/data/fixture.ts`, invented data). After decision 0033 the generated OpenAPI client
becomes the second, and only `src/data/index.ts` changes.

## Run

```bash
cd web
npm ci
npm run dev        # http://127.0.0.1:18950 (loopback only)
npm run typecheck && npm run lint && npm run format:check && npm test
npm run e2e        # Playwright with its bundled headless shell (run `npx playwright install chromium` once) and GPU flags; serves the fixtures
SHOTS_DIR=<folder outside the repo> npm run screens   # 1440, 1024x768, 375x812, ja and en
```

## Shape

- **Shell** (`src/App.tsx`, `src/modules.ts`): top bar (product, period, language), left navigation (one route per module), footer caveat. No banner.
- **Analysis module** (`src/pages/MapModule.tsx`): four regions, resizable and collapsible — `map`, `time`, `function`, `display` (`src/regions/`).
  On a phone they stack and the function and display regions start closed.
- **One store** (`src/state/store.ts`, Zustand): area filter, selection, time cursor, time window (the span the time charts zoom to; the map never reads it), detail window, layers, series, active analysis.
  Server data stays in TanStack Query (`src/data/hooks.ts`). Regions read and write the store; none keeps a copy.
- **Analyses are plugins** (`src/analyses/registry.tsx`): a manifest (inputs, outputs, endpoint) and a component.
- **Copy** comes from the copy files' shape `{file stem: {en, ja}}` (i18next namespaces = file stems); `{kn:path}` figures resolve from the key numbers.
  The fixture's Japanese is marked `[ja]`: real Japanese arrives with the API.
- **Tokens** in `src/styles/tokens.css` are placeholders until the Product Designer's spec.

## Contracts, as tests

`e2e/linking.spec.ts` is the linking contract: the cursor moves the map frame, the chart cursor and every value; a station click highlights and opens
its card; a drag across the year chart zooms the time charts and leaves the map's values alone; the area filter updates ranking, map and chart; one hour moves the detail cursor by at least 3 px.
`e2e/shell.spec.ts` holds the shell criteria: unique ids, 44 px targets, keyboard reach of the map, collapsible regions, `?lang=` forwarded, no banner.
`src/pages/conventions.test.ts` holds the shape of a route's view: every client read is a contract path the mock answers, and every page has a unit test beside it.
Adding a read-only route and its view: use the scaffold in [`docs/architecture/backend.md`](../docs/architecture/backend.md#adding-a-read-only-route-and-its-view).

## Rules this folder keeps

No real estimate, register row or validation value lives here: fixtures are invented and screenshots of real data stay under `PGDT_state`.
No figure or sentence is typed into a component; figures come from the data side, text from copy rows. Servers bind 127.0.0.1 only.

## Data source

By default the screens read synthetic fixtures. Set `VITE_API_URL` (empty means the page's own origin) and they read the publication API through
`src/data/api.ts`, whose types are generated from the repository contract, `dt/api/openapi.yaml` (`npm run gen:api`). `src/data/mockApi.ts` is a mock of that contract built from
the fixtures; `src/data/api.test.ts` shows the client returns what the fixtures return, for both audiences. `node scripts/run-ts.mjs scripts/export-api-examples.ts <dir>`
writes one example response per operation and audience.

Three modes:

1. **Fixtures (the default).** `npm run dev` with no env file reads the synthetic fixtures. E2E and every test run this way.
2. **Dev proxy to staging.** Copy `.env.development.example` to `.env.development.local` (ignored by git; personal values go there) and run `npm run dev`. With `PGDT_DEV_PROXY_TARGET` set, the dev server forwards `/api` to that target, and the page signs in directly against staging's Keycloak (`VITE_OIDC_AUTHORITY`) with the dev client `pgdt-web-dev` (`VITE_OIDC_CLIENT_ID`), so the token issuer matches what the staging API checks. The client's redirect is `http://127.0.0.1:18950/oidc/callback`; the page derives it from its own origin. Staging's TLS certificate comes from Caddy's internal CA: start the server with `NODE_EXTRA_CA_CERTS=<path to Caddy's root certificate>` so Node trusts it, and the browser needs the same root in its trust store. Certificate checks are never turned off.
3. **Production build.** `npm run build` requires `VITE_API_URL` and reads the publication API of the host that serves it; there is no proxy and no fixture fallback.

Data rule: staging reads the publication database, so what the dev proxy shows is real. Screenshots of real data stay under `PGDT_state` and never enter the repository or a pull request.

## Basemap and place names: the demo configuration

The demo is built with both on:

- `VITE_BASEMAP_PMTILES_URL=https://localhost:18443/basemap/japan_20261112_z13.pmtiles`: the self-hosted vector basemap (OpenStreetMap data in Protomaps' tile schema), served by the gateway as a public static file; its tile requests carry no Authorization header. The credit "Protomaps © OpenStreetMap contributors" is on the map in both themes.
- `VITE_PLACE_NAMES_URL=https://cyberjapandata.gsi.go.jp/xyz/optimal_bvmap-v1/optimal_bvmap-v1.pmtiles`: the place names, read from GSI, a public government source (see `docs/design/spec-place-name-layer.md`).

So the claim "no third-party tile host at run time" is about the basemap style only: the style names no host but our own. The place names are GSI's. Wherever the claim is written, it says that.

`npm run build` runs `scripts/fetch-glyphs.mjs` first. It fetches the glyph files (Noto Sans JP, checked against `scripts/glyphs.manifest.json`) into `public/glyphs` when either variable is set, because both layers draw their text from those files on our own host; a build with neither draws no text and fetches nothing. Without the flag the map is the GSI raster, as before. The end-to-end run covers the credit with a flag-on build (`e2e/basemapOn.spec.ts`); the drawn picture needs the real file, so it is a scripted walk (`PGDT_BASEMAP_FILE`, below).

`PGDT_BASEMAP_FILE=<path>` makes the dev and preview servers serve a local PMTiles file at `/basemap/japan.pmtiles` with range requests, for a walk against the real file.

## Scale rehearsal

`npm run test:scale` builds the app and runs it against a production-size synthetic API (5,968 polygons, 8,760 hours, three series per station) on 127.0.0.1, measures the opening view and a scrub of the
time cursor, checks the served geometry for gaps and overlaps, and fails when `e2e-scale/budget.ts` is exceeded. It needs the GPU and is not part of the default run. Results and reasoning:
`PGDT_state/product_engineer/scale_rehearsal.md`.

## Fonts

The control look draws Inter and JetBrains Mono (variable, latin subset; `@fontsource-variable/inter` and `@fontsource-variable/jetbrains-mono`, pinned) and Noto Sans JP (400 and 700; `@fontsource/noto-sans-jp`). All three are licensed under the SIL Open Font License 1.1, which allows bundling and redistribution with the product; their licence files ship in the packages. The two variable fonts are loaded from one latin file each (`src/styles/control.css`), so the build carries two files for them, not the packages' hundred and thirty.

## Licences of what ships

A production build writes `THIRD_PARTY_NOTICES.txt` beside the page (`scripts/thirdPartyNotices.ts`): for every package whose code or font is in the bundle, its name, version, licence and licence text. `@protomaps/basemaps` and `pmtiles` ship no licence file in their npm packages, so their texts are kept in `licenses/` (copied from their repositories, 2026-11-14). `npm run check:build` fails if the file lacks a text for any package.
