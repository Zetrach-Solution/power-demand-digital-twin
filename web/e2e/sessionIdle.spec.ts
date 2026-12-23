import { expect, test, type Page } from "./base";

// An unattended tab is signed out at the inactivity timeout (#1706). The session is created as in sessionExpired.spec.ts, against a stubbed identity provider, with a stored
// user whose token lapses about 2 s later and who holds a refresh token; the stub's token endpoint answers each refresh with a fresh token of about 3 s. Background renewal
// alone must not keep the session alive: with no member input the page lapses once the (shortened) idle limit has passed, and nothing more is sent to the token endpoint.
// While the member keeps typing, the page keeps renewing and stays signed in.
const IDLE_LIMIT_S = 6;

async function startRenewableSession(page: Page) {
  await page.evaluate(async (idleLimitS) => {
    const path = "/src/auth/session.ts";
    const m = await import(/* @vite-ignore */ path);
    const authority = `${location.origin}/idp-stub`;
    const settings = m.authSettings({ VITE_OIDC_AUTHORITY: authority }, location.origin);
    sessionStorage.setItem(
      `oidc.user:${authority}:${settings.client_id}`,
      JSON.stringify({
        access_token: "a.e30.sig",
        refresh_token: "r0",
        token_type: "Bearer",
        scope: "openid",
        profile: { sub: "s", name: "Test User" },
        expires_at: Math.floor(Date.now() / 1000) + 2,
      }),
    );
    await m.createSession(settings, { idleLimitS }).start(location.pathname + location.search);
  }, IDLE_LIMIT_S);
}

async function stubProvider(page: Page) {
  await page.route("**/idp-stub/.well-known/openid-configuration", (r) => {
    const issuer = new URL("/idp-stub", r.request().url()).href;
    return r.fulfill({
      json: { issuer, authorization_endpoint: `${issuer}/auth`, token_endpoint: `${issuer}/token` },
    });
  });
  const refreshes: number[] = [];
  await page.route("**/idp-stub/token", (r) => {
    expect(r.request().postData() ?? "").toContain("grant_type=refresh_token");
    refreshes.push(Date.now());
    return r.fulfill({
      json: {
        access_token: "a.e30.sig",
        refresh_token: `r${refreshes.length}`,
        token_type: "Bearer",
        scope: "openid",
        expires_in: 3,
      },
    });
  });
  return refreshes;
}

const desktopOnly = (project: string) =>
  test.skip(project !== "desktop", "the session's logic is the same on every layout");

test("an idle tab lapses at the inactivity limit, and renews no more after it", async ({ page }, info) => {
  desktopOnly(info.project.name);
  const refreshes = await stubProvider(page);
  await page.goto("/map?layer=headroom&lang=en&st=AREA_A%2FS01");
  await expect(page.getByTestId("map-region")).toBeVisible();
  await expect(page.getByTestId("inspector-name")).toBeVisible();
  await startRenewableSession(page);
  await expect(page.getByTestId("signed-in")).toBeVisible();

  await expect(page.getByTestId("session-expired")).toBeVisible({ timeout: 12_000 });
  await expect(page.getByTestId("signed-in")).toHaveCount(0);
  // What the session fetched goes with it (ASVS 5.0 V14.3.1): no data view stays mounted behind the notice, and the stored sign-in is removed.
  for (const id of ["inspector-frame", "inspector-name", "map-region"])
    await expect(page.getByTestId(id), id).toHaveCount(0);
  await expect(page.getByTestId("frame-main")).toBeEmpty();
  expect(await page.evaluate(() => Object.keys(sessionStorage).filter((k) => k.startsWith("oidc.user:")))).toEqual([]);
  const after = refreshes.length;
  await page.waitForTimeout(4_000);
  expect(refreshes.length, "no renewal after the session lapsed").toBe(after);
});

test("a member at the keyboard keeps the session: renewals go on and no notice appears", async ({ page }, info) => {
  desktopOnly(info.project.name);
  const refreshes = await stubProvider(page);
  await page.goto("/map?lang=en");
  await expect(page.getByTestId("map-region")).toBeVisible();
  await startRenewableSession(page);
  await expect(page.getByTestId("signed-in")).toBeVisible();

  for (let i = 0; i < 6; i++) {
    await page.keyboard.press("Shift");
    await page.waitForTimeout(2_000);
  }
  await expect(page.getByTestId("session-expired")).toHaveCount(0);
  await expect(page.getByTestId("signed-in")).toBeVisible();
  expect(refreshes.length).toBeGreaterThanOrEqual(3);
  expect(refreshes.at(-1)!, "renewing up to the end").toBeGreaterThan(Date.now() - 4_000);
});
