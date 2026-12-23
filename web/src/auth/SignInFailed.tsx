import { PUBLISHED_COPY } from "virtual:published-copy";
import { useEffect } from "react";
import type { Lang } from "@/data/types";
import { Mark, PRODUCT_MARK } from "@/shell/Mark";
import { useShellTheme } from "@/shell/theme";
import type { SignInFailure } from "./session";

const rows = (lang: Lang) => PUBLISHED_COPY["account"]?.[lang] ?? PUBLISHED_COPY["account"]?.["en"] ?? {};

/**
 * What the person sees when sign-in does not finish: the identity provider sends them back to /oidc/callback with an error, for instance after a sign-in page left open until
 * its session expired ("refused"), or the provider does not answer when the page goes to it ("unreachable").
 * It stands outside the app (no copy request, no router): one sentence and one button that starts the sign-in again. The provider's code and description are not shown.
 */
export function SignInFailed({
  lang,
  reason = "refused",
  onRetry,
}: {
  lang: Lang;
  reason?: SignInFailure;
  onRetry: () => void;
}) {
  const r = rows(lang);
  const [theme] = useShellTheme();
  // The page is outside the app, which sets the document's language from the address: say it here too.
  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);
  return (
    <div
      className="flex min-h-screen flex-col bg-bg text-ink"
      data-look="control"
      data-theme={theme}
      data-testid="sign-in-failed"
    >
      <header
        className="flex h-[46px] shrink-0 items-center border-b border-line bg-surface px-3"
        data-testid="frame-top-bar"
      >
        <Mark />
      </header>
      <main className="flex flex-1 flex-col items-center justify-center gap-4 p-6 text-center">
        {/* The page's level-1 heading, for a screen reader: the product's name, which needs no copy row. */}
        <h1 className="sr-only">{PRODUCT_MARK}</h1>
        {/* Balanced lines, and in Japanese a break only between phrases, so the sentence has no one-word last line and no break inside a unit. */}
        <p
          className="max-w-md text-balance text-sm leading-relaxed [word-break:auto-phrase]"
          role="alert"
          data-testid="sign-in-failed-text"
        >
          {reason === "unreachable" ? r["Sign-in unreachable"] : r["Sign-in failed"]}
        </p>
        <button
          type="button"
          onClick={onRetry}
          className="inline-flex h-11 items-center rounded-xs border border-line px-4 text-sm font-medium"
          data-testid="sign-in-again"
        >
          {r["Not signed in, link"]}
        </button>
      </main>
    </div>
  );
}
