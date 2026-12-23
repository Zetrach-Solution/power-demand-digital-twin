import type { Lang } from "@/data/types";
import { yearStart } from "@/state/store";

// Hour 0 is 00:00 on the served fiscal year's first day (the bundle's `year`, held in the store: `yearStart`). Times are shown as the data states them (no time-zone shift).
const at = (hour: number) => yearStart() + hour * 3600_000;

export function hourParts(hour: number, lang: Lang) {
  const d = new Date(at(hour));
  const date = new Intl.DateTimeFormat(lang === "ja" ? "ja-JP" : "en-GB", {
    timeZone: "UTC",
    year: "numeric",
    month: "short",
    day: "numeric",
    weekday: "short",
  }).format(d);
  return { date, hh: String(d.getUTCHours()).padStart(2, "0") };
}

/** A calendar date as the language writes it (2024年4月1日, 1 April 2024; cjk-ok: ja-ui). A value that is not a plain date is returned as it came. */
export function longDate(iso: string, lang: Lang): string {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(iso)) return iso;
  return new Intl.DateTimeFormat(lang === "ja" ? "ja-JP" : "en-GB", { timeZone: "UTC", dateStyle: "long" }).format(
    new Date(`${iso}T00:00:00Z`),
  );
}

/**
 * A number as the page writes it, in the language's grouping: at most `digits` decimals, or exactly `digits` when `fixed` (a table column). A value below
 * zero carries the typographic minus (U+2212), and a value that rounds to zero carries no sign ("0.0", never "-0.0"). `signed` writes a change: "+" or "−"
 * off zero, none at zero.
 */
export const nf = (v: number, lang: Lang, digits = 1, fixed = false, signed = false) =>
  new Intl.NumberFormat(lang === "ja" ? "ja-JP" : "en-GB", {
    maximumFractionDigits: digits,
    ...(fixed ? { minimumFractionDigits: digits } : {}),
    signDisplay: signed ? "exceptZero" : "negative",
  })
    .format(v)
    .replace("-", "−");

/**
 * The detail window: the calendar day (or the seven days counted in whole weeks from the year's first day) that holds the cursor.
 * The window stays put while the cursor moves inside it, so each step of the time bar moves the cursor line by a visible distance.
 */
export function detailDomain(cursor: number, size: number, hours: number): [number, number] {
  const from = Math.min(hours - size, Math.floor(cursor / size) * size);
  return [from, from + size - 1];
}

/** Tick labels under a chart window: every six hours with the hour for a day or two, every day with its date for a longer window. */
export function timeTicks(domain: [number, number], lang: Lang): { hour: number; label: string }[] {
  const [from, to] = domain;
  const fmt = new Intl.DateTimeFormat(lang === "ja" ? "ja-JP" : "en-GB", {
    timeZone: "UTC",
    month: "numeric",
    day: "numeric",
  });
  const daily = to - from + 1 > 48;
  const out: { hour: number; label: string }[] = [];
  for (let h = from; h <= to; h += daily ? 24 : 6)
    out.push({ hour: h, label: daily ? fmt.format(at(h)) : `${String(h % 24).padStart(2, "0")}:00` });
  return out;
}

/** A date without the year or the weekday (1 May, 5月1日; cjk-ok: ja-ui): a tick under the time bar's chart, where the axis already places the date in the year. */
function shortDate(hour: number, lang: Lang): string {
  return new Intl.DateTimeFormat(lang === "ja" ? "ja-JP" : "en-GB", {
    timeZone: "UTC",
    month: "short",
    day: "numeric",
  }).format(at(hour));
}

/**
 * The time window's two ends as the window's label writes them (Designer, Zetrach-Solution/power-grid-dt-history#1538): the year once, and an end's hour only where that end is not at midnight. A fiscal year runs
 * from April to March, across a new year, so the year is written: in English at the end ("23 Jun – 10 Jul 2024"), in Japanese on the first date, where the language puts it
 * ("2024年6月23日–7月10日", cjk-ok: ja-ui); a window across the new year writes it on both ends. The start is at midnight when its hour opens a day; the end, an
 * inclusive hour, is at midnight when it closes one. Otherwise that end carries its hour, as its handle's value does ("3 May 11:00 – 10 Jul 2024").
 */
export function windowEnds(window: readonly [number, number], lang: Lang): { from: string; to: string } {
  const [from, to] = window;
  const year = (h: number) => new Date(at(h)).getUTCFullYear();
  const both = year(from) !== year(to);
  const date = (h: number, withYear: boolean) =>
    new Intl.DateTimeFormat(lang === "ja" ? "ja-JP" : "en-GB", {
      timeZone: "UTC",
      ...(withYear ? { year: "numeric" } : {}),
      month: "short",
      day: "numeric",
    }).format(at(h));
  const hh = (h: number) => `${String(h % 24).padStart(2, "0")}:00`;
  const end = (h: number, withYear: boolean, atMidnight: boolean) =>
    atMidnight ? date(h, withYear) : `${date(h, withYear)} ${hh(h)}`;
  const yearOnFrom = both || lang === "ja";
  const yearOnTo = both || lang !== "ja";
  return { from: end(from, yearOnFrom, from % 24 === 0), to: end(to, yearOnTo, (to + 1) % 24 === 0) };
}

/** The served year's twelve month starts, each its hour of the year and its month as the language writes it short, as the time bar's month ticks do. */
export function monthStarts(lang: Lang): { hour: number; label: string }[] {
  const fmt = new Intl.DateTimeFormat(lang === "ja" ? "ja-JP" : "en-GB", { timeZone: "UTC", month: "short" });
  const start = new Date(yearStart());
  return Array.from({ length: 12 }, (_, m) => {
    const first = Date.UTC(start.getUTCFullYear(), start.getUTCMonth() + m, 1);
    return { hour: (first - start.getTime()) / 3600_000, label: fmt.format(first) };
  });
}

/**
 * The labels under the time bar's chart for a window. The whole year, or any window over two months, is labelled by month starts; a window over two days by
 * dates a whole number of days apart (eight labels at most); a window of two days or less every six hours, with the date at midnight.
 */
export function windowTicks(domain: readonly [number, number], lang: Lang): { hour: number; label: string }[] {
  const [from, to] = domain;
  const hours = to - from + 1;
  const out: { hour: number; label: string }[] = [];
  if (hours > 62 * 24) return monthStarts(lang).filter((m) => m.hour >= from && m.hour <= to);
  if (hours <= 48) {
    for (let h = Math.ceil(from / 6) * 6; h <= to; h += 6)
      out.push({ hour: h, label: h % 24 === 0 ? shortDate(h, lang) : `${String(h % 24).padStart(2, "0")}:00` });
    return out;
  }
  const step = 24 * Math.max(1, Math.ceil(hours / 24 / 8));
  for (let h = Math.ceil(from / 24) * 24; h <= to; h += step) out.push({ hour: h, label: shortDate(h, lang) });
  return out;
}
