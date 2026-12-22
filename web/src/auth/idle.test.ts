import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";

afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
  vi.resetModules();
});

describe("the inactivity timeout", () => {
  it("is the realm's ssoSessionIdleTimeout, which owns the number", async () => {
    const realm = JSON.parse(readFileSync(join(__dirname, "../../../conf/gateway/realm-pgdt.json"), "utf8")) as {
      ssoSessionIdleTimeout: number;
    };
    const { IDLE_LIMIT_S } = await import("./idle");
    expect(IDLE_LIMIT_S).toBe(realm.ssoSessionIdleTimeout);
  });

  it("counts member input on the window, and nothing else", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(0);
    const win = new EventTarget();
    vi.stubGlobal("window", win);
    const { idleForMs } = await import("./idle");
    vi.setSystemTime(5_000);
    expect(idleForMs()).toBe(5_000); // idle since the page loaded
    for (const type of ["pointerdown", "keydown", "wheel", "touchstart"]) {
      vi.setSystemTime(10_000);
      win.dispatchEvent(new Event(type));
      vi.setSystemTime(12_000);
      expect(idleForMs(), type).toBe(2_000);
      vi.setSystemTime(0);
      win.dispatchEvent(new Event(type));
    }
    vi.setSystemTime(30_000);
    for (const type of ["focus", "visibilitychange", "message", "pointermove"]) win.dispatchEvent(new Event(type));
    expect(idleForMs()).toBe(30_000); // background events are not input
  });
});
