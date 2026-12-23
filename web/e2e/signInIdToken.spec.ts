import { expect, test, type Page } from "./base";

// The page checks the ID token of every sign-in (#1917; OpenID Connect Core 1.0 §3.1.3.7, ASVS 5.0 V10.5.1 and V10.5.4). The whole sign-in runs through the page's own
// entry point, main.tsx, against a stubbed identity provider: the dev server's copy of main.tsx is given an authority, the stub's authorize endpoint answers with a
// redirect to /oidc/callback, and its token endpoint answers the code with an access token and an unsigned ID token whose claims each case sets.
type Claims = (nonce: string | null, issuer: string) => Record<string, unknown>;

const b64 = (o: object) => Buffer.from(JSON.stringify(o)).toString("base64url");
const now = () => Math.floor(Date.now() / 1000);
const good: Claims = (nonce, iss) => ({ iss, aud: "pgdt-web", azp: "pgdt-web", sub: "s", exp: now() + 300, nonce });

async function signInWith(page: Page, claims: Claims) {
  // The page signs in at start-up only when an authority is configured; the e2e build has none, so the served main.tsx is given one.
  await page.route("**/src/main.tsx*", async (r) => {
    const body = await (await r.fetch()).text();
    const patched = body.replace(/import\.meta\.env = \{/, 'import.meta.env = {"VITE_OIDC_AUTHORITY": "/idp-stub", ');
    expect(patched, "the dev server's main.tsx sets import.meta.env").not.toBe(body);
    return r.fulfill({ body: patched, contentType: "text/javascript" });
  });
  await page.route("**/idp-stub/.well-known/openid-configuration", (r) => {
    const issuer = new URL("/idp-stub", r.request().url()).href;
    return r.fulfill({
      json: { issuer, authorization_endpoint: `${issuer}/auth`, token_endpoint: `${issuer}/token` },
    });
  });
  const sent: { nonce: string | null } = { nonce: null };
  await page.route("**/idp-stub/auth?**", (r) => {
    const url = new URL(r.request().url());
    sent.nonce = url.searchParams.get("nonce");
    const state = url.searchParams.get("state")!;
    return r.fulfill({ status: 302, headers: { location: `/oidc/callback?code=c&state=${state}` } });
  });
  await page.route("**/idp-stub/token", (r) => {
    expect(r.request().postData() ?? "").toContain("grant_type=authorization_code");
    const issuer = new URL("/idp-stub", r.request().url()).href;
    return r.fulfill({
      json: {
        access_token: "a.e30.sig",
        id_token: `${b64({ alg: "none" })}.${b64(claims(sent.nonce, issuer))}.sig`,
        token_type: "Bearer",
        scope: "openid",
        expires_in: 300,
      },
    });
  });
  await page.goto("/?lang=en");
  return sent;
}

const storedUsers = (page: Page) =>
  page.evaluate(() => Object.keys(sessionStorage).filter((k) => k.startsWith("oidc.user:")));

const desktopOnly = (project: string) =>
  test.skip(project !== "desktop", "the sign-in is the same on every layout");

test("(a) an ID token from the provider, for this client, in date and with the nonce sent: signed in", async ({
  page,
}, info) => {
  desktopOnly(info.project.name);
  const sent = await signInWith(page, good);
  await expect(page.getByTestId("signed-in")).toBeVisible();
  await expect(page.getByTestId("sign-in-failed")).toHaveCount(0);
  expect(sent.nonce, "the sign-in redirect carries a nonce").toMatch(/^[A-Za-z0-9_-]{22,}$/);
  expect(await page.evaluate(() => location.pathname + location.search)).toBe("/?lang=en");
});

const faults: [string, Claims][] = [
  ["(b) another nonce", (n, iss) => ({ ...good(n, iss), nonce: "replayed-nonce-from-another-sign-in" })],
  ["(c) for another client", (n, iss) => ({ ...good(n, iss), aud: "someone-else", azp: "someone-else" })],
  ["(d) from another issuer", (n, iss) => ({ ...good(n, iss), iss: "https://elsewhere.example/realms/pgdt" })],
  ["(e) already expired", (n, iss) => ({ ...good(n, iss), exp: now() - 3600 })],
];
for (const [name, claims] of faults)
  test(`${name}: the sign-in is refused and nothing is stored`, async ({ page }, info) => {
    desktopOnly(info.project.name);
    await signInWith(page, claims);
    await expect(page.getByTestId("sign-in-failed")).toBeVisible();
    await expect(page.getByTestId("signed-in")).toHaveCount(0);
    expect(await storedUsers(page)).toEqual([]);
  });
