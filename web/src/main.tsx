import { QueryClient, QueryClientProvider, useQueryClient } from "@tanstack/react-query";
import { StrictMode, useEffect } from "react";
import { createRoot } from "react-dom/client";
import "@fontsource/noto-sans-jp/400.css";
import "@fontsource/noto-sans-jp/700.css";
import "./styles/index.css";
import App from "./App";
import { SignInFailed } from "./auth/SignInFailed";
import { authSettings, createSession, purgeOnExpiry, signIn, type AuthEnv } from "./auth/session";
import { langFromSearch } from "./i18n";

const queryClient = new QueryClient({ defaultOptions: { queries: { retry: 1, refetchOnWindowFocus: false } } });

/** When a session ends, however it was created, the cache of what it fetched is purged (purgeOnExpiry). */
function PurgeOnExpiry() {
  const client = useQueryClient();
  useEffect(() => purgeOnExpiry(client), [client]);
  return null;
}

// With an identity provider configured the page signs in first and renders only once it holds a token. The audience is whatever the API serves
// that token; nothing here chooses one.
async function main() {
  const settings = authSettings(import.meta.env as AuthEnv, window.location.origin);
  const root = createRoot(document.getElementById("root")!);
  if (settings) {
    const session = createSession(settings);
    const { pathname, search } = window.location;
    // A returning redirect that carries an error or cannot be finished, and an identity provider that does not answer, each end on one sentence and a way to
    // sign in again, never on a blank page. After a refusal the person starts afresh from the front page; after no answer the page tries the same address again.
    const failure = await signIn(session, pathname, search);
    if (failure)
      return root.render(
        <StrictMode>
          <SignInFailed
            lang={langFromSearch(search)}
            reason={failure}
            onRetry={failure === "unreachable" ? () => window.location.reload() : () => void session.restart(search)}
          />
        </StrictMode>,
      );
  }
  root.render(
    <StrictMode>
      <QueryClientProvider client={queryClient}>
        <PurgeOnExpiry />
        <App />
      </QueryClientProvider>
    </StrictMode>,
  );
}
void main();
