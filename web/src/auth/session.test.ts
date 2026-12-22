import { setupServer } from "msw/node";
import { afterAll, afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import { createApiData, setTokenProvider } from "@/data/api";
import { leakedIdentifier } from "@/data/identifierGuard";
import { mockHandlers } from "@/data/mockApi";
import { audienceOfToken, authSettings, claimsOf, organisationOf, signinArgs } from "./session";

const b64 = (o: object) => btoa(JSON.stringify(o)).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
const token = (claims: object) => `${b64({ alg: "none" })}.${b64(claims)}.sig`;
const partner = token({ iss: "https://localhost:18443/auth/realms/pgdt", aud: ["pgdt-api"], audience: "partner" });
const internal = token({ aud: ["pgdt-api"], audience: "internal" });

describe("reading the token", () => {
  it("reads the one-value audience claim, and nothing else counts as an audience", () => {
    expect(audienceOfToken(partner)).toBe("partner");
    expect(audienceOfToken(internal)).toBe("internal");
    expect(audienceOfToken(token({ audience: "authenticated" }))).toBe("authenticated");
    expect(audienceOfToken(token({ aud: ["pgdt-api"] }))).toBeNull(); // an account in no group
    expect(audienceOfToken(token({ audience: "public" }))).toBeNull(); // there is no public account
    expect(audienceOfToken(token({ audience: ["internal", "partner"] }))).toBeNull(); // one value only
    expect(audienceOfToken("not-a-token")).toBeNull();
    expect(claimsOf("a.%%%.c")).toEqual({});
  });
  it("reads one organisation from the organization claim, as the API does, and none from any other shape", () => {
    expect(organisationOf(token({ organization: ["acme"] }))).toBe("acme");
    expect(organisationOf(token({ organization: { acme: { id: "1" } } }))).toBe("acme");
    expect(organisationOf(token({ organization: ["acme", "other"] }))).toBeNull(); // several
    expect(organisationOf(token({ organization: [] }))).toBeNull();
    expect(organisationOf(token({ organization: "acme" }))).toBeNull(); // a string is not the mapper's shape
    expect(organisationOf(token({ organization: [" acme"] }))).toBeNull(); // padded
    expect(organisationOf(token({ organisation: ["acme"] }))).toBeNull(); // the claim is Keycloak's spelling
    expect(organisationOf(partner)).toBeNull();
  });
});

describe("the redirect to the identity provider", () => {
  it("asks for the sign-in page in the language the page is read in: Japanese unless ?lang=en", () => {
    expect(signinArgs("/headroom?x=1", "")).toEqual({ state: "/headroom?x=1", ui_locales: "ja" });
    expect(signinArgs("/", "?lang=en")).toEqual({ state: "/", ui_locales: "en" });
    expect(signinArgs("/", "?lang=ja")).toEqual({ state: "/", ui_locales: "ja" });
    expect(signinArgs("/", "?lang=fr")).toEqual({ state: "/", ui_locales: "ja" }); // a language the page does not have is the default, never passed on
    expect(signinArgs("/", "?lang=en&ui_locales=xx").ui_locales).toBe("en"); // nothing but the page's own language reaches the provider
  });
});

describe("the login settings", () => {
  it("are off without an authority, and otherwise code + PKCE for the public client", () => {
    expect(authSettings({}, "https://x", {} as Storage)).toBeNull();
    const s = authSettings(
      { VITE_OIDC_AUTHORITY: "https://localhost:18443/auth/realms/pgdt" },
      "https://localhost:18443",
      {} as Storage,
    )!;
    expect(s).toMatchObject({
      client_id: "pgdt-web",
      response_type: "code",
      scope: "openid",
      redirect_uri: "https://localhost:18443/oidc/callback",
      post_logout_redirect_uri: "https://localhost:18443/",
    });
    expect(s).not.toHaveProperty("client_secret");
    expect(s.automaticSilentRenew).toBe(false); // renewal is the session's decision: only for a member who is there
  });
});

// A stand-in for the gateway and the API: it answers from the audience claim of the bearer token, as the API does, and from nothing else.
describe("the audience comes from the token, and only from the token", () => {
  const MEMBER = "http://127.0.0.1:18970";
  const INTERNAL = "http://127.0.0.1:18971";
  const server = setupServer(...mockHandlers("member", MEMBER), ...mockHandlers("internal", INTERNAL));
  const gateway: typeof fetch = async (input, init) => {
    const req = new Request(input, init);
    const bearer = req.headers.get("Authorization")?.replace(/^Bearer /, "") ?? "";
    const aud = audienceOfToken(bearer);
    if (!aud) return new Response("{}", { status: 401 });
    const target = aud === "internal" ? INTERNAL : MEMBER;
    return fetch(new Request(req.url.replace("http://gateway", target), req));
  };
  beforeAll(() => server.listen({ onUnhandledFrame: "error" }));
  afterAll(() => {
    server.close();
    setTokenProvider(() => null);
  });

  it("a partner token shows the member variant (all content, no identifiers) and an internal token the internal one", async () => {
    const api = createApiData("http://gateway", gateway);
    setTokenProvider(() => partner);
    const m = await api.getBundle();
    expect(m.audience).toBe("member");
    expect(JSON.stringify(m)).toMatch(/flagReason/); // decision 0038: a signed-in member is served the designation and the reason
    expect(await api.getHeadroomMap("load")).not.toBeNull(); // and the load side
    expect(leakedIdentifier(JSON.stringify([m, await api.getBuild()]))).toBeNull(); // never an identifier

    setTokenProvider(() => internal);
    const i = await api.getBundle();
    expect(i.audience).toBe("internal");
    expect(JSON.stringify(i)).toMatch(/flagReason/);
    expect(await api.getHeadroomMap("load")).not.toBeNull();
  });
  it("an address parameter changes nothing: the client has no audience of its own", async () => {
    vi.stubGlobal("window", { location: { search: "?audience=internal", pathname: "/map" } });
    const api = createApiData("http://gateway", gateway);
    setTokenProvider(() => partner);
    expect((await api.getBundle()).audience).toBe("member");
    vi.unstubAllGlobals();
  });
  it("no token is a refusal, not a default audience", async () => {
    const api = createApiData("http://gateway", gateway);
    setTokenProvider(() => null);
    await expect(api.getBundle()).rejects.toThrow();
  });
});

describe("signing out", () => {
  it("shows the account (the name, else the email) and ends the session through the identity provider", async () => {
    vi.resetModules();
    vi.stubGlobal("window", { location: { pathname: "/" }, history: { replaceState() {} } });
    const signoutRedirect = vi.fn(async () => undefined);
    const user = (profile: Record<string, string>) => ({ expired: false, access_token: partner, profile });
    let current = user({ name: "Test User", email: "person@example.org" });
    vi.doMock("oidc-client-ts", () => ({
      WebStorageStateStore: class {},
      UserManager: class {
        events = {
          addUserLoaded() {},
          addUserUnloaded() {},
          addAccessTokenExpiring() {},
          addAccessTokenExpired() {},
        };
        getUser = async () => current;
        signoutRedirect = signoutRedirect;
      },
    }));
    const m = await import("./session");
    const settings = m.authSettings({ VITE_OIDC_AUTHORITY: "https://idp" }, "https://x", {} as Storage)!;
    const s = m.createSession(settings);
    expect(m.getSignedIn()).toBeNull();
    await s.start("/");
    expect(m.getSignedIn()?.account).toBe("Test User");
    await m.getSignedIn()!.signOut();
    expect(signoutRedirect).toHaveBeenCalledTimes(1);
    // With no name the provider's email is the account.
    current = user({ email: "person@example.org" });
    await m.createSession(settings).start("/");
    expect(m.getSignedIn()?.account).toBe("person@example.org");
    vi.doUnmock("oidc-client-ts");
    vi.unstubAllGlobals();
  });
});

describe("an expired session", () => {
  it("clears who is signed in, says it has expired, and signs in again to the page the address names", async () => {
    vi.resetModules();
    const location = { pathname: "/map", search: "?layer=headroom&lang=en&st=AREA_A%2FS01" };
    vi.stubGlobal("window", { location, history: { replaceState() {} } });
    const signinRedirect = vi.fn(async () => undefined);
    let expire = () => undefined as void;
    vi.doMock("oidc-client-ts", () => ({
      WebStorageStateStore: class {},
      UserManager: class {
        events = {
          addUserLoaded() {},
          addUserUnloaded() {},
          addAccessTokenExpiring() {},
          addAccessTokenExpired: (cb: () => void) => void (expire = cb),
        };
        getUser = async () => ({ expired: false, access_token: "a.e30.sig", profile: { name: "Test User" } });
        signinRedirect = signinRedirect;
      },
    }));
    const m = await import("./session");
    const s = m.createSession(m.authSettings({ VITE_OIDC_AUTHORITY: "https://idp" }, "https://x", {} as Storage)!);
    await s.start("/");
    expect(m.getSignedIn()).not.toBeNull();
    expect(m.sessionExpired()).toBe(false);
    // The address moves on after sign-in; signing in again returns to where it stands when the member asks.
    location.search = "?layer=headroom&lang=en&st=AREA_A%2FS01&t=12";
    expire();
    expect(m.getSignedIn()).toBeNull();
    expect(m.sessionExpired()).toBe(true);
    await m.getExpired()!.signIn();
    expect(signinRedirect).toHaveBeenCalledWith({
      state: "/map?layer=headroom&lang=en&st=AREA_A%2FS01&t=12",
      ui_locales: "en",
    });
    vi.doUnmock("oidc-client-ts");
    vi.unstubAllGlobals();
  });
});

describe("renewal before the token expires", () => {
  // A fake UserManager whose stored user holds a refresh token; `expiring()` is oidc-client-ts's accessTokenExpiring. The clock is faked so the idle time is exact.
  async function sessionAt(idleLimitS: number, signinSilent: () => Promise<unknown>) {
    vi.resetModules();
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(0);
    const win = Object.assign(new EventTarget(), {
      location: { pathname: "/map", search: "?lang=en" },
      history: { replaceState() {} },
    });
    vi.stubGlobal("window", win);
    let expiring = () => undefined as void;
    const removeUser = vi.fn(async () => undefined);
    const silent = vi.fn(signinSilent);
    vi.doMock("oidc-client-ts", () => ({
      WebStorageStateStore: class {},
      UserManager: class {
        events = {
          addUserLoaded() {},
          addUserUnloaded() {},
          addAccessTokenExpiring: (cb: () => void) => void (expiring = cb),
          addAccessTokenExpired() {},
        };
        getUser = async () => ({
          expired: false,
          access_token: "a.e30.sig",
          refresh_token: "r",
          profile: { name: "Test User" },
        });
        signinSilent = silent;
        removeUser = removeUser;
      },
    }));
    const m = await import("./session");
    const settings = m.authSettings({ VITE_OIDC_AUTHORITY: "https://idp" }, "https://x", {} as Storage)!;
    await m.createSession(settings, { idleLimitS }).start("/");
    expect(m.getSignedIn()).not.toBeNull();
    return { m, win, expiring: () => expiring(), removeUser, silent };
  }
  const settle = () => new Promise((r) => setTimeout(r, 0));
  afterEach(() => {
    vi.doUnmock("oidc-client-ts");
    vi.useRealTimers();
    vi.unstubAllGlobals();
  });

  it("renews for a member who gave input within the limit", async () => {
    const s = await sessionAt(60, async () => ({}));
    vi.setSystemTime(100_000);
    s.win.dispatchEvent(new Event("keydown"));
    vi.setSystemTime(150_000);
    s.expiring();
    await settle();
    expect(s.silent).toHaveBeenCalledTimes(1);
    expect(s.removeUser).not.toHaveBeenCalled();
    expect(s.m.sessionExpired()).toBe(false);
  });

  it("after the limit with no input, removes the user and says the session has expired", async () => {
    const s = await sessionAt(60, async () => ({}));
    vi.setSystemTime(61_000);
    s.expiring();
    await settle();
    expect(s.silent).not.toHaveBeenCalled();
    expect(s.removeUser).toHaveBeenCalledTimes(1);
    expect(s.m.getSignedIn()).toBeNull();
    expect(s.m.getExpired()).not.toBeNull();
  });

  it("a renewal that fails lapses the session", async () => {
    const s = await sessionAt(60, async () => Promise.reject(new Error("invalid_grant")));
    s.expiring();
    await settle();
    expect(s.silent).toHaveBeenCalledTimes(1);
    expect(s.m.getSignedIn()).toBeNull();
    expect(s.m.sessionExpired()).toBe(true);
  });
});
