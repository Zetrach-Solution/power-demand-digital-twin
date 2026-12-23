import { X } from "lucide-react";
import { useCallback, useContext, useEffect, useId, useRef, useState, type Ref } from "react";
import { useTranslation } from "react-i18next";
import { Link, useLocation } from "react-router-dom";
import type { LegendMark } from "@/components/MapLegend";
import { useBuild, useReachedShare, useServesDefaultYear } from "@/data/hooks";
import type { Lang } from "@/data/types";
import { langFromSearch } from "@/i18n";
import { builtDate } from "@/lib/caveat";
import { returnFocusTo } from "@/lib/returnFocus";
import {
  complete,
  MAX_CONDITIONS,
  OPERATORS,
  parseArg,
  parseValue,
  QUANTITIES,
  STATISTICS,
  takesArg,
  type Condition,
  type Operator,
  type Quantity,
  type Statistic,
} from "@/lib/screen";
import { useModal } from "@/lib/useModal";
import { useTimeLabel } from "@/lib/useTimeLabel";
import { VARIABLE_ROW } from "@/lib/variables";
import { nf } from "@/lib/time";
import { cn } from "@/lib/utils";
import { useScreenResult } from "@/regions/useScreenResult";
import { useScreen, useScreenUrl } from "@/state/screen";
import { useGrid } from "@/state/store";
import { useDirection } from "@/state/useDirection";
import { useBand } from "./band";
import { useWindowCap } from "./useWindowCap";
import { useScopeLabel } from "./useScopeLabel";
import { StripContext, strip } from "./ToolbarSlot";

const QUANTITY_ROW: Record<Quantity, string> = {
  net: "Scope bar, cell, net flow",
  pv: "Scope bar, cell, PV",
  demand: "Scope bar, cell, total demand",
  headroom: "Scope bar, cell, headroom",
};
// The side is always mid-line in the condition, first or later, so it is the screen's own lower-case row, not the headroom card's.
const SIDE_ROW = {
  reverse: "Screen, side, reverse flow, in condition",
  load: "Screen, side, load, in condition",
} as const;
// One panel is drawn at a time (the toolbar's on a wide screen, the sheet head's on a phone), so the openers in other instances can point at it by one id.
const PANEL_ID = "screen-panel";
const FIELD = "mt-0.5 min-h-11 w-full rounded-ctl border border-line bg-bg px-2 text-sm desk:min-h-9";
const blank = (): Condition => ({
  quantity: "net",
  op: "above",
  value: null,
  high: null,
  statistic: "hour",
  arg: null,
});
const STATISTIC_ROW: Record<Statistic, string> = {
  hour: "Screen, statistic, hour",
  largest: "Screen, statistic, largest",
  smallest: "Screen, statistic, smallest",
  percentile: "Screen, statistic, percentile",
  "hours above": "Screen, statistic, hours above",
};

/**
 * A number the member typed, as the line prints it: grouped as the tag's counts are (99,999), every decimal the member typed kept, and a negative number with the minus sign (U+2212,
 * from `nf`) rather than the hyphen it was typed with.
 */
export const typedNumber = (v: number, lang: Lang) => nf(v, lang, 20);

/**
 * The condition in the product manager's words: direction, statistic, value and unit, as the tag's second line says it. The first condition uses the PM's rows; each later one, the {next} of
 * a joined row, uses its ", next" row, which starts mid-sentence.
 */
export function useConditionLine(): (c: Condition, index: number) => string {
  const { t, i18n } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  const time = useTimeLabel();
  const share = useReachedShare();
  const direction = useDirection();
  return (c, index) => {
    const between = c.op === "between";
    const next = index > 0 ? ", next" : "";
    const nums = between
      ? { low: typedNumber(Math.min(c.value!, c.high!), lang), high: typedNumber(Math.max(c.value!, c.high!), lang) }
      : { value: typedNumber(c.value!, lang) };
    if (c.quantity === "headroom")
      return t(`${between ? "Screen, condition, headroom, between" : "Screen, condition, headroom"}${next}`, {
        // A ", next" row names the quantity itself in English; the Japanese row still takes it.
        quantity: t(QUANTITY_ROW.headroom),
        // The statistic's condition-only form: the line states MW once itself, so the legend's form, which carries "(MW)", would say it twice.
        statistic: t("Screen, statistic, headroom, in condition", { share }),
        side: t(SIDE_ROW[direction]),
        operator: t(`Screen, operator, ${c.op}`),
        ...nums,
      });
    return t(`${between ? "Screen, condition, between" : "Screen, condition"}${next}`, {
      // "Estimated {quantity}" names the series by its in-text row, as the time region's lines do: the PM's own form inside a sentence, never a label lowered in code.
      quantity: t(`Variable, ${VARIABLE_ROW[c.quantity]}, in text`, { ns: "workbench-controls" }),
      statistic: statisticInCondition(c),
      operator: t(`Screen, operator, ${c.op}`),
      // The hours above a value compare a count of hours; every other statistic is in MW.
      unit: c.statistic === "hours above" ? t("Screen, unit, hours") : "MW",
      ...nums,
    });
  };
  /** The statistic as the condition line says it: only "at the selected hour" names the hour; a year statistic never does. */
  function statisticInCondition(c: Condition): string {
    switch (c.statistic) {
      case "hour":
        return t("Screen, statistic, hour, in condition", { hour: time.value });
      case "largest":
        return t("Screen, statistic, largest");
      case "smallest":
        return t("Screen, statistic, smallest");
      case "percentile":
        return t("Screen, statistic, percentile, in condition", { p: String(c.arg) });
      case "hours above":
        return t("Screen, statistic, hours above, in condition", { x: typedNumber(c.arg!, lang) });
    }
  }
}

/**
 * A number field's typed text, which follows the condition it edits. When the condition's number changes from outside (a row above was removed, so this row now holds another condition, or
 * the statistic changed and cleared its number), the text is read from it again; typing never resets it, because what is typed parses to what the condition then holds.
 */
function useTyped(held: number | null, parse: (text: string) => number | null) {
  const [text, setText] = useState(held === null ? "" : String(held));
  const [seen, setSeen] = useState(held);
  if (held !== seen) {
    setSeen(held);
    if (parse(text) !== held) setText(held === null ? "" : String(held));
  }
  return [text, setText] as const;
}

/** The screen's row in the map's key: the ring, and the stations not decided because a value is missing, counted in code. They are in the key, never in the tag. Null while no screen is set. */
export function useScreenLegend(): LegendMark | null {
  const { t, i18n } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  const result = useScreenResult();
  // With no values the map is left as it is with no screen, so the key has no screen row either.
  if (!result || result.noValues) return null;
  return {
    id: "screen",
    inView: true,
    sample: <span className="inline-block h-3 w-3 rounded-full border-2 border-ink" />,
    text: (
      <span data-testid="legend-screen-not-decided">
        {t("Screen, legend, not decided", { k: nf(result.k, lang), total: nf(result.total, lang) })}
      </span>
    ),
  };
}

/**
 * What an invalid number field says under itself (WCAG 2.2 SC 3.3.1 and 3.3.3): the message, its `id` the field's aria-describedby and aria-errormessage while it is shown. Its polite live
 * region stays mounted while the field is, so a screen reader announces the message once, when it appears (SC 4.1.3), never on each keystroke.
 */
function FieldMessage({ id, text, testId }: { id: string; text: string | null; testId: string }) {
  return (
    <div aria-live="polite" data-testid={`${testId}-live`}>
      {text !== null && (
        <p id={id} className="mt-0.5 text-[11px] text-ink" data-testid={testId}>
          {text}
        </p>
      )}
    </div>
  );
}

/** A number field's ARIA attributes: invalid, and pointing at its message, only while what is typed cannot be read. */
const invalidProps = (bad: boolean, id: string) => ({
  "aria-invalid": bad,
  "aria-describedby": bad ? id : undefined,
  "aria-errormessage": bad ? id : undefined,
});

/** One condition's four fields: quantity, statistic, operator and value. No default value: the field is empty until the member types. */
function ConditionRow({ index, c, removable }: { index: number; c: Condition; removable: boolean }) {
  const { t } = useTranslation("workbench");
  const share = useReachedShare();
  const servesDefault = useServesDefaultYear();
  const update = useScreen((s) => s.update);
  const remove = useScreen((s) => s.remove);
  const [low, setLow] = useTyped(c.value, parseValue);
  const [high, setHigh] = useTyped(c.high, parseValue);
  const [arg, setArg] = useTyped(c.arg, (s) => parseArg(c.statistic, s));
  const put = (next: Partial<Condition>) => update(index, { ...c, ...next });
  const invalid = (s: string) => s.trim() !== "" && parseValue(s) === null;
  const argBad = arg.trim() !== "" && parseArg(c.statistic, arg) === null;
  // Several conditions can be open at once, so each message's id is the row's own.
  const id = useId();
  const [argId, lowId, highId] = [`${id}-arg`, `${id}-low`, `${id}-high`];
  const percentile = c.statistic === "percentile";
  const argRow = percentile ? "Screen, statistic, percentile, field" : "Screen, statistic, hours above, field";
  const argInvalidRow = percentile
    ? "Screen, statistic, percentile, invalid"
    : "Screen, statistic, hours above, invalid";
  return (
    <fieldset className="space-y-1.5 rounded-ctl border border-line p-2" data-testid={`screen-condition-${index}`}>
      <div className="flex items-start gap-1">
        <label className="block min-w-0 flex-1">
          <span className="sr-only">{t("Screen, title")}</span>
          <select
            className={FIELD}
            value={c.quantity}
            onChange={(e) => put({ quantity: e.target.value as Quantity })}
            data-testid={`screen-quantity-${index}`}
          >
            {QUANTITIES.map((q) => (
              <option key={q} value={q}>
                {t(QUANTITY_ROW[q])}
              </option>
            ))}
          </select>
        </label>
        {removable && (
          <button
            type="button"
            className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-ctl text-mute hover:text-ink desk:h-9 desk:w-9"
            aria-label={t("Screen, remove")}
            title={t("Screen, remove")}
            onClick={() => remove(index)}
            data-testid={`screen-remove-${index}`}
          >
            <X className="h-4 w-4" aria-hidden="true" />
          </button>
        )}
      </div>
      {/* The statistic: for net flow, PV and total demand a choice of the selected hour or a year statistic of the station's own hours; for headroom the single served screening value,
          which is not a choice. */}
      {c.quantity === "headroom" ? (
        <p className="text-[11px] text-mute" data-testid={`screen-statistic-${index}`}>
          {t("Legend, headroom statistic", { ns: "headroom", share })}
        </p>
      ) : (
        <select
          className={FIELD}
          aria-label={t(STATISTIC_ROW[c.statistic])}
          value={c.statistic}
          onChange={(e) => put({ statistic: e.target.value as Statistic, arg: null })}
          data-testid={`screen-statistic-${index}`}
        >
          {/* A year statistic is served for the default year only (GET /v1/station-statistics takes no `fy`), so on another year it cannot be chosen. */}
          {STATISTICS.map((s) => (
            <option key={s} value={s} disabled={s !== "hour" && !servesDefault}>
              {t(STATISTIC_ROW[s])}
            </option>
          ))}
        </select>
      )}
      {takesArg(c) && (
        <div>
          <label className="block">
            <span className="block text-[11px] text-mute">{t(argRow)}</span>
            <input
              type="text"
              inputMode={percentile ? "numeric" : "decimal"}
              value={arg}
              {...invalidProps(argBad, argId)}
              onChange={(e) => {
                setArg(e.target.value);
                put({ arg: parseArg(c.statistic, e.target.value) });
              }}
              className={FIELD}
              data-testid={`screen-arg-${index}`}
            />
          </label>
          <FieldMessage id={argId} text={argBad ? t(argInvalidRow) : null} testId={`screen-arg-error-${index}`} />
        </div>
      )}
      <select
        className={FIELD}
        aria-label={t("Screen, value")}
        value={c.op}
        onChange={(e) => {
          const op = e.target.value as Operator;
          put({ op, high: op === "between" ? parseValue(high) : null });
        }}
        data-testid={`screen-operator-${index}`}
      >
        {OPERATORS.map((o) => (
          <option key={o} value={o}>
            {t(`Screen, operator, ${o}`)}
          </option>
        ))}
      </select>
      {/* Top-aligned, so a message under one value leaves the other field where it is. */}
      <div className="flex items-start gap-2">
        <div className="min-w-0 flex-1">
          <label className="block">
            <span className="block text-[11px] text-mute">{t("Screen, value")}</span>
            <input
              type="text"
              inputMode="decimal"
              value={low}
              {...invalidProps(invalid(low), lowId)}
              onChange={(e) => {
                setLow(e.target.value);
                put({ value: parseValue(e.target.value) });
              }}
              className={FIELD}
              data-testid={`screen-value-${index}`}
            />
          </label>
          <FieldMessage
            id={lowId}
            text={invalid(low) ? t("Screen, value, invalid") : null}
            testId={`screen-value-error-${index}`}
          />
        </div>
        {c.op === "between" && (
          <div className="min-w-0 flex-1">
            <label className="block">
              <span className="block text-[11px] text-mute">{t("Screen, value, second")}</span>
              <input
                type="text"
                inputMode="decimal"
                value={high}
                {...invalidProps(invalid(high), highId)}
                onChange={(e) => {
                  setHigh(e.target.value);
                  put({ high: parseValue(e.target.value) });
                }}
                className={FIELD}
                data-testid={`screen-high-${index}`}
              />
            </label>
            <FieldMessage
              id={highId}
              text={invalid(high) ? t("Screen, value, invalid") : null}
              testId={`screen-high-error-${index}`}
            />
          </div>
        )}
      </div>
    </fieldset>
  );
}

/**
 * The screen in the map toolbar (docs/design/spec-screening.md): a ghost button that opens the conditions, as a popover or, on a phone, a sheet. While a condition is complete, the strip under the
 * toolbar holds the tag ({n} of {w} substations with a value are within the screen, counted in code from the served values), the condition in words with "Hourly values are not validated." on
 * the same line, and for a headroom condition the card's caveat line and its link. The map marks the stations by the mark rule. There is no list, no order and no rank anywhere in it.
 *
 * `part` places it. "all" is the toolbar's: the button, the panel and the tag. A phone has two places. "button" is the head of the sheet's controls: the Screen button while no screen is set,
 * so the peek stays as it is, and the condition in words once one is. "head" is the sheet's head, under the scope head and over the time row: once a screen is set it holds one screening row,
 * the tag, which opens the conditions and carries the close (the Designer, 2026-11-18: one row in the peek, never two, never a card over the sheet, never in a menu), and it holds the
 * conditions' sheet whenever it is open.
 *
 * The panel is a dialog (the WAI-ARIA APG Dialog pattern, made responsive; WCAG 2.2 SC 2.1.1, 2.4.3, 2.4.11 and 4.1.2), as the info panel is: on a phone the sheet is modal (`useModal` makes
 * the page behind inert, wraps Tab and focuses Close); at tablet and desktop this component's own effect focuses Close on open. Escape closes the panel only, taken by a capture listener as the
 * export panel's is. Close and Escape give the focus back to the control that opened it, which on a phone is in another instance, so it is read when the panel mounts.
 */
export function ScreenControl({ part = "all" }: { part?: "all" | "head" | "button" }) {
  const { t } = useTranslation("workbench");
  const band = useBand();
  const { conditions, mode, add, setMode, clear } = useScreen();
  const open = useScreen((s) => s.panel);
  const setPanel = useScreen((s) => s.setPanel);
  const result = useScreenResult();
  const line = useConditionLine();
  const areas = useGrid((s) => s.areas);
  const slot = useContext(StripContext);
  const live = conditions.filter(complete);
  const set = live.length > 0;
  const phone = band === "phone";
  const titleId = useId();
  // The popover's height is capped at the window's height less its top and 16 px, so its bottom stays in the window; the phone's sheet keeps its own 70% cap.
  const [panelRef, cap] = useWindowCap(open && !phone);
  const [root, setRoot] = useState<HTMLDivElement | null>(null);
  const opener = useRef<HTMLElement | null>(null);
  const screenButton = useRef<HTMLButtonElement>(null);
  const tagOpen = useRef<HTMLButtonElement>(null);
  const closeButton = useRef<HTMLButtonElement>(null);
  const attach = useCallback(
    (el: HTMLDivElement | null) => {
      if (el) {
        const was = document.activeElement;
        opener.current = was instanceof HTMLElement && was !== document.body ? was : null;
      }
      setRoot(el);
      panelRef(el);
    },
    [panelRef],
  );
  // One place keeps the address: the button alone in the sheet's controls does not.
  useScreenUrl(part !== "button");
  const setOpen = (next: boolean | ((was: boolean) => boolean)) =>
    setPanel(typeof next === "function" ? next(useScreen.getState().panel) : next);
  const close = useModal(phone ? root : null, () => {
    setPanel(false);
    returnFocusTo(opener.current, tagOpen.current ?? screenButton.current)?.focus();
  });
  // Focus Close once when the panel opens at tablet or desktop; this effect depends on nothing else, so editing a condition never pulls the focus back.
  useEffect(() => {
    if (root && !phone) closeButton.current?.focus();
  }, [root, phone]);
  useEffect(() => {
    if (!root) return;
    const key = (e: KeyboardEvent) => {
      if (e.key !== "Escape") return;
      // The panel takes this Escape: the tablet's drawer or the phone's sheet behind it stays as it is.
      e.stopPropagation();
      close();
    };
    document.addEventListener("keydown", key, true);
    return () => document.removeEventListener("keydown", key, true);
  }, [phone, root, close]);
  const joined = live
    .map((c, i) => line(c, i))
    .reduce((first, next, i) => (i === 0 ? next : t(`Screen, condition, joined, ${mode}`, { first, next })), "");
  const tagRow = areas.length > 0 ? "Screen, tag, in scope" : "Screen, tag";
  const tagOf = (variant: TagVariant) =>
    set &&
    result && (
      <ScreenTag
        variant={variant}
        open={open}
        result={result}
        tagRow={tagRow}
        joined={joined}
        headroom={live.some((c) => c.quantity === "headroom")}
        openRef={tagOpen}
        onOpen={() => setOpen((o) => !o)}
        onClose={() => {
          clear();
          setOpen(false);
        }}
      />
    );
  const button = (
    <button
      ref={screenButton}
      type="button"
      className={cn(
        "inline-flex min-h-11 items-center rounded-ctl border px-2 text-sm hover:text-ink desk:min-h-8",
        set ? "border-accent font-medium text-ink" : "border-transparent text-mute",
      )}
      aria-expanded={open}
      aria-haspopup="dialog"
      aria-controls={open ? PANEL_ID : undefined}
      onClick={() => {
        if (!open && conditions.length === 0) add(blank());
        setOpen((o) => !o);
      }}
      data-testid="screen-button"
    >
      {t("Screen, button")}
    </button>
  );
  // The phone's sheet controls: the Screen button while no screen is set; once one is, the condition in words and, for headroom, the card's caveat, which the peek's one row leaves out.
  if (part === "button") return set ? tagOf("statement") : <div data-testid="screen">{button}</div>;
  // The phone's head: nothing at all until a screen is set or the conditions are open, so the peek is the height it was.
  if (part === "head" && !set && !open) return null;
  // On a phone, once a screen is set, its one row in the peek is the tag, which opens the conditions; the Screen button is not drawn beside it.
  const phoneHead = phone && part === "head";
  return (
    <div className={phone ? undefined : "md:relative"} data-testid="screen">
      {!phoneHead && button}
      {open && (
        // The heading with "Remove the screen", the mode and "Add condition" stay in view; only the conditions scroll, inside the popover, once they are taller than its cap.
        <div
          id={PANEL_ID}
          ref={attach}
          role="dialog"
          aria-modal={phone ? "true" : undefined}
          aria-labelledby={titleId}
          className={cn(
            "z-30 flex flex-col gap-2 border border-line bg-surface p-3 text-xs shadow-float",
            phone
              ? "fixed inset-x-0 bottom-0 max-h-[70vh] rounded-t-ctl"
              : "absolute left-0 top-full mt-1 w-[360px] max-w-[calc(100vw-1.5rem)] rounded-ctl",
          )}
          style={cap === null ? undefined : { maxHeight: cap }}
          data-testid="screen-panel"
          data-sheet={phone ? "true" : "false"}
        >
          <div className="flex shrink-0 items-center justify-between gap-2">
            {/* The dialog is named by its heading, so the title is read once. */}
            <h2 id={titleId} className="text-sm font-medium">
              {t("Screen, title")}
            </h2>
            <button
              ref={closeButton}
              type="button"
              className="inline-flex h-11 w-11 items-center justify-center rounded-ctl text-mute hover:text-ink desk:h-8 desk:w-8"
              aria-label={t("Screen, close")}
              onClick={close}
              data-testid="screen-panel-close"
            >
              <X className="h-4 w-4" aria-hidden="true" />
            </button>
          </div>
          {conditions.length > 1 && (
            <div className="flex shrink-0 gap-3" role="radiogroup" data-testid="screen-mode">
              {(["all", "any"] as const).map((m) => (
                <label key={m} className="inline-flex min-h-11 items-center gap-1.5 desk:min-h-8">
                  <input
                    type="radio"
                    name="screen-mode"
                    checked={mode === m}
                    onChange={() => setMode(m)}
                    data-testid={`screen-mode-${m}`}
                  />
                  {t(`Screen, mode, ${m}`)}
                </label>
              ))}
            </div>
          )}
          <div className="-mx-3 min-h-0 flex-1 space-y-2 overflow-y-auto px-3" data-testid="screen-conditions">
            {conditions.map((c, i) => (
              <ConditionRow key={i} index={i} c={c} removable={conditions.length > 1} />
            ))}
          </div>
          {conditions.length < MAX_CONDITIONS && (
            <button
              type="button"
              className="inline-flex min-h-11 shrink-0 items-center self-start underline desk:min-h-9"
              onClick={() => add(blank())}
              data-testid="screen-add"
            >
              {t("Screen, add")}
            </button>
          )}
        </div>
      )}
      {phoneHead ? tagOf("row") : !phone && set && strip(slot, tagOf("strip"))}
    </div>
  );
}

/** The tag's second line: the joined condition as one sentence, then the page's own "Hourly values are not validated.", a space apart in English and run on in Japanese. */
function useConditionSentence(joined: string): string {
  const { t, i18n } = useTranslation("workbench");
  return `${t("Screen, condition, sentence", { condition: joined })}${i18n.language === "ja" ? "" : " "}${t("Screen, not validated")}`;
}

/**
 * Where the tag is drawn. "strip": the toolbar's strip on a wide screen, the count with its close, the condition sentence and the headroom caveat. "row": the phone's one screening row in the
 * peek, the count as a 44 px row that opens the conditions, with its close at the end. "statement": the phone's sheet controls, under the peek, the condition sentence and the caveat.
 */
type TagVariant = "strip" | "row" | "statement";

/** The tag: its count and its close, the condition sentence, and for headroom the card's caveat with its link, split across the phone's peek row and its sheet controls. */
function ScreenTag({
  variant,
  open,
  result,
  tagRow,
  joined,
  headroom,
  openRef,
  onOpen,
  onClose,
}: {
  variant: TagVariant;
  open: boolean;
  result: { n: number; w: number; noValues: boolean };
  tagRow: string;
  joined: string;
  headroom: boolean;
  openRef: Ref<HTMLButtonElement>;
  onOpen: () => void;
  onClose: () => void;
}) {
  const { t, i18n } = useTranslation("workbench");
  const lang = i18n.language as Lang;
  const { t: th } = useTranslation("headroom");
  const { search } = useLocation();
  const urlLang = langFromSearch(search);
  const scope = useScopeLabel();
  const build = useBuild().data;
  const sentence = useConditionSentence(joined);
  // No values for a statistic: the PM's words in place of a count, never "0 of 0".
  const count = result.noValues
    ? t("Screen, tag, no values")
    : t(tagRow, { n: nf(result.n, lang), w: nf(result.w, lang), scope, count: result.w });
  const close = (
    <button
      type="button"
      className="inline-flex h-11 w-11 shrink-0 items-center justify-center rounded-full text-mute hover:text-ink desk:h-7 desk:w-7"
      aria-label={t("Screen, close")}
      title={t("Screen, close")}
      onClick={onClose}
      data-testid="screen-tag-close"
    >
      <X className="h-3.5 w-3.5" aria-hidden="true" />
    </button>
  );
  const statement = (
    <>
      <p data-testid="screen-condition">{sentence}</p>
      {headroom && build && (
        <p className="text-mute" data-testid="screen-headroom-caveat">
          {th("Headroom, caveat, member, lead", { built: builtDate(build.builtAt) })}{" "}
          <Link
            className="underline"
            to={{ pathname: "/docs/method", search: new URLSearchParams({ lang: urlLang }).toString() }}
          >
            {th("Claim reference")}
          </Link>
        </p>
      )}
    </>
  );
  if (variant === "row")
    return (
      // The phone's one screening row in the peek, in the flow under the scope head: the count opens the conditions, and the close ends the row. It marks a row end for the dock's
      // peek (data-peek-end), so the peek always holds it and the time row under it, and the selection head below them gives way first when the peek would pass 45% of the main area.
      <div className="flex min-h-11 items-center gap-1 pl-3" data-testid="screen-strip" data-peek-end="">
        <button
          ref={openRef}
          type="button"
          className="min-h-11 min-w-0 flex-1 text-left text-xs font-medium leading-snug"
          aria-expanded={open}
          aria-haspopup="dialog"
          aria-controls={open ? PANEL_ID : undefined}
          onClick={onOpen}
          data-testid="screen-tag-open"
        >
          <span className="block" data-testid="screen-tag">
            {count}
          </span>
        </button>
        {close}
      </div>
    );
  if (variant === "statement")
    return (
      <div className="space-y-0.5 text-[11px] leading-snug" data-testid="screen-statement">
        {statement}
      </div>
    );
  return (
    <div
      // As wide as a sentence reads, not as narrow as the toolbar: on the headroom map the bar holds two short buttons.
      className="w-[min(24rem,calc(100vw-1.5rem))] space-y-0.5 rounded-ctl border border-line bg-surface p-2 text-[11px] leading-snug shadow-float"
      style={open ? { visibility: "hidden" } : undefined}
      data-testid="screen-strip"
    >
      <div className="flex items-start gap-1">
        <p className="min-w-0 flex-1 font-medium" data-testid="screen-tag">
          {count}
        </p>
        {close}
      </div>
      {statement}
    </div>
  );
}
