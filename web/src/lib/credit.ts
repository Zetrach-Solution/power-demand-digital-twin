export type CreditPart = { text: string } | { text: string; href: string };

/**
 * The map's credit as parts: the served row's one kind of markup, a link `[text](https://...)`, becomes a part with an address; everything else is literal text, rendered as
 * text (so `<b>` stays `<b>`). A link whose address is not https stays as plain text.
 */
export function creditParts(row: string): CreditPart[] {
  const parts: CreditPart[] = [];
  let at = 0;
  for (const m of row.matchAll(/\[([^\]]+)\]\((https:\/\/[^)\s]+)\)/g)) {
    if (m.index > at) parts.push({ text: row.slice(at, m.index) });
    parts.push({ text: m[1]!, href: m[2]! });
    at = m.index + m[0].length;
  }
  if (at < row.length) parts.push({ text: row.slice(at) });
  return parts;
}
