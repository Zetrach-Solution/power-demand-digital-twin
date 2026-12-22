import { PRODUCT_MARK } from "./Mark";

/** The browser tab's title (WCAG 2.2 SC 2.4.2): the page's name, then the product mark; the mark alone where there is no page name. */
export function documentTitle(page: string): string {
  return page ? `${page} · ${PRODUCT_MARK}` : PRODUCT_MARK;
}
