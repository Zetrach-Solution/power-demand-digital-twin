import type { QueryClient } from "@tanstack/react-query";
import { UserManager, WebStorageStateStore, type UserManagerSettings } from "oidc-client-ts";
import { setTokenProvider } from "@/data/api";
import { atOrigin } from "@/lib/origin";
import { langFromSearch } from "@/i18n";
import { IDLE_LIMIT_S, idleForMs } from "./idle";

// Login against the gateway's identity provider: authorization code with PKCE (S256), a public client, no secret. The access token is sent to the
// API as a bearer token. The audience is a claim of that token and the API decides what it means; the page never takes an audience from the
// address, a parameter or a switch. (Details of the gateway: PGDT_state/control_plane/gateway_client_for_web.md.)

export type TokenAudience = "internal" | "authenticated" | "partner";
const AUDIENCES: readonly string[] = ["internal", "authenticated", "partner"];

/**
 * The claims this page reads from a token. It reads them to show who is signed in and to check an ID token's claims (`idTokenFault`); it never verifies a signature:
 * the gateway and the API do, and an ID token comes straight from the token endpoint over TLS (OpenID Connect Core §3.1.3.7, point 6).
 */
export function claimsOf(accessToken: string): Record<string, unknown> {
  const part = accessToken.split(".")[1];
  if (!part) return {};
  try {
    const bytes = Uint8Array.from(atob(part.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));
    return JSON.parse(new TextDecoder().decode(bytes)) as Record<string, unknown>;
  } catch {
    return {};
  }
}

/** The token's `audience` claim: one string. A token without it, or with another value, has no audience and the API refuses it. */
export function audienceOfToken(accessToken: string): TokenAudience | null {
  const a = claimsOf(accessToken)["audience"];
  return typeof a === "string" && AUDIENCES.includes(a) ? (a as TokenAudience) : null;
}

/**
 * The one organisation the token's `organization` claim names (Keycloak's spelling), as the API reads it (dt/api/tokens.py, `organisation_from_claims`): a list of
 * aliases or a map keyed by alias, with exactly one alias. Null otherwise. It only decides whether the What-if tab is drawn; the API decides what a run may read.
 */
export function organisationOf(accessToken: string): string | null {
  const v = claimsOf(accessToken)["organization"];
  const aliases = Array.isArray(v) ? v : v && typeof v === "object" ? Object.keys(v) : [];
  const [alias] = aliases;
  return aliases.length === 1 && typeof alias === "string" && alias !== "" && alias.trim() === alias ? alias : null;
}

/** Clock skew allowed on an ID token's `exp`: the API's own `LEEWAY_SECONDS` (dt/api/tokens.py); session.test.ts fails if the two differ. */
export const LEEWAY_S = 30;

/**
 * Why an ID token must be refused, or null (OpenID Connect Core §3.1.3.7): it has no claims, `iss` is not the authority, `aud` does not name this client, a token for
 * several audiences was not issued to this client (`azp`), or `exp` is missing or past (with `leewayS` of clock skew). oidc-client-ts checks `sub` and the nonce.
 * The word is the page's own; no claim is logged or shown.
 */
export function idTokenFault(
  idToken: string | undefined,
  { issuer, clientId }: { issuer: string; clientId: string },
  nowS: number,
  leewayS: number,
): string | null {
  const c = idToken ? claimsOf(idToken) : {};
  if (Object.keys(c).length === 0) return "payload";
  if (c["iss"] !== issuer) return "iss";
  const aud = c["aud"];
  const auds = Array.isArray(aud) ? aud : [aud];
  if (!auds.includes(clientId)) return "aud";
  if (auds.length > 1 && c["azp"] !== clientId) return "azp";
  const exp = c["exp"];
  if (typeof exp !== "number" || exp < nowS - leewayS) return "exp";
  return null;
}

/** A fresh nonce for one sign-in redirect: 16 random bytes, base64url (OpenID Connect Core §15.5.2). oidc-client-ts keeps it with the sign-in state and compares it. */
function newNonce(): string {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return btoa(String.fromCharCode(...bytes))
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

export interface AuthEnv {
  VITE_OIDC_AUTHORITY?: string;
  VITE_OIDC_CLIENT_ID?: string;
}

/** Null when no identity provider is configured: the page then runs on fixtures or an unauthenticated stand-in, as in development. */
export function authSettings(
  env: AuthEnv,
  origin: string,
  store: Storage = window.sessionStorage,
): UserManagerSettings | null {
  if (!env.VITE_OIDC_AUTHORITY) return null;
  return {
    // A path ("/auth/realms/pgdt") is taken against the page's origin: the client compares the authority with the issuer the provider names, which is absolute.
    authority: atOrigin(env.VITE_OIDC_AUTHORITY, origin),
    client_id: env.VITE_OIDC_CLIENT_ID || "pgdt-web",
    redirect_uri: `${origin}/oidc/callback`,
    post_logout_redirect_uri: `${origin}/`,
    response_type: "code",
    scope: "openid",
    // The token lives in this tab only: a closed tab is a signed-out tab, and no token is written where another page could read it.
    userStore: new WebStorageStateStore({ store }),
    // Renewal is the session's own decision (createSession): only for a member who has given input within the inactivity timeout, so an unattended tab lapses.
    automaticSilentRenew: false,
  };
}

export interface SignedIn {
  account: string | null;
  /** The token's one organisation (`organisationOf`); absent or null for an account with none, which runs no scenario. */
  organisation?: string | null;
  signOut: () => Promise<void>;
}
/** Who is signed in, once the login has finished; null on fixtures. The header reads it (useSyncExternalStore) to show a signed-in line and a sign-out control. */
let signedIn: SignedIn | null = null;
const signedInListeners = new Set<() => void>();
export const getSignedIn = () => signedIn;
export const subscribeSignedIn = (l: () => void) => {
  signedInListeners.add(l);
  return () => void signedInListeners.delete(l);
};
export function setSignedIn(v: SignedIn | null) {
  signedIn = v;
  signedInListeners.forEach((l) => l());
}

/**
 * Set once the session could not be renewed: the header says so and offers `signIn`, which goes to the identity provider and comes back to the page the address names.
 * Read with useSyncExternalStore.
 */
export interface Expired {
  signIn: () => Promise<void>;
}
let expired: Expired | null = null;
const listeners = new Set<() => void>();
const setExpired = (v: Expired | null) => {
  expired = v;
  listeners.forEach((l) => l());
};
export const subscribeExpired = (l: () => void) => {
  listeners.add(l);
  return () => void listeners.delete(l);
};
export const sessionExpired = () => expired !== null;
export const getExpired = () => expired;

/**
 * Purges what the page fetched under a session once it ends (ASVS 5.0 V14.3.1): in-flight requests are cancelled and the query cache is emptied, as TanStack Query's docs
 * give for logout, without waiting for the server. Returns the unsubscribe; the app runs it once, under its QueryClientProvider.
 */
export function purgeOnExpiry(client: Pick<QueryClient, "cancelQueries" | "clear">) {
  return subscribeExpired(() => {
    if (!expired) return;
    void client.cancelQueries();
    client.clear();
  });
}

/**
 * What the redirect to the identity provider carries: where to return to, and the language the person is reading the page in (`ui_locales`, which the provider uses for
 * its own sign-in page). The language is the page's own: ?lang= in the address, Japanese when there is none. It is a display hint and decides nothing about access.
 * Each redirect also carries a new nonce, which the ID token must bring back.
 */
export function signinArgs(returnTo: string, search: string) {
  return { state: returnTo, ui_locales: langFromSearch(search), nonce: newNonce() };
}

/**
 * True when the identity provider sent the person back to /oidc/callback with an OIDC error (`?error=`): an expired login page, a refused request, anything. The code and the
 * provider's description are never shown (the description is the provider's own text, and it is the address's, not ours); the page says one sentence and offers to sign in again.
 */
export function callbackFailed(pathname: string, search: string): boolean {
  return pathname === "/oidc/callback" && new URLSearchParams(search).has("error");
}

export interface Session {
  /** Finishes a returning redirect, else uses the stored sign-in, else goes to the identity provider. Resolves when a token is held. */
  start(returnTo: string): Promise<{ audience: TokenAudience | null; email: string | null }>;
  signOut(): Promise<void>;
  /** Goes to the identity provider afresh, from the failed callback: the front page, in the language the address carries. */
  restart(search: string): Promise<void>;
}

/**
 * Why the page could not sign in. "refused": the identity provider sent the person back with an error, or the returning redirect could not be finished.
 * "unreachable": the provider did not answer when the page went to it (it is down, or a gateway in front of it answers 502).
 */
export type SignInFailure = "refused" | "unreachable";

/** Signs in and resolves null, or resolves why it could not. It never rejects, so the page ends on the app or on the sign-in-failed page, never on a blank one. */
export async function signIn(
  session: Pick<Session, "start">,
  pathname: string,
  search: string,
): Promise<SignInFailure | null> {
  if (callbackFailed(pathname, search)) return "refused";
  try {
    await session.start(pathname + search);
    return null;
  } catch {
    return pathname === "/oidc/callback" ? "refused" : "unreachable";
  }
}

export function createSession(
  settings: UserManagerSettings,
  { idleLimitS = IDLE_LIMIT_S }: { idleLimitS?: number } = {},
): Session {
  const manager = new UserManager(settings);
  // Whether the user held has a refresh token: without one, signinSilent would fall back to a hidden frame, so the token is left to expire instead.
  let refreshable = false;
  // The ID token held now: a renewal whose answer carried none keeps it (oidc-client-ts copies it over), and only a new one is checked.
  let idToken: string | undefined;
  const fault = (t: string | undefined) =>
    idTokenFault(t, { issuer: settings.authority, clientId: settings.client_id }, Date.now() / 1000, LEEWAY_S);
  const hold = (token: string | null) => setTokenProvider(() => token);
  manager.events.addUserLoaded((u) => {
    refreshable = Boolean(u.refresh_token);
    idToken = u.id_token;
    hold(u.access_token);
  });
  manager.events.addUserUnloaded(() => hold(null));
  // Re-authentication in place: the signed-in line goes, and signing in again returns to the deep link (station, layer, hour) the address carries at that moment.
  const lapse = () => {
    hold(null);
    setSignedIn(null);
    setExpired({
      signIn: () => {
        const { pathname, search } = window.location;
        return manager.signinRedirect(signinArgs(pathname + search, search));
      },
    });
  };
  // The one end of a session: the stored user, with its refresh token, leaves the tab's storage first, and then the session lapses, which purges the page (purgeOnExpiry).
  const end = () => {
    refreshable = false;
    return manager.removeUser().then(lapse, lapse);
  };
  // Before each expiry: renew for a member who has given input within the inactivity timeout; otherwise end the session here, so background renewal never
  // defeats the identity provider's own idle timeout.
  manager.events.addAccessTokenExpiring(() => {
    if (idleForMs() > idleLimitS * 1000) void end();
    else if (refreshable) {
      const before = idToken;
      manager
        .signinSilent()
        .then((u) => (u?.id_token && u.id_token !== before && fault(u.id_token) ? end() : undefined))
        .catch(end);
    }
  });
  manager.events.addAccessTokenExpired(() => void end());
  const session: Session = {
    async start(returnTo) {
      const returning = window.location.pathname === "/oidc/callback";
      const user = returning ? await manager.signinCallback() : await manager.getUser();
      // A returning sign-in is checked before anything is shown: a refused ID token leaves no stored user, and `signIn` resolves "refused".
      if (returning && user && fault(user.id_token)) {
        await manager.removeUser();
        throw new Error("the ID token was refused");
      }
      if (user && !user.expired) {
        refreshable = Boolean(user.refresh_token);
        idToken = user.id_token;
        hold(user.access_token);
        if (returning) window.history.replaceState(null, "", (user.state as string | undefined) ?? "/");
        // {account} is the name the identity provider returns, or its email when there is no name.
        const email = (user.profile["email"] as string | undefined) ?? null;
        const account = (user.profile["name"] as string | undefined) ?? email;
        setSignedIn({
          account,
          organisation: organisationOf(user.access_token),
          signOut: () => session.signOut(),
        });
        return { audience: audienceOfToken(user.access_token), email };
      }
      await manager.signinRedirect(signinArgs(returnTo, window.location.search));
      return new Promise(() => undefined); // the page is leaving
    },
    async restart(search) {
      window.history.replaceState(null, "", "/");
      await manager.signinRedirect(signinArgs("/", search));
    },
    // The page is purged before it leaves, so a redirect that never leaves (the provider cannot be reached) leaves nothing of the session behind. The ID token is read
    // first: the provider's end-session request still names whom it signs out.
    async signOut() {
      const user = await manager.getUser();
      await end();
      await manager.signoutRedirect({ id_token_hint: user?.id_token });
    },
  };
  return session;
}
