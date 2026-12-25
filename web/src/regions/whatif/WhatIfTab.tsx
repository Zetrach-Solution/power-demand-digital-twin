import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useId, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useTranslation } from "react-i18next";
import { useSearchParams } from "react-router-dom";
import {
  useBuild,
  useBundle,
  useHeadroom,
  useMyScenarioRuns,
  useScenarioHourly,
  useScenarioRun,
  useYear,
} from "@/data/hooks";
import { ApiError } from "@/data/api";
import { gridData } from "@/data/index";
import { SCENARIO_RUNS, isCancellable, notServed, scenarioRunKey } from "@/data/scenario";
import type {
  HeadroomKind,
  Lang,
  ScenarioBaseCase,
  ScenarioRunListed,
  ScenarioSpec,
  StationExportFormat,
} from "@/data/types";
import { button } from "@/lib/controlStyles";
import { cn } from "@/lib/utils";
import { downloadFile } from "@/lib/export";
import { hourParts, nf } from "@/lib/time";
import { withMW } from "@/lib/units";
import { useGrid } from "@/state/store";
import { scenarioComparesOf, scenarioRunOf, withRun } from "@/state/url";
import { Assumptions } from "./Assumptions";
import {
  CAPACITY_ROW,
  CONNECTIONS,
  CONNECTION_ROW,
  CUSTOM_PROFILES_MAX,
  DISPATCH_ROW,
  FIELDS,
  HEADROOM_KINDS,
  KINDS,
  KIND_ROW,
  NEW_PART,
  ORDER_ROW,
  PARTS_MAX,
  PRICE_FILE,
  PROFILE_FILE,
  SCHEDULE_FILE,
  SHARE,
  STATIONS_MAX,
  alreadyRun,
  areaStations,
  beyondCapacity,
  blockers,
  boundOf,
  compareRows,
  compareRunParts,
  compareRuns,
  connectionRowsOf,
  dispatchOptions,
  dispatchesOf,
  fieldsOf,
  figuresOf,
  flagsKept,
  focusAfterCompare,
  COMPARE_MAX,
  nextPicks,
  focusAfterParts,
  hourlyFileOf,
  loadConnectionsOf,
  nonFirmNeededOf,
  orderControl,
  outOfRange,
  partOf,
  partRows,
  profileBlocked,
  sharedPriceOf,
  projectOf,
  projectsAt,
  refreshedLine,
  refusalRow,
  resultScope,
  sameBaseCase,
  scopeLine,
  shownParts,
  specOf,
  stationsOf,
  tickable,
  typed,
  type Blocker,
  type CompareRow,
  type CompareRunsPartRow,
  type CompareRunsRow,
  type Connection,
  type Dispatch,
  type Field,
  type HourlyFile,
  type Kind,
  type LoadConnection,
  type Modification,
  type Part,
  type PartRow,
  type Profile,
} from "./whatIf";
import {
  PRICE_BOUNDS,
  SCHEDULE_BOUNDS,
  SHAPE_BOUNDS,
  fileBytesMax,
  fiscalYearHours,
  parseLoadProfile,
  profileRefusal,
  tooLarge,
  type ProfileProblem,
  type ProfileRule,
  type ShapeBounds,
} from "./customProfile";
import { ScenarioHourly } from "./ScenarioHourly";
import { CompareReport } from "./CompareReport";
import { ScenarioReport } from "./ScenarioReport";
import { SensitivityCurve } from "./SensitivityCurve";
import { ScreenedStations, SitesField } from "./Sites";
import { StorageHint } from "./StorageHint";
import { TEMPLATES, kwOf, sizeMissing, templateParts } from "./templates";
import { Tornado } from "./Tornado";

const FIELD_ROW: Record<Field, string> = {
  size_kw: "What-if, size",
  power_kw: "What-if, power",
  duration_h: "What-if, duration",
  round_trip_efficiency: "What-if, efficiency, field",
  non_firm_share: "What-if, connection, share",
};

/** Each problem of a custom profile's file as its copy row names it (#1930); a refusal with no row is "What-if, profile, file, refused, whole". */
const PROBLEM_ROW: Record<ProfileRule, string> = {
  number: "What-if, profile, file, number",
  columns: "What-if, profile, file, columns",
  below: "What-if, profile, file, below",
  above: "What-if, profile, file, above",
  count: "What-if, profile, file, count",
  zero: "What-if, profile, file, zero",
  size: "What-if, profile, file, size",
  more: "What-if, profile, file, more",
  refused: "What-if, profile, file, refused",
};

/**
 * The copy rows of each hourly file's own words: a custom load profile's (#1930), a storage operating schedule's (#1968) and a price curve's (#2048); the rest
 * are shared.
 */
const FILE_ROW: Record<HourlyFile, { label: string; hint: string; read: string; carried: string; zero: string }> = {
  shape_kw: {
    label: "What-if, profile, file",
    hint: "What-if, profile, file, hint",
    read: "What-if, profile, file, read",
    carried: "What-if, profile, file, carried",
    zero: "What-if, profile, file, zero",
  },
  schedule_kw: {
    label: "What-if, schedule, file",
    hint: "What-if, schedule, file, hint",
    read: "What-if, schedule, file, read",
    carried: "What-if, schedule, file, carried",
    zero: "What-if, schedule, file, zero",
  },
  price_yen_per_kwh: {
    label: "What-if, price, file",
    hint: "What-if, price, file, hint",
    read: "What-if, price, file, read",
    carried: "What-if, price, file, carried",
    zero: "What-if, price, file, zero",
  },
};
/** Each hourly file's bounds, the API's own; a schedule and a price curve are read `signed`. */
const FILE_BOUNDS: Record<HourlyFile, ShapeBounds> = {
  shape_kw: SHAPE_BOUNDS,
  schedule_kw: SCHEDULE_BOUNDS,
  price_yen_per_kwh: PRICE_BOUNDS,
};

/** The two or three runs the address names for a comparison, in the order ticked; none when it does not name two different ones. */
function picksOf(p: URLSearchParams): string[] {
  const first = scenarioRunOf(p);
  const picks = [...new Set([first, ...scenarioComparesOf(p)])].slice(0, COMPARE_MAX);
  return first && picks.length > 1 ? (picks as string[]) : [];
}

type Translate = ReturnType<typeof useTranslation>["t"];

/** A modification as "What-if, my scenarios, project" words it: its kind, its station and its size as entered. */
function projectText(t: Translate, m: Modification, lang: Lang) {
  const p = projectOf(m);
  return t("What-if, my scenarios, project", {
    kind: p.kind ? t(KIND_ROW[p.kind]) : "",
    station: p.station,
    size: nf(p.size, lang, 0),
    unit: t("What-if, unit, power"),
  });
}

/** The projects of a run's parts read against the headroom: each part's kind and size, and its project row when the run has more than one part. */
function headroomProjects(
  t: Translate,
  mods: Modification[],
  lang: Lang,
  labelled = mods.length > 1,
): HeadroomProject[] {
  return mods.map((m) => ({
    kind: m.type,
    size: projectOf(m).size,
    label: labelled ? projectText(t, m, lang) : undefined,
  }));
}

/** The headroom sides the parts bear on, in KINDS' order of sides, each once. */
const sidesOf = (kinds: Kind[]) =>
  KINDS.flatMap((k) => HEADROOM_KINDS[k]).filter(
    (k, i, all) => all.indexOf(k) === i && kinds.some((kind) => HEADROOM_KINDS[kind].includes(k)),
  );

/**
 * The headroom page's What-if tab (#1440): a project at the selected substation (added load, storage or added PV) run on the served base case through the
 * scenario routes, and the year without it beside the year with it, next to the substation's indicative headroom. A combined project (#1493) is two or more
 * parts run as one scenario in the order entered; the result adds each part's own KPIs. It names no verdict.
 */
export function WhatIfTab() {
  const { t, i18n } = useTranslation("headroom");
  const lang = i18n.language as Lang;
  const id = useId();
  const { focus, select } = useGrid();
  const base = useQuery({
    queryKey: ["scenario-base-case"],
    queryFn: () => gridData.getScenarioBaseCase(),
    retry: false,
    staleTime: Infinity,
  });
  // ?run=<uuid> on the address, so a reload resumes the run, and ?compare=<uuid> once per other run of a comparison (#1488, #2062), written through the router, the
  // address's one writer: a store write that follows keeps them (#1719).
  const [params, setParams] = useSearchParams();
  const [parts, setParts] = useState<Part[]>([NEW_PART]);
  // The substations the project is also screened at, in the order added (#1940).
  const [sites, setSites] = useState<string[]>([]);
  // Screened at every counted substation of the inspector's station's area instead (#2022).
  const [area, setArea] = useState(false);
  const units = useBundle().data?.units ?? [];
  // The template the parts were last started from (#2005), and whether it left a size to type; null when none was.
  const [template, setTemplate] = useState<{ id: string; missing: boolean } | null>(null);
  const kw = { load: kwOf(useHeadroom(focus, "load")), reverse: kwOf(useHeadroom(focus, "reverse")) };
  const [runId, setRunId] = useState(() => scenarioRunOf(params));
  // The modifications of the run shown, in the order entered: what its result and its headroom shares are read against.
  const [submitted, setSubmitted] = useState<Modification[] | null>(null);
  const [again, setAgain] = useState(false);
  // Set by a Run tried while a field blocks it: from then on every blocking field shows its range, an empty one included (#1632).
  const [tried, setTried] = useState(false);
  // A scenario comparison's two or three runs, in the order ticked (#1488, #2062); a fourth tick drops the oldest.
  const [picks, setPicks] = useState(() => picksOf(params));
  const listed = useMyScenarioRuns();
  const built = useBuild();
  const queries = useQueryClient();
  // A submit's parts are taken as the shown run's only once it is accepted: a refused one leaves the run shown and its parts as they were.
  const submit = useMutation({
    mutationFn: (spec: ScenarioSpec) => gridData.submitScenario(spec),
    onSuccess: (a, spec) => {
      setSubmitted(spec.modifications ?? []);
      setRunId(a.run_id);
      setAgain(alreadyRun(a));
      setPicks([]);
      setParams((prev) => withRun(prev, a.run_id, []), { replace: true });
      void queries.invalidateQueries({ queryKey: SCENARIO_RUNS });
    },
  });
  const { run, kpis } = useScenarioRun(runId);
  // A listed run is re-opened as a reload resumes it: its station selected, its parts in the form, its id on the address.
  const reopen = (r: ScenarioRunListed) => {
    const mods = r.modifications ?? [];
    const station = mods[0]?.station_id;
    if (station) {
      setSubmitted(mods);
      setParts(projectsAt(r, station).map(partOf));
      setTemplate(null);
      // A run past the chips' bound was an area screening (#2022): it re-opens as one.
      const ran = stationsOf(mods);
      setArea(ran.length > STATIONS_MAX);
      setSites(ran.length > STATIONS_MAX ? [] : ran.slice(1));
      if (station !== focus) select(station);
    }
    submit.reset();
    setAgain(false);
    setPicks([]);
    setRunId(r.run_id);
    setParams((prev) => withRun(prev, r.run_id, []), { replace: true });
  };
  // Ticking a run for a comparison: two or three ticked set them side by side, the first on ?run= and each other on its own ?compare=.
  const pick = (r: ScenarioRunListed) => {
    const next = nextPicks(picks, r.run_id);
    submit.reset();
    setPicks(next);
    if (next.length > 1) {
      setAgain(false);
      setRunId(next[0]!);
      setParams((prev) => withRun(prev, next[0]!, next.slice(1)), { replace: true });
    } else if (runId) setParams((prev) => withRun(prev, runId, []), { replace: true });
  };
  const all = listed.data?.pages.flatMap((p) => p.runs) ?? [];
  const compared = picks.flatMap((x) => all.filter((r) => r.run_id === x));
  // A reload names picks the list's loaded pages may not hold (#2062): the next page is loaded until every pick is found or the list ends, and the view
  // opens then, never first with fewer runs than ticked.
  const missing = compared.length < picks.length && listed.hasNextPage;
  useEffect(() => {
    if (missing && !listed.isFetchingNextPage && !listed.isFetchNextPageError) void listed.fetchNextPage();
  }, [missing, listed]);
  // Where focus goes once an ended comparison's view, its focused button with it, is gone: a run's tick, null for the "My scenarios" heading, undefined
  // when no comparison has just ended (WCAG 2.4.3).
  const refocus = useRef<string | null | undefined>(undefined);
  const endCompare = () => {
    refocus.current = focusAfterCompare(picks, all, focus);
    setPicks([]);
    if (runId) setParams((prev) => withRun(prev, runId, []), { replace: true });
  };
  useEffect(() => {
    const target = refocus.current;
    if (target === undefined) return;
    refocus.current = undefined;
    const runs = document.querySelector('[data-testid="whatif-runs"]');
    const tick = target && runs?.querySelector<HTMLElement>(`[data-testid="whatif-run-select"][data-run="${target}"]`);
    (tick || runs?.querySelector<HTMLElement>("h3"))?.focus();
  }, [picks]);
  // The part whose kind takes focus once a part is added or removed, its button perhaps gone with it (focusAfterParts); undefined when none was.
  const partFocus = useRef<number | undefined>(undefined);
  useEffect(() => {
    const target = partFocus.current;
    if (target === undefined) return;
    partFocus.current = undefined;
    document.getElementById(`${id}-${target}-kind`)?.focus();
  }, [parts, id]);
  const mine = <MyScenarios onOpen={reopen} lang={lang} station={focus} picks={picks} onPick={pick} />;

  if (!focus)
    return (
      <div className="space-y-3 p-3 text-sm" data-testid="whatif">
        <p className="text-mute" data-testid="whatif-none">
          {t("Panel, nothing selected, headroom")}
        </p>
        {mine}
      </div>
    );

  // The inspector's station first, then those it is also screened at (#1940), or every counted substation of its area (#2022).
  const stations = area
    ? areaStations(units, focus)
    : [focus, ...sites.filter((s) => s !== focus)].slice(0, STATIONS_MAX);
  const blocked = blockers(parts, stations.length, area);
  // In an area screening the first arbitrage store's file is the run's one price curve (#2118): no other store draws one.
  const sharedPrice = sharedPriceOf(parts, area);
  const combined = parts.length > 1;
  // The control a blocker points at: its field's input, a custom profile's select when one run would carry too many, the profile or dispatch select of a
  // part an area screening cannot send, or for a problem of the order the part's kind or dispatch select.
  const control = (b: Blocker) =>
    "field" in b
      ? b.field
      : "file" in b
        ? b.file
        : "profiles" in b
          ? "profile"
          : "area" in b
            ? b.area === PROFILE_FILE
              ? "profile"
              : "dispatch"
            : orderControl(b.rule);
  const inputId = (b: Blocker) => `${id}-${b.position}-${control(b)}`;
  const profilesBlocked = blocked.flatMap((b) => ("profiles" in b ? [b] : []));
  // Why Run cannot run: each blocking field's row, after its part's row in a combined project, then each problem of the order after its part's row, each
  // list joined as the page's language joins a list.
  const list = new Intl.ListFormat(lang === "ja" ? "ja-JP" : "en-GB", { type: "conjunction" });
  const partRow = (position: number) => t("What-if, part", { n: nf(position + 1, lang, 0) });
  const fieldsBlocked = blocked.flatMap((b) => ("field" in b ? [b] : []));
  const orderBlocked = blocked.flatMap((b) => ("rule" in b ? [b] : []));
  const filesBlocked = blocked.flatMap((b) => ("file" in b ? [b] : []));
  const areaBlocked = blocked.flatMap((b) => ("area" in b ? [b] : []));
  const named = (position: number, row: string) => (combined ? `${partRow(position)} ${t(row)}` : t(row));
  const reason = [
    fieldsBlocked.length > 0 &&
      t("What-if, submit, blocked", {
        fields: list.format(fieldsBlocked.map(({ position, field }) => named(position, FIELD_ROW[field]))),
      }),
    filesBlocked.length > 0 &&
      t("What-if, submit, profile", {
        fields: list.format(filesBlocked.map(({ position, file }) => named(position, FILE_ROW[file].label))),
      }),
    areaBlocked.length > 0 &&
      t("What-if, submit, area", {
        fields: list.format(areaBlocked.map(({ position, area: file }) => named(position, FILE_ROW[file].label))),
      }),
    orderBlocked.length > 0 &&
      t("What-if, submit, order", {
        problems: list.format(orderBlocked.map(({ position, rule }) => `${partRow(position)} ${t(ORDER_ROW[rule])}`)),
      }),
    ...profilesBlocked.map((b) =>
      t("What-if, submit, profiles", { max: nf(CUSTOM_PROFILES_MAX, lang, 0), n: nf(b.profiles, lang, 0) }),
    ),
  ]
    .filter(Boolean)
    .join(" ");
  const refused = base.error ?? submit.error ?? run.error ?? kpis.error;
  const status = run.data?.status;
  const rows = kpis.data ? compareRows(kpis.data, focus) : [];
  const own = kpis.data ? partRows(kpis.data, focus) : [];
  const comparing = compared.length > 1 && !missing;
  // The run shown, from its own status answer, never from the list's loaded pages: a run opened from its address need not be on them (#1726).
  const shown = shownParts(submitted, run.data, focus);
  const loads = kpis.data ? loadConnectionsOf(kpis.data, focus, shown) : [];
  const refreshed = refreshedLine(run.data, built.data?.builtAt, t, lang);
  // A file is read after an await: the change goes to the parts as they are then.
  const setPart = (i: number, p: Partial<Part>) => setParts((now) => now.map((q, j) => (j === i ? { ...q, ...p } : q)));
  // The submit's refused hours of each custom profile (#1930) or schedule (#1968), as rows of its file; the generic refusal stays for anything else.
  const shapeRefused = profileRefusal(
    submit.error,
    parts.map((p) => (hourlyFileOf(p) !== null ? { header: p.upload?.header ?? false } : null)),
  );
  const generic = refused != null && !(refused === submit.error && shapeRefused && !shapeRefused.rest);

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    const first = blocked[0];
    if (first) {
      setTried(true);
      document.getElementById(inputId(first))?.focus();
      return;
    }
    if (!base.data) return;
    setTried(false);
    submit.mutate(specOf(base.data, stations, parts, area));
  };

  return (
    <div className="space-y-3 p-3 text-sm" data-testid="whatif">
      <section>
        <h3 className="font-semibold">{t("What-if, heading")}</h3>
        <p className="mt-1 text-mute">{t("What-if, intro")}</p>
      </section>
      <form className="space-y-2" onSubmit={onSubmit} noValidate data-testid="whatif-form">
        {/* A template replaces the parts and leaves the screened sites alone; "None" leaves the parts as they are (#2005). */}
        <label className="block break-words" htmlFor={`${id}-template`}>
          {t("What-if, template")}
        </label>
        <select
          id={`${id}-template`}
          className="min-h-7 w-full rounded-ctl border border-line bg-surface px-2 max-desk:min-h-11"
          value={template?.id ?? ""}
          onChange={(e) => {
            const chosen = TEMPLATES.find((x) => x.id === e.target.value);
            setTemplate(chosen ? { id: chosen.id, missing: sizeMissing(chosen, kw) } : null);
            if (chosen) setParts(templateParts(chosen, focus, kw));
          }}
          aria-describedby={`${id}-template-applied`}
          data-testid="whatif-template"
        >
          <option value="">{t("What-if, template, none")}</option>
          {TEMPLATES.map((x) => (
            <option key={x.id} value={x.id}>
              {t(x.row)}
            </option>
          ))}
        </select>
        <p
          id={`${id}-template-applied`}
          role="status"
          className="text-xs text-mute"
          data-testid="whatif-template-applied"
        >
          {template && t(template.missing ? "What-if, template, applied, type" : "What-if, template, applied")}
        </p>
        {parts.map((p, i) => (
          <PartFields
            key={i}
            id={`${id}-${i}`}
            position={i}
            part={p}
            dispatches={dispatchesOf(parts, i)}
            misordered={orderBlocked.flatMap((b) => (b.position === i ? [orderControl(b.rule)] : []))}
            reasonId={`${id}-reason`}
            combined={combined}
            priceFile={sharedPrice < 0 || sharedPrice === i}
            tried={tried}
            year={base.data?.weather_year}
            refusedRows={shapeRefused?.parts.get(i) ?? []}
            lang={lang}
            onChange={(q) => {
              // A new file is a new profile: the refusal of the one before is no longer its.
              if ("upload" in q) submit.reset();
              setPart(i, q);
            }}
            onRemove={() => {
              partFocus.current = focusAfterParts("remove", i, parts.length);
              setParts(parts.filter((_, j) => j !== i));
            }}
          />
        ))}
        <p className="text-xs text-mute">{t("What-if, order")}</p>
        {parts.length < PARTS_MAX && (
          <button
            type="button"
            className={button()}
            onClick={() => {
              partFocus.current = focusAfterParts("add", parts.length, parts.length);
              setParts([...parts, NEW_PART]);
            }}
            data-testid="whatif-add-part"
          >
            {t("What-if, add part")}
          </button>
        )}
        <SitesField id={id} focus={focus} sites={sites} area={area} lang={lang} onChange={setSites} onArea={setArea} />
        <CapacityNotice items={parts} station={focus} lang={lang} />
        {/* A blocking field leaves Run focusable and described, never a silent `disabled` (WAI-ARIA APG on aria-disabled). */}
        <button
          type="submit"
          className={`${button(true)} aria-disabled:opacity-50`}
          disabled={!base.data || submit.isPending}
          aria-disabled={blocked.length > 0 || undefined}
          aria-describedby={blocked.length > 0 ? `${id}-reason` : undefined}
          data-testid="whatif-submit"
        >
          {t("What-if, submit")}
        </button>
        {blocked.length > 0 && (
          <p id={`${id}-reason`} className="text-xs text-mute" data-testid="whatif-submit-reason">
            {reason}
          </p>
        )}
      </form>
      <div aria-live="polite" className="space-y-1">
        {generic && (
          <p role="alert" data-testid="whatif-refused">
            {t(refusalRow(refused))}
          </p>
        )}
        {again && <p data-testid="whatif-already-run">{t("What-if, already run")}</p>}
        {status && (
          <p data-testid="whatif-status" data-status={status}>
            {t(`What-if, status, ${status}`)}
          </p>
        )}
      </div>
      {/* A run screened on an earlier build says so above its result (#1742); Run screens the parts in the form on the current one. */}
      {!comparing && refreshed && (
        <p role="status" className="font-semibold" data-testid="whatif-base-refreshed">
          {refreshed}
        </p>
      )}
      {comparing && (
        <CompareRunsView
          first={compared[0]!}
          others={compared.slice(1)}
          station={focus}
          served={base.data}
          lang={lang}
          onEnd={endCompare}
        />
      )}
      {!comparing && status === "succeeded" && runId && stationsOf(run.data?.modifications).length > 1 && (
        <ScreenedStations
          key={runId}
          runId={runId}
          focus={focus}
          first={run.data?.modifications?.[0]}
          lang={lang}
          onOpen={(key) => key !== focus && select(key)}
        />
      )}
      {/* A colleague's run of the organisation, opened from its link (#2091): readable here, not in My scenarios, renamed by its member alone. */}
      {!comparing && run.data?.own === false && (
        <p className="text-xs font-semibold" data-testid="whatif-colleague">
          {t("What-if, link, colleague")}
        </p>
      )}
      {!comparing && status === "succeeded" && rows.length > 0 && run.data && (
        <ScopeLine runs={[run.data]} station={focus} served={base.data} lang={lang} />
      )}
      {!comparing && status === "succeeded" && rows.length > 0 && (
        <CapacityNotice items={shown} station={focus} lang={lang} />
      )}
      {!comparing && status === "succeeded" && rows.length > 0 && <Compare rows={rows} lang={lang} />}
      {!comparing && status === "succeeded" && own.length > 0 && <PartResults rows={own} mods={shown} lang={lang} />}
      {!comparing && status === "succeeded" && loads.length > 0 && (
        <LoadConnections loads={loads} needed={nonFirmNeededOf(kpis.data ?? [], focus)} mods={shown} lang={lang} />
      )}
      {!comparing && status === "succeeded" && kpis.data && (
        <SensitivityCurve
          rows={kpis.data}
          station={focus}
          sizeKw={shown.reduce((s, m) => s + projectOf(m).size, 0)}
          efficiency={shown.flatMap((m) => (m.type === "add_storage" ? [m.round_trip_efficiency] : []))[0]}
          lang={lang}
        />
      )}
      {!comparing && status === "succeeded" && kpis.data && (
        <Tornado rows={kpis.data} station={focus} mods={shown} lang={lang} />
      )}
      {!comparing && status === "succeeded" && runId && (
        <ScenarioHourly
          runId={runId}
          station={focus}
          served={base.data}
          run={run.data?.base_case}
          current={run.data?.base_case_current ?? null}
          mods={shown}
          lang={lang}
        />
      )}
      {!comparing && status === "succeeded" && runId && <Assumptions run={run.data} station={focus} lang={lang} />}
      {!comparing && status === "succeeded" && kpis.data && (
        <StorageHint rows={kpis.data} station={focus} lang={lang} />
      )}
      {!comparing && status === "succeeded" && runId && (
        <Download runId={runId} station={focus} lang={lang}>
          <ScenarioReport
            runId={runId}
            run={run.data}
            kpis={kpis.data ?? undefined}
            station={focus}
            served={base.data}
            lang={lang}
          />
        </Download>
      )}
      {!comparing && status === "succeeded" && (
        <Headroom
          station={focus}
          kinds={sidesOf(shown.length > 0 ? shown.map((m) => m.type) : parts.map((p) => p.kind))}
          projects={headroomProjects(t, shown, lang)}
        />
      )}
      {mine}
      <p className="text-xs text-mute">{t("What-if, caveat")}</p>
    </div>
  );
}

/**
 * One part of the project in the form: its kind, its number fields with the API's bounds, the load profile and connection for added load and the dispatch for storage. With more than one part, a
 * fieldset headed "What-if, part" and a button that removes it.
 */
function PartFields({
  id,
  position,
  part,
  dispatches,
  misordered,
  reasonId,
  combined,
  priceFile,
  tried,
  year,
  refusedRows,
  lang,
  onChange,
  onRemove,
}: {
  id: string;
  position: number;
  part: Part;
  /** The dispatch modes offered (`dispatchesOf`): capture only after an added PV. */
  dispatches: Dispatch[];
  /** The selects a problem of the order points at (`orderControl`): each is marked invalid and described by Run's reason. */
  misordered: ("kind" | "dispatch")[];
  reasonId: string;
  combined: boolean;
  /** Whether an arbitrage store draws its price file: always, but in an area screening only the first, whose file is the run's one curve (#2118). */
  priceFile: boolean;
  tried: boolean;
  /** The served base case's weather year: its fiscal year's hours are the rows a custom profile needs. */
  year: number | undefined;
  /** The API's refusal of this part's custom profile, as rows of its file (`profileRefusal`). */
  refusedRows: ProfileProblem[];
  lang: Lang;
  onChange: (p: Partial<Part>) => void;
  onRemove: () => void;
}) {
  const { t } = useTranslation("headroom");
  const { kind, values, unreadable, profile, dispatch, connection } = part;
  const select = "min-h-7 w-full rounded-ctl border border-line bg-surface px-2 max-desk:min-h-11";
  const flagged = (c: "kind" | "dispatch") =>
    misordered.includes(c) ? { "aria-invalid": true, "aria-describedby": reasonId } : {};
  return (
    <fieldset className="space-y-2" data-testid="whatif-part" data-position={position}>
      {combined && <legend className="font-medium">{t("What-if, part", { n: nf(position + 1, lang, 0) })}</legend>}
      <label className="block" htmlFor={`${id}-kind`}>
        {t("What-if, kind")}
      </label>
      <select
        id={`${id}-kind`}
        className={select}
        value={kind}
        onChange={(e) =>
          // A file read is the kind's own: a load's profile is no store's schedule.
          onChange({
            kind: e.target.value as Kind,
            unreadable: flagsKept(part, e.target.value as Kind),
            upload: undefined,
          })
        }
        data-testid="whatif-kind"
        {...flagged("kind")}
      >
        {KINDS.map((k) => (
          <option key={k} value={k}>
            {t(KIND_ROW[k])}
          </option>
        ))}
      </select>
      {FIELDS[kind].map((f: Field) => numberField(f))}
      {kind === "add_load" && (
        <>
          <label className="block" htmlFor={`${id}-profile`}>
            {t("What-if, profile")}
          </label>
          <select
            id={`${id}-profile`}
            className={select}
            value={profile}
            onChange={(e) => onChange({ profile: e.target.value as Profile })}
            data-testid="whatif-profile"
          >
            <option value="flat">{t("What-if, profile, flat")}</option>
            <option value="demand">{t("What-if, profile, demand")}</option>
            <option value="custom">{t("What-if, profile, custom")}</option>
          </select>
          {profile === "custom" && year !== undefined && profileFile(year, PROFILE_FILE)}
          <label className="block" htmlFor={`${id}-connection`}>
            {t("What-if, connection")}
          </label>
          <select
            id={`${id}-connection`}
            className={select}
            value={connection}
            onChange={(e) => onChange({ connection: e.target.value as Connection })}
            data-testid="whatif-connection"
          >
            {CONNECTIONS.map((c) => (
              <option key={c} value={c}>
                {t(CONNECTION_ROW[c])}
              </option>
            ))}
          </select>
          {fieldsOf(part).includes(SHARE) && numberField(SHARE, t("What-if, connection, share, hint"))}
        </>
      )}
      {kind === "add_storage" && (
        <>
          <label className="block" htmlFor={`${id}-dispatch`}>
            {t("What-if, dispatch")}
          </label>
          <select
            id={`${id}-dispatch`}
            className={select}
            value={dispatch}
            // A file read is the dispatch's own: a schedule is no price curve (#2048).
            onChange={(e) => onChange({ dispatch: e.target.value as Dispatch, upload: undefined })}
            data-testid="whatif-dispatch"
            {...flagged("dispatch")}
          >
            {dispatchOptions(dispatches, dispatch).map((d) => (
              <option key={d} value={d}>
                {t(DISPATCH_ROW[d])}
              </option>
            ))}
          </select>
          {dispatch === "schedule" && year !== undefined && profileFile(year, SCHEDULE_FILE)}
          {dispatch === "arbitrage" && priceFile && year !== undefined && profileFile(year, PRICE_FILE)}
          {/* A price file is optional (#2102): with none chosen or carried, the store trades its area's JEPX price. */}
          {dispatch === "arbitrage" && priceFile && !part.price_yen_per_kwh && !part.upload && (
            <p className="text-xs text-mute" data-testid="whatif-price-default">
              {t("What-if, price, default")}
            </p>
          )}
        </>
      )}
      {combined && (
        <button type="button" className={button()} onClick={onRemove} data-testid="whatif-remove-part">
          {t("What-if, remove part", { n: nf(position + 1, lang, 0) })}
        </button>
      )}
    </fieldset>
  );

  /**
   * The custom profile's file (#1930), or a store's storage operating schedule (#1968) or price curve (#2048), both `signed`, each within its own bounds: a
   * CSV read in the browser against the fiscal year's hours,
   * then one line naming the file read, or its problems under the input with the API's refused rows, an alert the input is described by. A re-opened run's
   * series is kept, and says how many hours it carries.
   */
  function profileFile(fy: number, field: HourlyFile) {
    const hours = fiscalYearHours(fy);
    const fileId = `${id}-${field}`;
    const rows = FILE_ROW[field];
    const signed = field !== PROFILE_FILE;
    const bounds = FILE_BOUNDS[field];
    const { upload } = part;
    const carried = part[field];
    const problems = [...(upload?.problems ?? []), ...refusedRows];
    const read = async (file: File | undefined) => {
      if (!file) return;
      const reading = { name: file.name, header: false, rows: 0, peakHour: null };
      const big = tooLarge(file.size, bounds);
      if (big) return onChange({ [field]: undefined, upload: { ...reading, problems: big } });
      const got = parseLoadProfile(await file.text(), hours, { signed, bounds });
      onChange(
        "shape_kw" in got
          ? {
              [field]: got.shape_kw,
              upload: {
                ...reading,
                header: got.header,
                rows: got.shape_kw.length,
                problems: [],
                peakHour: got.peakHour,
              },
            }
          : { [field]: undefined, upload: { ...reading, header: got.header, problems: got.problems } },
      );
    };
    const n = (v: number) => nf(v, lang, 0);
    const words = (p: ProfileProblem) =>
      t(
        p.rule === "refused" && p.row === null
          ? "What-if, profile, file, refused, whole"
          : p.rule === "zero"
            ? rows.zero
            : PROBLEM_ROW[p.rule],
        {
          row: n(p.row ?? 0),
          n: n(p.count ?? 0),
          hours: n(hours),
          min: n(bounds.minimum),
          max: n(bounds.maximum),
          bytes: n(fileBytesMax(bounds)),
        },
      );
    const status =
      upload && upload.peakHour !== null
        ? t(rows.read, {
            name: upload.name,
            rows: n(upload.rows),
            at: t("What-if, limiting, at", hourParts(upload.peakHour, lang)),
          })
        : !upload && carried
          ? t(rows.carried, { hours: n(carried.length) })
          : null;
    const described = [`${fileId}-hint`, status && `${fileId}-status`, problems.length > 0 && `${fileId}-problems`]
      .filter(Boolean)
      .join(" ");
    return (
      <div>
        <label className="block" htmlFor={fileId}>
          {t(rows.label)}
        </label>
        <input
          id={fileId}
          type="file"
          accept=".csv,text/csv"
          className="block w-full text-xs"
          onChange={(e) => void read(e.currentTarget.files?.[0])}
          aria-invalid={problems.length > 0 || (tried && profileBlocked(part))}
          aria-describedby={described}
          data-testid="whatif-profile-file"
        />
        <p id={`${fileId}-hint`} className="mt-0.5 text-xs text-mute" data-testid="whatif-profile-hint">
          {t(rows.hint, { hours: n(hours), year: String(fy) })}
        </p>
        {status && (
          <p id={`${fileId}-status`} className="mt-0.5 text-xs" data-testid="whatif-profile-status">
            {status}
          </p>
        )}
        {problems.length > 0 && (
          <div id={`${fileId}-problems`} role="alert" data-testid="whatif-profile-problems">
            <ul className="mt-0.5 list-disc ps-4 text-xs">
              {problems.map((p, k) => (
                <li key={k} data-rule={p.rule}>
                  {words(p)}
                </li>
              ))}
            </ul>
          </div>
        )}
      </div>
    );
  }

  function numberField(f: Field, hint?: string) {
    const b = boundOf(kind, f);
    const problem = outOfRange(values[f], b, unreadable[f]);
    // A value out of range, or text that is not a number, says so as typed; an empty one once Run has been tried.
    const shown = problem !== null && (tried || values[f] !== "" || unreadable[f] === true);
    const read = (e: { currentTarget: HTMLInputElement }) => onChange(typed(part, f, e.currentTarget));
    // Every field states its accepted range before anything is typed (#1868, WCAG 2.2 SC 3.3.2), after any hint of its own.
    const accepts = t(b.exclusiveMinimum !== undefined ? "What-if, accepts, above" : "What-if, accepts", {
      min: nf(b.exclusiveMinimum ?? b.minimum ?? 0, lang, 3),
      max: nf(b.maximum ?? Number.POSITIVE_INFINITY, lang, 3),
    });
    const described = [hint && `${id}-${f}-hint`, `${id}-${f}-accepts`, shown && `${id}-${f}-range`]
      .filter(Boolean)
      .join(" ");
    return (
      <div key={f}>
        <label className="block" htmlFor={`${id}-${f}`}>
          {t(FIELD_ROW[f])}
        </label>
        <input
          id={`${id}-${f}`}
          type="number"
          inputMode="decimal"
          step="any"
          min={b.minimum ?? b.exclusiveMinimum}
          max={b.maximum}
          className={select}
          value={values[f]}
          onChange={read}
          onInput={read}
          onBlur={read}
          aria-invalid={shown}
          aria-describedby={described}
          data-testid={`whatif-${f}`}
        />
        {hint && (
          <p id={`${id}-${f}-hint`} className="mt-0.5 text-xs text-mute">
            {hint}
          </p>
        )}
        <p id={`${id}-${f}-accepts`} className="mt-0.5 text-xs text-mute" data-testid="whatif-accepts">
          {accepts}
        </p>
        {shown && (
          <p id={`${id}-${f}-range`} className="mt-0.5 text-xs" data-testid="whatif-range">
            {t(problem.row, { min: nf(problem.min, lang, 3), max: nf(problem.max, lang, 3) })}
          </p>
        )}
      </div>
    );
  }
}

/** A part's heading in a result: its project row when the run's parts are known, else "What-if, part" and its kind. */
function partHead(t: Translate, lang: Lang, position: number, type: Kind, mods: Modification[]) {
  const m = mods[position];
  return m && m.type === type
    ? projectText(t, m, lang)
    : `${t("What-if, part", { n: nf(position + 1, lang, 0) })} ${t(KIND_ROW[type])}`;
}

/** The parts part rows name, each (position, kind) once, in their order. */
const positionsOf = (rows: { position: number; type: Kind }[]) =>
  rows.filter((r, i) => rows.findIndex((q) => q.position === r.position && q.type === r.type) === i);

/** A combined project's own KPIs (#1493): one block per part, in the order entered, each its scenario value alone. A KPI the run lacks is not drawn. */
function PartResults({ rows, mods, lang }: { rows: PartRow[]; mods: Modification[]; lang: Lang }) {
  const { t } = useTranslation("headroom");
  const { figure } = figuresOf(t, lang);
  return (
    <>
      {positionsOf(rows).map(({ position, type }) => (
        <table
          key={`${position}-${type}`}
          className="w-full text-left text-xs"
          data-testid="whatif-part-result"
          data-position={position}
          data-type={type}
        >
          <caption className="text-left font-medium">{partHead(t, lang, position, type, mods)}</caption>
          <thead>
            <tr>
              <td />
              <th scope="col">{t("What-if, column, scenario")}</th>
            </tr>
          </thead>
          <tbody>
            {rows
              .filter((r) => r.position === position && r.type === type)
              .map((r) => (
                <tr key={r.kpi} data-testid="whatif-part-kpi" data-kpi={r.kpi}>
                  <th scope="row" className="font-normal">
                    {t(`What-if, kpi, ${r.kpi}`)}
                  </th>
                  <td data-testid="whatif-scenario">{figure(r.scenario, r.kpi)}</td>
                </tr>
              ))}
          </tbody>
        </table>
      ))}
    </>
  );
}

/**
 * Each added load's firm size and, on a flexible connection, the hours, energy and share of it curtailed (#1681), and each added PV's firm size (#1801)
 * then the hours and share of its energy curtailed (#1840), with the storage-backed firm size after the firm size in a run with storage (#1809, `connectionKpiRow`): one table per part, headed by its project row,
 * and the caveat once. Figures only: no mark says a size fits, and no part is ranked.
 */
function LoadConnections({
  loads,
  needed,
  mods,
  lang,
}: {
  loads: LoadConnection[];
  needed: Map<number, number>;
  mods: Modification[];
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const heading = useId();
  return (
    <section className="space-y-1" data-testid="whatif-flexible" aria-labelledby={heading}>
      <h4 id={heading} className="font-semibold">
        {t("What-if, flexible")}
      </h4>
      {loads.map((l) => (
        <table
          key={l.position}
          className="w-full text-left text-xs"
          data-testid="whatif-flexible-part"
          data-position={l.position}
          data-type={l.type}
          data-connection={l.connection ?? undefined}
        >
          <caption className="text-left font-medium">{partHead(t, lang, l.position, l.type, mods)}</caption>
          <tbody>
            {connectionRowsOf(l, t, lang).map((r) => (
              <tr key={r.kpi} data-testid="whatif-flexible-kpi" data-kpi={r.kpi}>
                <th scope="row" className="font-normal">
                  {r.label}
                </th>
                <td>{r.value}</td>
              </tr>
            ))}
            {needed.has(l.position) && (
              <tr data-testid="whatif-flexible-kpi" data-kpi="non_firm_share_needed">
                <th scope="row" className="font-normal">
                  {t("What-if, flexible, share needed")}
                </th>
                <td>{nf((needed.get(l.position) ?? 0) * 100, lang, 1)}</td>
              </tr>
            )}
          </tbody>
        </table>
      ))}
      <p className="text-xs text-mute">{t("What-if, flexible, caveat")}</p>
    </section>
  );
}

/**
 * The member's own runs, newest first (#1478): each row its date, its status and its project, a button that re-opens the run. A succeeded run whose project
 * names the selected station has a box that ticks it for a scenario comparison (#1488).
 */
function MyScenarios({
  onOpen,
  lang,
  station,
  picks,
  onPick,
}: {
  onOpen: (r: ScenarioRunListed) => void;
  lang: Lang;
  station: string | null;
  picks: string[];
  onPick: (r: ScenarioRunListed) => void;
}) {
  const { t } = useTranslation("headroom");
  const list = useMyScenarioRuns();
  const heading = useId();
  const runs = list.data?.pages.flatMap((p) => p.runs) ?? [];
  const when = new Intl.DateTimeFormat(lang === "ja" ? "ja-JP" : "en-GB", { dateStyle: "medium", timeStyle: "short" });
  return (
    <section className="space-y-1" data-testid="whatif-runs" aria-labelledby={heading}>
      {/* tabIndex -1: the heading takes focus when an ended comparison leaves no tick to return to, without entering the tab order. */}
      <h3 id={heading} className="font-semibold" tabIndex={-1}>
        {t("What-if, my scenarios")}
      </h3>
      {list.error != null && (
        <p role="alert" data-testid="whatif-runs-refused">
          {t(refusalRow(list.error))}
        </p>
      )}
      {list.isSuccess && runs.length === 0 && <p data-testid="whatif-runs-none">{t("What-if, my scenarios, none")}</p>}
      {runs.length > 0 && (
        <ul className="space-y-1">
          {runs.map((r) => (
            <li key={r.run_id} className="flex items-start gap-2">
              {tickable(r, station) && (
                <label className="flex shrink-0 items-center gap-1 py-1 text-xs max-desk:min-h-11">
                  <input
                    type="checkbox"
                    checked={picks.includes(r.run_id)}
                    onChange={() => onPick(r)}
                    aria-describedby={`${heading}-${r.run_id}`}
                    data-testid="whatif-run-select"
                    data-run={r.run_id}
                  />
                  {t("What-if, compare, select")}
                </label>
              )}
              <div className="w-full space-y-1">
                <button
                  type="button"
                  id={`${heading}-${r.run_id}`}
                  className="w-full rounded-ctl border border-line px-2 py-1 text-left hover:bg-surface max-desk:min-h-11"
                  onClick={() => onOpen(r)}
                  data-testid="whatif-run"
                  data-run={r.run_id}
                  data-status={r.status}
                >
                  {/* The member's own words (#1727), rendered as text only. */}
                  {r.display_name && (
                    <span className="block font-semibold break-words" data-testid="whatif-run-name">
                      {r.display_name}
                    </span>
                  )}
                  <span className="block text-xs text-mute">
                    {when.format(new Date(r.created_at))} · {t(`What-if, status, ${r.status}`)}
                  </span>
                  {(r.modifications ?? []).map((m, i) => (
                    <span key={i} className="block">
                      {projectText(t, m, lang)}
                    </span>
                  ))}
                </button>
                <RenameRun run={r} />
                <CancelRun run={r} returnTo={`${heading}-${r.run_id}`} />
              </div>
            </li>
          ))}
        </ul>
      )}
      {list.hasNextPage && (
        <button
          type="button"
          className={button()}
          disabled={list.isFetchingNextPage}
          onClick={() => void list.fetchNextPage()}
          data-testid="whatif-runs-more"
        >
          {t("What-if, my scenarios, more")}
        </button>
      )}
    </section>
  );
}

/** The longest name a run takes (the column's CHECK, migrate_pub_202612231700). */
const NAME_MAX = 80;

/**
 * A run's "Rename" (#1727): an inline field with Save and Cancel. Escape cancels; closing returns focus to the Rename button (WCAG 2.4.3). A saved name
 * replaces the run in its status query and reloads the list, so the row and the report show it; a refusal is announced in the field's alert.
 */
function RenameRun({ run }: { run: ScenarioRunListed }) {
  const { t } = useTranslation("headroom");
  const client = useQueryClient();
  const field = useId();
  const [editing, setEditing] = useState(false);
  const [text, setText] = useState("");
  const opener = useRef<HTMLButtonElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const opened = useRef(false);
  const rename = useMutation({
    mutationFn: (name: string) => gridData.renameScenarioRun(run.run_id, name.trim() || null),
    onSuccess: async (saved) => {
      client.setQueryData(scenarioRunKey(run.run_id), saved);
      setEditing(false);
      await client.invalidateQueries({ queryKey: SCENARIO_RUNS });
    },
  });
  useEffect(() => {
    if (editing) input.current?.focus();
    else if (opened.current) opener.current?.focus();
    opened.current = editing;
  }, [editing]);
  const cancel = () => {
    rename.reset();
    setEditing(false);
  };
  if (!editing)
    return (
      <button
        ref={opener}
        type="button"
        className={button()}
        onClick={() => {
          setText(run.display_name ?? "");
          setEditing(true);
        }}
        aria-describedby={`${field}-run`}
        data-testid="whatif-run-rename"
        data-run={run.run_id}
      >
        {t("What-if, rename")}
        <span id={`${field}-run`} hidden>
          {run.display_name ?? ""}
        </span>
      </button>
    );
  return (
    <form
      className="flex flex-wrap items-end gap-2"
      onSubmit={(e: FormEvent) => {
        e.preventDefault();
        rename.mutate(text);
      }}
      onKeyDown={(e) => {
        if (e.key === "Escape") {
          // The field consumes its Escape: the sheet or dock around the tab does not also close on it.
          e.preventDefault();
          e.stopPropagation();
          cancel();
        }
      }}
      data-testid="whatif-run-rename-form"
    >
      <label htmlFor={field} className="block w-full text-xs">
        {t("What-if, rename, field", { max: NAME_MAX })}
      </label>
      <input
        ref={input}
        id={field}
        type="text"
        maxLength={NAME_MAX}
        value={text}
        onChange={(e) => setText(e.target.value)}
        className="min-w-0 flex-1 rounded-ctl border border-line px-2 py-1 max-desk:min-h-11"
        aria-invalid={rename.isError || undefined}
        aria-describedby={rename.isError ? `${field}-refused` : undefined}
        data-testid="whatif-run-rename-input"
      />
      <button
        type="submit"
        className={cn(button(true), "w-auto")}
        disabled={rename.isPending}
        data-testid="whatif-run-rename-save"
      >
        {t("What-if, rename, save")}
      </button>
      <button type="button" className={cn(button(), "w-auto")} onClick={cancel} data-testid="whatif-run-rename-cancel">
        {t("What-if, rename, cancel")}
      </button>
      <p id={`${field}-refused`} role="alert" className="w-full text-xs" data-testid="whatif-run-rename-refused">
        {rename.isError
          ? rename.error instanceof ApiError && rename.error.status === 422
            ? t("What-if, rename, refused", { max: NAME_MAX })
            : t(refusalRow(rename.error))
          : ""}
      </p>
    </form>
  );
}

/**
 * A queued or running run's "Cancel" (#2189): one press cancels the run, which frees the organisation's slot. The cancelled run replaces the run in its
 * status query, so its polling stops, and the list is read again; focus returns to the run's row, as the control is gone. A refusal is announced in the
 * alert: a run that ended meanwhile reads "What-if, cancel, ended".
 */
function CancelRun({ run, returnTo }: { run: ScenarioRunListed; returnTo: string }) {
  const { t } = useTranslation("headroom");
  const client = useQueryClient();
  const alert = useId();
  const cancel = useMutation({
    mutationFn: () => gridData.cancelScenarioRun(run.run_id),
    onSuccess: async (state) => {
      client.setQueryData<ScenarioRunListed>(scenarioRunKey(run.run_id), (shown) => shown && { ...shown, ...state });
      document.getElementById(returnTo)?.focus();
      await client.invalidateQueries({ queryKey: SCENARIO_RUNS });
    },
    // A run that ended meanwhile: the list is read again, so its row shows its end.
    onError: async (e) => {
      if (e instanceof ApiError && e.status === 409) await client.invalidateQueries({ queryKey: SCENARIO_RUNS });
    },
  });
  if (!isCancellable(run.status) && !cancel.isError) return null;
  return (
    <>
      {isCancellable(run.status) && (
        <button
          type="button"
          className={button()}
          disabled={cancel.isPending}
          onClick={() => cancel.mutate()}
          aria-describedby={returnTo}
          data-testid="whatif-run-cancel"
          data-run={run.run_id}
        >
          {t("What-if, cancel run")}
        </button>
      )}
      <p id={alert} role="alert" className="text-xs" data-testid="whatif-run-cancel-refused">
        {cancel.isError
          ? cancel.error instanceof ApiError && cancel.error.status === 409
            ? t("What-if, cancel, ended")
            : t(refusalRow(cancel.error))
          : ""}
      </p>
    </>
  );
}

/**
 * The capacity notice (#1886): one line per side whose project total is above the substation's operating capacity (`beyondCapacity`), the capacity read from
 * the focused unit of the bundle. Warning text, never an error: plain text outside any live region, outside the blockers, so Run still runs.
 */
function CapacityNotice({
  items,
  station,
  lang,
}: {
  items: Parameters<typeof beyondCapacity>[0];
  station: string;
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const capacity = useBundle().data?.units.find((u) => u.key === station)?.operatingCapacityMw;
  const sides = beyondCapacity(items, capacity);
  if (sides.length === 0) return null;
  return (
    <div className="space-y-1 text-xs font-semibold">
      {sides.map((s) => (
        <p key={s.side} data-testid="whatif-capacity" data-side={s.side}>
          {t(CAPACITY_ROW[s.side], {
            total: withMW(s.totalKw / 1000, lang, 3),
            capacity: withMW(s.capacityMw, lang, 3),
          })}
        </p>
      ))}
    </div>
  );
}

/**
 * The result's scope (#1875), directly above its table: the substation, its area, the weather year and the data date, then what the hour counts are out of
 * when every run shown is on the served base case (`resultScope`, the printed header's own rows). One run, or two compared, at one substation.
 */
function ScopeLine({
  runs,
  station,
  served,
  lang,
}: {
  runs: Parameters<typeof resultScope>[0]["runs"];
  station: string;
  served: ScenarioBaseCase | undefined;
  lang: Lang;
}) {
  const { t } = useTranslation("headroom");
  const bundle = useBundle();
  const year = useYear(station);
  const built = useBuild();
  const unit = bundle.data?.units.find((u) => u.key === station);
  const area = unit ? (bundle.data?.areaNames[unit.area]?.[lang] ?? unit.area) : undefined;
  const scope = resultScope(
    { station, name: unit?.name, area, runs, builtAt: built.data?.builtAt, served, series: year.data?.net },
    t,
    lang,
  );
  return (
    <p className="text-xs text-mute" data-testid="whatif-scope">
      {scopeLine(scope, t, lang).map((s, i) => (
        <span key={i} className="block">
          {s}
        </span>
      ))}
    </p>
  );
}

function Compare({ rows, lang }: { rows: CompareRow[]; lang: Lang }) {
  const { t } = useTranslation("headroom");
  const { figure, change } = figuresOf(t, lang);
  return (
    <table className="w-full text-left text-xs" data-testid="whatif-compare">
      <thead>
        <tr>
          <td />
          <th scope="col">{t("What-if, column, base")}</th>
          <th scope="col">{t("What-if, column, scenario")}</th>
          <th scope="col">{t("What-if, column, change")}</th>
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.kpi} data-testid="whatif-kpi" data-kpi={r.kpi}>
            <th scope="row" className="font-normal">
              {t(`What-if, kpi, ${r.kpi}`)}
            </th>
            <td data-testid="whatif-base">{r.base === null ? "" : figure(r.base, r.kpi)}</td>
            <td data-testid="whatif-scenario">{figure(r.scenario, r.kpi)}</td>
            <td data-testid="whatif-change">{r.base === null ? "" : change(r.scenario - r.base, r.kpi)}</td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Each run's column test id and "What-if, file" row, in the order ticked; each other run's difference column test id and heading. */
const RUN_COLUMN = ["whatif-first", "whatif-second", "whatif-third"] as const;
const RUN_ROW = ["What-if, file, first run", "What-if, file, second run", "What-if, file, third run"] as const;
const DIFFERENCE_COLUMN = ["whatif-difference", "whatif-difference-third"] as const;
const DIFFERENCE_ROW = ["What-if, compare, difference", "What-if, compare, difference, third"] as const;

/**
 * A scenario comparison (#1488, #2062): two or three of the member's succeeded runs at the station, each read through its own status and KPI routes, side
 * by side. The station's indicative headroom is shown once with each project's share of it; then the year without the project, each run, and each other
 * run less the first. Runs on different base cases are not set side by side. No mark picks a value; a value a run lacks is empty, never zero.
 */
function CompareRunsView({
  first,
  others,
  station,
  served,
  lang,
  onEnd,
}: {
  first: ScenarioRunListed;
  others: ScenarioRunListed[];
  station: string;
  served: ScenarioBaseCase | undefined;
  lang: Lang;
  onEnd: () => void;
}) {
  const { t } = useTranslation("headroom");
  const heading = useId();
  const runs = [first, ...others];
  // One query pair per run: the hooks are called for every place, an empty one with no run.
  const results = [
    useScenarioRun(first.run_id),
    useScenarioRun(others[0]?.run_id ?? null),
    useScenarioRun(others[1]?.run_id ?? null),
  ].slice(0, runs.length);
  const same = others.every((o) => sameBaseCase(first.base_case, o.base_case));
  const refused = results.map((r) => r.run.error ?? r.kpis.error).find((e) => e != null);
  const kpis = results.map((r) => r.kpis.data);
  const loaded = same && kpis.every((k) => k !== undefined);
  const compared = loaded ? runs.map((r, i) => ({ kpis: kpis[i]!, base_case: r.base_case })) : [];
  const rows: CompareRunsRow[] | null = loaded ? compareRuns(compared[0]!, compared.slice(1), station) : null;
  const parts: CompareRunsPartRow[] = loaded ? (compareRunParts(compared[0]!, compared.slice(1), station) ?? []) : [];
  // Each run headed by its parts' project rows, in the order entered.
  const head = (r: ScenarioRunListed) =>
    projectsAt(r, station).map((m, i) => (
      <span key={i} className="block">
        {projectText(t, m, lang)}
      </span>
    ));
  const projects = runs.flatMap((r) => headroomProjects(t, projectsAt(r, station), lang, true));
  const kinds = sidesOf(projects.map((p) => p.kind));
  const { figure, change } = figuresOf(t, lang);
  const cell = (v: number | null, kpi: string) => (v === null ? "" : figure(v, kpi));
  const cells = (r: CompareRunsRow | CompareRunsPartRow) => (
    <>
      {r.values.map((v, i) => (
        <td key={`v${i}`} data-testid={RUN_COLUMN[i]}>
          {cell(v, r.kpi)}
        </td>
      ))}
      {r.differences.map((d, i) => (
        <td key={`d${i}`} data-testid={DIFFERENCE_COLUMN[i]}>
          {d === null ? "" : change(d, r.kpi)}
        </td>
      ))}
    </>
  );
  // The file names one other run (#1767): offered for two runs only. The printed page takes every run.
  const second = others[0]!;
  const fileable = others.length === 1;
  const load = useHeadroom(station, "load").data;
  const reverse = useHeadroom(station, "reverse").data;
  const [failed, setFailed] = useState(false);
  const save = async () => {
    setFailed(false);
    try {
      const file = await gridData.getScenarioExport(first.run_id, "csv", lang, second.run_id);
      downloadFile(file.filename, file.text, "text/csv");
    } catch {
      setFailed(true);
    }
  };
  const runHeads = runs.map((r, i) => ({
    heading: t(RUN_ROW[i]!, { hash: r.spec_hash }),
    lines: projectsAt(r, station).map((m) => projectText(t, m, lang)),
  }));
  const headroomLines = kinds.map((k): [string, string] => {
    const h = k === "load" ? load : reverse;
    return [t(HEADROOM_ROW[k]), h ? withMW(h.reached90, lang) : t("What-if, headroom, none")];
  });
  return (
    <section className="space-y-2" data-testid="whatif-compare-runs" aria-labelledby={heading}>
      <h3 id={heading} className="font-semibold">
        {t("What-if, compare")}
      </h3>
      {refused != null && (
        <p role="alert" data-testid="whatif-compare-refused">
          {t(refusalRow(refused))}
        </p>
      )}
      {same ? (
        <Headroom station={station} kinds={kinds} projects={projects} />
      ) : (
        <p data-testid="whatif-compare-different">{t("What-if, compare, different base case")}</p>
      )}
      {rows && rows.length > 0 && <ScopeLine runs={runs} station={station} served={served} lang={lang} />}
      {rows && rows.length > 0 && (
        // A table wider than the tab scrolls sideways: the scrolling region takes the keyboard focus, so it can be scrolled without a pointer (WCAG 2.1.1).
        <div
          role="region"
          aria-labelledby={heading}
          tabIndex={0}
          className="overflow-x-auto focus-visible:outline focus-visible:outline-2 focus-visible:outline-accent"
        >
          <table className="w-full text-left text-xs" data-testid="whatif-compare-runs-table">
            <thead>
              <tr>
                <td />
                <th scope="col">{t("What-if, column, base")}</th>
                {runs.map((r) => (
                  <th key={r.run_id} scope="col">
                    {head(r)}
                  </th>
                ))}
                {others.map((r, i) => (
                  <th key={r.run_id} scope="col">
                    {t(DIFFERENCE_ROW[i]!)}
                  </th>
                ))}
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.kpi} data-testid="whatif-runs-kpi" data-kpi={r.kpi}>
                  <th scope="row" className="font-normal">
                    {t(`What-if, kpi, ${r.kpi}`)}
                  </th>
                  <td data-testid="whatif-base">{cell(r.base, r.kpi)}</td>
                  {cells(r)}
                </tr>
              ))}
            </tbody>
            {positionsOf(parts).map(({ position, type }) => (
              <tbody
                key={`${position}-${type}`}
                data-testid="whatif-runs-part"
                data-position={position}
                data-type={type}
              >
                <tr>
                  <th scope="rowgroup" colSpan={1 + runs.length * 2} className="pt-2 font-medium">
                    {partHead(t, lang, position, type, [])}
                  </th>
                </tr>
                {parts
                  .filter((r) => r.position === position && r.type === type)
                  .map((r) => (
                    <tr key={`${r.type}-${r.kpi}`} data-testid="whatif-runs-part-kpi" data-kpi={r.kpi}>
                      <th scope="row" className="font-normal">
                        {t(`What-if, kpi, ${r.kpi}`)}
                      </th>
                      <td data-testid="whatif-base" />
                      {cells(r)}
                    </tr>
                  ))}
              </tbody>
            ))}
          </table>
        </div>
      )}
      {rows && rows.length > 0 && (
        <div className="space-y-1" data-testid="whatif-compare-download">
          <div className="flex flex-wrap gap-2">
            {fileable && (
              <button type="button" className={button()} onClick={() => void save()} data-testid="whatif-compare-csv">
                {t("What-if, compare, download")}
              </button>
            )}
            <CompareReport
              runs={runHeads}
              rows={rows}
              parts={parts}
              headroom={headroomLines}
              station={station}
              createdAt={runs[runs.length - 1]!.created_at}
              lang={lang}
            />
          </div>
          {!fileable && <p data-testid="whatif-compare-csv-two">{t("What-if, compare, download, two runs")}</p>}
          {failed && (
            <p role="alert" data-testid="whatif-compare-download-failed">
              {t("Export, not created", { ns: "workbench-controls" })}
            </p>
          )}
        </div>
      )}
      <button type="button" className={button()} onClick={onEnd} data-testid="whatif-compare-end">
        {t("What-if, compare, end")}
      </button>
    </section>
  );
}

/**
 * The result as a file the data side makes (#1467), saved under the name it gives, as the station export saves its file; and every served station's hours
 * (#1650), offered once the station's hours have answered and not with `not_served` (the run is over the serving bound).
 */
function Download({
  runId,
  station,
  lang,
  children,
}: {
  runId: string;
  station: string | null;
  lang: Lang;
  children?: ReactNode;
}) {
  const { t } = useTranslation("headroom");
  const [failed, setFailed] = useState(false);
  const hourly = useScenarioHourly(runId, station, true);
  const served = hourly.isSuccess || (hourly.isError && !notServed(hourly.error));
  const save = async (format: StationExportFormat | "hourly") => {
    setFailed(false);
    try {
      const file =
        format === "hourly"
          ? await gridData.getScenarioRunHourlyExport(runId, lang)
          : await gridData.getScenarioExport(runId, format, lang);
      downloadFile(file.filename, file.text, format === "geojson" ? "application/geo+json" : "text/csv");
    } catch {
      setFailed(true);
    }
  };
  return (
    <div className="space-y-1" data-testid="whatif-download">
      <div className="flex gap-2">
        {(["csv", "geojson"] as const).map((format) => (
          <button
            key={format}
            type="button"
            className={button()}
            onClick={() => void save(format)}
            data-testid={`whatif-download-${format}`}
          >
            {t(`What-if, download, ${format}`)}
          </button>
        ))}
        {served && (
          <button
            type="button"
            className={button()}
            onClick={() => void save("hourly")}
            data-testid="whatif-download-hourly"
          >
            {t("What-if, download, hourly")}
          </button>
        )}
        {children}
      </div>
      {failed && (
        <p role="alert" data-testid="whatif-download-failed">
          {t("Export, not created", { ns: "workbench-controls" })}
        </p>
      )}
      <CopyLink />
    </div>
  );
}

/**
 * The run link (#2091): the page's address, which already names the run, the station and the language (#1719), copied with the async Clipboard API for a
 * colleague in the organisation. The polite status line says so; where the browser refuses the clipboard, a read-only field holds the address, selected.
 */
function CopyLink() {
  const { t } = useTranslation("headroom");
  const id = useId();
  const field = useRef<HTMLInputElement>(null);
  const [state, setState] = useState<{ copied: boolean; refused: string | null }>({ copied: false, refused: null });
  useEffect(() => field.current?.select(), [state.refused]);
  const copy = async () => {
    const href = window.location.href;
    try {
      await navigator.clipboard.writeText(href);
      setState({ copied: true, refused: null });
    } catch {
      setState({ copied: false, refused: href });
    }
  };
  return (
    <div className="space-y-1">
      <button type="button" className={button()} onClick={() => void copy()} data-testid="whatif-link-copy">
        {t("What-if, link, copy")}
      </button>
      <p role="status" className="text-xs text-mute" data-testid="whatif-link-status">
        {state.copied && t("What-if, link, copied")}
      </p>
      {state.refused !== null && (
        <>
          <label className="block text-xs" htmlFor={`${id}-link`}>
            {t("What-if, link, field")}
          </label>
          <input
            id={`${id}-link`}
            ref={field}
            readOnly
            value={state.refused}
            onFocus={(e) => e.currentTarget.select()}
            className="min-h-7 w-full rounded-ctl border border-line bg-surface px-2 max-desk:min-h-11"
            data-testid="whatif-link-field"
          />
        </>
      )}
    </div>
  );
}

const HEADROOM_ROW: Record<HeadroomKind, string> = {
  load: "What-if, headroom, added demand",
  reverse: "What-if, headroom, added generation",
};

/** A project read against the headroom: its kind, its size in kW and, in a comparison or a combined project, its "What-if, my scenarios, project" row. */
interface HeadroomProject {
  kind: Kind;
  size: number;
  label?: string | undefined;
}

/**
 * The substation's indicative headroom of each side the projects bear on, from the hook the Headroom tab reads, shown once, and each project's size as a
 * share of it on the sides its kind bears on.
 */
function Headroom({
  station,
  kinds,
  projects,
}: {
  station: string;
  kinds: HeadroomKind[];
  projects: HeadroomProject[];
}) {
  return (
    <dl className="space-y-1" data-testid="whatif-headroom">
      {kinds.map((k) => (
        <HeadroomSide key={k} station={station} kind={k} projects={projects} />
      ))}
    </dl>
  );
}

function HeadroomSide({
  station,
  kind,
  projects,
}: {
  station: string;
  kind: HeadroomKind;
  projects: HeadroomProject[];
}) {
  const { t, i18n } = useTranslation("headroom");
  const lang = i18n.language as Lang;
  const h = useHeadroom(station, kind).data;
  const shareOf = (size: number) => (h && h.reached90 > 0 ? (size / 1000 / h.reached90) * 100 : undefined);
  return (
    <div data-testid="whatif-headroom-side" data-kind={kind}>
      <dt>{t(HEADROOM_ROW[kind])}</dt>
      <dd className="font-medium">{h ? withMW(h.reached90, lang) : t("What-if, headroom, none")}</dd>
      {projects.map((p, i) => {
        const share = shareOf(p.size);
        // A part's share is shown only on the sides its kind bears on (HEADROOM_KINDS).
        if (!HEADROOM_KINDS[p.kind].includes(kind)) return null;
        if (p.label === undefined && share === undefined) return null;
        return (
          <dd key={i} className="text-xs" data-testid="whatif-share">
            {p.label !== undefined && <span className="block">{p.label}</span>}
            {share !== undefined && t("What-if, share", { share: `${nf(share, lang, 1)}%` })}
          </dd>
        );
      })}
    </div>
  );
}
