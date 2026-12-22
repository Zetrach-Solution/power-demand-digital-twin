import type { ReactNode } from "react";

const ALLOWED = new Set(["https:", "http:"]);

/** Whether an address may be a link: an absolute http(s) URL as the WHATWG URL parser reads it. Relative, protocol-relative, unparseable and every other scheme are not. */
export function linkable(href: string): boolean {
  try {
    return ALLOWED.has(new URL(href).protocol);
  } catch {
    return false;
  }
}

/**
 * A link that leaves the site and opens in a new tab (ASVS 5.0 V1.2.2, V3.2.2). The one place that writes `target="_blank"` with `rel="noopener noreferrer"`, and the scheme
 * allow-list for every served address: an address that is not http or https is shown as its label, as plain text, with no anchor.
 */
export function ExternalLink({ href, className, children }: { href: string; className?: string; children: ReactNode }) {
  if (!linkable(href)) return <>{children}</>;
  return (
    <a href={href} target="_blank" rel="noopener noreferrer" className={className}>
      {children}
    </a>
  );
}
