// The inactivity timeout: how long a tab may go without member input before its session is let lapse instead of renewed (OWASP Session Management Cheat Sheet, idle
// timeout). Only input counts: a pointer, a key, the wheel, a touch, on this tab's window. Fetches, polling and timers never do, so background work cannot keep an
// unattended session alive. The limit is the realm's `ssoSessionIdleTimeout` (conf/gateway/realm-pgdt.json), which owns it; idle.test.ts fails if the two differ.

/** Seconds without member input after which the session is not renewed: the realm's `ssoSessionIdleTimeout`. */
export const IDLE_LIMIT_S = 28800;

const INPUT = ["pointerdown", "keydown", "wheel", "touchstart"] as const;

let lastInput = Date.now();
const mark = () => void (lastInput = Date.now());
if (typeof window !== "undefined" && typeof window.addEventListener === "function")
  for (const type of INPUT) window.addEventListener(type, mark, { passive: true, capture: true });

/** Milliseconds since the last member input in this tab, or since the page loaded when there has been none. */
export const idleForMs = (now: number = Date.now()) => now - lastInput;
