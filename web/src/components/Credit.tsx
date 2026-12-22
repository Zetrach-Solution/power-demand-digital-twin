import { creditParts } from "@/lib/credit";
import { ExternalLink } from "./ExternalLink";

/** A served credit row drawn as text nodes and external links: no HTML string reaches the page. */
export function Credit({ row }: { row: string }) {
  return creditParts(row).map((p, i) =>
    "href" in p ? (
      <ExternalLink key={i} href={p.href}>
        {p.text}
      </ExternalLink>
    ) : (
      p.text
    ),
  );
}
