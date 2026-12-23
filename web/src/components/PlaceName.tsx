import { nameLang } from "@/lib/nameLang";

/**
 * A station's or a municipality's name as the register writes it, tagged with its own language (`nameLang`) in both interface languages, so a screen reader says a Japanese
 * name with a Japanese voice (WCAG 2.2 SC 3.1.2). The one place that decides the attribute: no call site types it.
 */
export function PlaceName({ text, className }: { text: string; className?: string }) {
  return (
    <span lang={nameLang(text)} className={className}>
      {text}
    </span>
  );
}
