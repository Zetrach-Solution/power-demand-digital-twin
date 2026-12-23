import { expect, test, type Page } from "./base";

// A tab left open past the token's life (#1665). The page's session is the module `@/auth/session`, created here against a stubbed identity provider with a stored user whose
// token lapses about 2 s later, as oidc-client-ts keeps it in the tab's sessionStorage. oidc-client-ts's own timer then fires `accessTokenExpired`: the header must say the
// session has expired, drop the stale signed-in line, and offer "Sign in again", which goes to the provider with the deep link in the sign-in state.
const DEEP = (lang: string) => `/map?layer=headroom&lang=${lang}&st=AREA_A%2FS01`;

async function startExpiringSession(page: Page) {
  await page.evaluate(async () => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    const authority = `${location.origin}/idp-stub`;
    const settings = {
      ...m.authSettings({ VITE_OIDC_AUTHORITY: authority }, location.origin),
      automaticSilentRenew: false,
    };
    sessionStorage.setItem(
      `oidc.user:${authority}:${settings.client_id}`,
      JSON.stringify({
        access_token: "a.e30.sig",
        token_type: "Bearer",
        scope: "openid",
        profile: { sub: "s", name: "Test User" },
        expires_at: Math.floor(Date.now() / 1000) + 2,
      }),
    );
    await m.createSession(settings).start(location.pathname + location.search);
  });
}

for (const lang of ["en", "ja"] as const)
  test(`an expired session drops the signed-in line and signs in again to the same page: ${lang}`, async ({
    page,
  }, info) => {
    test.skip(info.project.name === "tablet", "desktop and phone cover the two header layouts");
    await page.route("**/idp-stub/.well-known/openid-configuration", (r) => {
      const issuer = new URL("/idp-stub", r.request().url()).href;
      return r.fulfill({
        json: { issuer, authorization_endpoint: `${issuer}/auth`, token_endpoint: `${issuer}/token` },
      });
    });
    const authRequests: string[] = [];
    await page.route("**/idp-stub/auth**", (r) => {
      authRequests.push(r.request().url());
      return r.fulfill({ contentType: "text/html", body: "<p>identity provider stub</p>" });
    });
    await page.goto(DEEP(lang));
    await expect(page.getByTestId("map-region")).toBeVisible();
    await expect(page.getByTestId("inspector-name")).toBeVisible();
    await startExpiringSession(page);
    await expect(page.getByTestId("signed-in")).toBeVisible();

    await expect(page.getByTestId("session-expired")).toBeVisible({ timeout: 15_000 });
    await expect(page.getByTestId("signed-in")).toHaveCount(0);
    // What the session fetched goes with it (ASVS 5.0 V14.3.1): no data view stays mounted behind the notice, and the stored sign-in is removed.
    for (const id of ["inspector-frame", "inspector-name", "map-region"])
      await expect(page.getByTestId(id), id).toHaveCount(0);
    await expect(page.getByTestId("frame-main")).toBeEmpty();
    expect(await page.evaluate(() => Object.keys(sessionStorage).filter((k) => k.startsWith("oidc.user:")))).toEqual(
      [],
    );
    await expect(page.getByTestId("session-sign-in")).toBeVisible();
    // Nothing is clipped: on a phone the notice and its control are whole inside the window, as on a wide screen.
    const width = page.viewportSize()!.width;
    for (const id of ["session-expired", "session-sign-in"]) {
      const box = (await page.getByTestId(id).boundingBox())!;
      expect(box.x, id).toBeGreaterThanOrEqual(0);
      expect(box.x + box.width, id).toBeLessThanOrEqual(width + 0.5);
    }

    // The deep link is the address as it stands when the member signs in again: the page adds the hour and the tab to the one it was opened on.
    const deepLink = await page.evaluate(() => location.pathname + location.search);
    expect(deepLink).toMatch(/^\/map\?layer=headroom&lang=(en|ja)&.*st=AREA_A%2FS01/);
    await page.getByTestId("session-sign-in").click();
    await expect.poll(() => authRequests.length).toBeGreaterThan(0);
    const auth = new URL(authRequests[0]!);
    expect(auth.searchParams.get("ui_locales")).toBe(lang);
    const id = auth.searchParams.get("state")!;
    const stored = await page.evaluate((k) => localStorage.getItem(`oidc.${k}`), id);
    expect(JSON.parse(stored ?? "{}").data).toBe(deepLink);
  });
