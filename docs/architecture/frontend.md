# Components: the front end

The C4 components of the web application (`web/`, React 19 and Vite, running in the browser), one level below the containers of [`docs/ARCHITECTURE.md`](../ARCHITECTURE.md) section 1. Every component names the files under `web/src/` it is drawn from. A pull request that adds, removes or renames one of these components updates this table, and the component in [`model.yaml`](model.yaml) that the view below is drawn from, in the same pull request.

![PGDT web app components, C4 level 3](diagrams/c4_l3_web_components.svg)

The view groups the table's rows: the data chooser is drawn inside the generated client (it picks the client or the fixtures), and the
map view stands for the map stack: MapLibre GL draws the vector basemap from one self-hosted PMTiles file (served by the gateway at
`/basemap`, read by HTTP range requests through the `pmtiles://` protocol, `lib/pmtilesProtocol.ts`), and deck.gl draws the
stations over it as a MapLibre overlay (`@deck.gl/mapbox`). Without a PMTiles URL the build falls back to GSI's pale raster tiles.

| Component | Files under `web/src/` | What it does |
|---|---|---|
| **Bootstrap and sign-in** | `main.tsx`, `auth/session.ts` | oidc-client-ts, code + PKCE; the login redirect goes to Keycloak (`/auth`, realm pgdt); provides the token to the client; renders the gate |
| **Gate and router** | `App.tsx`, `modules.ts` | Waits for the key numbers; routes and redirects; builds i18n from the copy and the key numbers |
| **i18n** | `i18n/index.ts`, `i18n/kn.ts` | i18next; ja by default, en; `{kn:}` figures resolved |
| **Shell** | `shell/ControlPage`, `ControlCanvas`, `ControlFrame`, `StatusBar`, `registry.ts` | The frame the pages are drawn in; views plug into its slots through the registry |
| **Navigation** | `shell/Rail.tsx`, `modules.ts` | The module rail (Overview, Map, Data, Documentation); the old routes' redirects |
| **Pages** | `pages/` | `/` Overview, `/map` MapPage (lazy), `/data`, `/monitoring/*`, `/docs/*`; place the regions |
| **Regions** | `regions/` | MapRegion, TimeRegion (time dock), InspectorFrame + FunctionRegion (panel), NetScope, `headroom/*` |
| **Map view** | `components/MapView.tsx` | MapLibre, deck.gl, PMTiles basemap; drawn by the regions |
| **State** | `state/store.ts`, `url.ts`, `useUrlSync.ts` | zustand; the shareable part in the URL |
| **Data hooks** | `data/hooks.ts` | TanStack Query; used by the pages and the regions |
| **Data chooser** | `data/index.ts` | The API when `VITE_API_URL` is set, else fixtures |
| **Generated client** | `data/api.ts`, `data/schema.d.ts` | openapi-fetch; GET JSON from the API (`/api/v1/*`) with the bearer token |

Outside the web app: the product copy (`docs/product/copy/*.md`) enters the gate at build time through `virtual:published-copy`, and the OpenAPI contract (`dt/api/openapi.yaml`) generates the client through `npm run gen:api` (openapi-typescript).

- **The words on the page** come from the product copy in `docs/product/copy/*.md`, read at build time through the Vite plugin `published-copy` (`web/vite.config.ts`, `web/scripts/publishedCopy.ts`) into `virtual:published-copy`; the gate builds the i18next instance from it and the key numbers (`/v1/key-numbers`), and `{kn:...}` placeholders are resolved once (`web/src/i18n/kn.ts`). The served copy (`/v1/copy`) does not override a row.
- **The client** is generated from the API's contract: `npm run gen:api` runs openapi-typescript over `dt/api/openapi.yaml` into `web/src/data/schema.d.ts`, and `npm run check:schema` fails when the two differ.
- **Server data stays in TanStack Query** (`web/src/data/hooks.ts`); the shared view state (time cursor, window, selection, layers) is the zustand store (`web/src/state/store.ts`), and its shareable part is mirrored in the address (`web/src/state/url.ts`, `useUrlSync.ts`).
