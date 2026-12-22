import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState, type FormEvent } from "react";
import { useTranslation } from "react-i18next";
import { useHeadroom, useMyScenarioRuns, useScenarioRun } from "@/data/hooks";
import { gridData } from "@/data/index";
import type { HeadroomKind, Lang, ScenarioRunListed, ScenarioSpec, StationExportFormat } from "@/data/types";
import { button } from "@/lib/controlStyles";
import { downloadFile } from "@/lib/export";
import { nf } from "@/lib/time";
import { withMW } from "@/lib/units";
import { useGrid } from "@/state/store";
import { scenarioRunOf } from "@/state/url";
import {
  FIELDS,
  HEADROOM_KINDS,
  KINDS,
  alreadyRun,
  boundOf,
  compareRows,
  compareRuns,
  outOfRange,
  projectOf,
  refusalRow,
  sameBaseCase,
  sizeKw,
  specOf,
  type CompareRow,
  type CompareRunsRow,
  type Field,
  type Kind,
  type Modification,
  type Profile,
  type Values,
} from "./whatIf";

const FIELD_ROW: Record<Field, string> = {
  size_kw: "What-if, size",
  power_kw: "What-if, power",
  duration_h: "What-if, duration",
  round_trip_efficiency: "What-if, efficiency",
};
const KIND_ROW: Record<Kind, string> = {
  add_load: "What-if, kind, demand",
  add_storage: "What-if, kind, storage",
  add_pv: "What-if, kind, pv",
};
const efficiency = boundOf("add_storage", "round_trip_efficiency").default;
const START: Values = {
  size_kw: "",
  power_kw: "",
  duration_h: "",
  round_trip_efficiency: efficiency === undefined ? "" : String(efficiency),
};

/**
 * ?run=<uuid> on the address, so a reload resumes the run, and ?compare=<uuid> for a scenario comparison's second run (#1488), dropped when null; every
 * other parameter is left as it is.
 */
function writeRun(runId: string, compare: string | null = null) {
  const p = new URLSearchParams(window.location.search);
  p.set("run", runId);
  if (compare === null) p.delete("compare");
  else p.set("compare", compare);
  window.history.replaceState(window.history.state, "", `${window.location.pathname}?${p}`);
}

/** The two runs the address names for a comparison, in the order ticked; none when it does not name two. */
function picksOf(p: URLSearchParams): string[] {
  const first = scenarioRunOf(p);
  const second = scenarioRunOf(p, "compare");
  return first && second && first !== second ? [first, second] : [];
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

/** A listed run's first modification at the station: the project a comparison reads there. */
const projectAt = (r: ScenarioRunListed, station: string | null) =>
  (r.modifications ?? []).find((m) => m.station_id === station);

/**
 * The headroom page's What-if tab (#1440): a project at the selected substation (added load, storage or added PV) run on the served base case through the
 * scenario routes, and the year without it beside the year with it, next to the substation's indicative headroom. It names no verdict.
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
  const [kind, setKind] = useState<Kind>("add_load");
  const [profile, setProfile] = useState<Profile>("flat");
  const [values, setValues] = useState<Values>(START);
  const [runId, setRunId] = useState(() => scenarioRunOf(new URLSearchParams(window.location.search)));
  const [submitted, setSubmitted] = useState<{ kind: Kind; size: number } | null>(null);
  const [again, setAgain] = useState(false);
  // A scenario comparison's two runs, in the order ticked (#1488); a third tick replaces the older one.
  const [picks, setPicks] = useState(() => picksOf(new URLSearchParams(window.location.search)));
  const listed = useMyScenarioRuns();
  const queries = useQueryClient();
  const submit = useMutation({
    mutationFn: (spec: ScenarioSpec) => gridData.submitScenario(spec),
    onSuccess: (a) => {
      setRunId(a.run_id);
      setAgain(alreadyRun(a));
      setPicks([]);
      writeRun(a.run_id);
      void queries.invalidateQueries({ queryKey: ["scenario-runs"] });
    },
  });
  const { run, kpis } = useScenarioRun(runId);
  // A listed run is re-opened as a reload resumes it: its station selected, its id on the address.
  const reopen = (r: ScenarioRunListed) => {
    const first = r.modifications?.[0];
    if (first) {
      const p = projectOf(first);
      if (p.kind) setSubmitted({ kind: p.kind, size: p.size });
      if (p.station !== focus) select(p.station);
    }
    setAgain(false);
    setPicks([]);
    setRunId(r.run_id);
    writeRun(r.run_id);
  };
  // Ticking a run for a comparison: two ticked set them side by side, the first on ?run= and the second on ?compare=.
  const pick = (r: ScenarioRunListed) => {
    const next = picks.includes(r.run_id) ? picks.filter((x) => x !== r.run_id) : [...picks, r.run_id].slice(-2);
    setPicks(next);
    if (next.length === 2) {
      setAgain(false);
      setRunId(next[0]!);
      writeRun(next[0]!, next[1]!);
    } else if (runId) writeRun(runId);
  };
  const endCompare = () => {
    setPicks([]);
    if (runId) writeRun(runId);
  };
  const all = listed.data?.pages.flatMap((p) => p.runs) ?? [];
  const pair = picks.flatMap((x) => all.filter((r) => r.run_id === x));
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

  const problems = FIELDS[kind].map((f) => [f, outOfRange(values[f], boundOf(kind, f))] as const);
  const valid = problems.every(([, p]) => p === null);
  const refused = base.error ?? submit.error ?? run.error ?? kpis.error;
  const status = run.data?.status;
  const rows = kpis.data ? compareRows(kpis.data, focus) : [];
  const comparing = pair.length === 2;

  const onSubmit = (e: FormEvent) => {
    e.preventDefault();
    if (!base.data || !valid) return;
    setSubmitted({ kind, size: sizeKw(kind, values) });
    submit.mutate(specOf(base.data, focus, kind, values, profile));
  };

  return (
    <div className="space-y-3 p-3 text-sm" data-testid="whatif">
      <section>
        <h3 className="font-semibold">{t("What-if, heading")}</h3>
        <p className="mt-1 text-mute">{t("What-if, intro")}</p>
      </section>
      <form className="space-y-2" onSubmit={onSubmit} noValidate data-testid="whatif-form">
        <label className="block" htmlFor={`${id}-kind`}>
          {t("What-if, kind")}
        </label>
        <select
          id={`${id}-kind`}
          className="min-h-7 w-full rounded-ctl border border-line bg-surface px-2 max-desk:min-h-11"
          value={kind}
          onChange={(e) => setKind(e.target.value as Kind)}
          data-testid="whatif-kind"
        >
          {KINDS.map((k) => (
            <option key={k} value={k}>
              {t(KIND_ROW[k])}
            </option>
          ))}
        </select>
        {problems.map(([f, problem]) => {
          const b = boundOf(kind, f);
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
                className="min-h-7 w-full rounded-ctl border border-line bg-surface px-2 max-desk:min-h-11"
                value={values[f]}
                onChange={(e) => setValues({ ...values, [f]: e.target.value })}
                aria-invalid={values[f] !== "" && problem !== null}
                aria-describedby={problem && values[f] !== "" ? `${id}-${f}-range` : undefined}
                data-testid={`whatif-${f}`}
              />
              {problem && values[f] !== "" && (
                <p id={`${id}-${f}-range`} className="mt-0.5 text-xs" data-testid="whatif-range">
                  {t(problem.row, { min: nf(problem.min, lang, 3), max: nf(problem.max, lang, 3) })}
                </p>
              )}
            </div>
          );
        })}
        {kind === "add_load" && (
          <>
            <label className="block" htmlFor={`${id}-profile`}>
              {t("What-if, profile")}
            </label>
            <select
              id={`${id}-profile`}
              className="min-h-7 w-full rounded-ctl border border-line bg-surface px-2 max-desk:min-h-11"
              value={profile}
              onChange={(e) => setProfile(e.target.value as Profile)}
              data-testid="whatif-profile"
            >
              <option value="flat">{t("What-if, profile, flat")}</option>
              <option value="demand">{t("What-if, profile, demand")}</option>
            </select>
          </>
        )}
        <button
          type="submit"
          className={button(true)}
          disabled={!base.data || !valid || submit.isPending}
          data-testid="whatif-submit"
        >
          {t("What-if, submit")}
        </button>
      </form>
      <div aria-live="polite" className="space-y-1">
        {refused != null && (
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
      {comparing && (
        <CompareRunsView first={pair[0]!} second={pair[1]!} station={focus} lang={lang} onEnd={endCompare} />
      )}
      {!comparing && status === "succeeded" && rows.length > 0 && <Compare rows={rows} lang={lang} />}
      {!comparing && status === "succeeded" && runId && <Download runId={runId} lang={lang} />}
      {!comparing && status === "succeeded" && (
        <Headroom
          station={focus}
          kinds={HEADROOM_KINDS[submitted?.kind ?? kind]}
          projects={submitted ? [{ size: submitted.size }] : []}
        />
      )}
      {mine}
      <p className="text-xs text-mute">{t("What-if, caveat")}</p>
    </div>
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
      <h3 id={heading} className="font-semibold">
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
              {r.status === "succeeded" && projectAt(r, station) && (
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
              <button
                type="button"
                id={`${heading}-${r.run_id}`}
                className="w-full rounded-ctl border border-line px-2 py-1 text-left hover:bg-surface max-desk:min-h-11"
                onClick={() => onOpen(r)}
                data-testid="whatif-run"
                data-run={r.run_id}
                data-status={r.status}
              >
                <span className="block text-xs text-mute">
                  {when.format(new Date(r.created_at))} · {t(`What-if, status, ${r.status}`)}
                </span>
                {(r.modifications ?? []).map((m, i) => (
                  <span key={i} className="block">
                    {projectText(t, m, lang)}
                  </span>
                ))}
              </button>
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

const ENERGY = /_kwh$/;

/** A KPI's value with its unit, and a change with its sign. */
function figuresOf(t: Translate, lang: Lang) {
  const unit = (kpi: string) => t(ENERGY.test(kpi) ? "What-if, unit, energy" : "What-if, unit, hours");
  const figure = (v: number, kpi: string) => `${nf(v, lang, 0)} ${unit(kpi)}`;
  const change = (v: number, kpi: string) => `${v > 0 ? "+" : ""}${figure(v, kpi)}`;
  return { figure, change };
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

/**
 * A scenario comparison (#1488): two of the member's succeeded runs at the station, each read through its own status and KPI routes, side by side. The
 * station's indicative headroom is shown once with each project's share of it; then the year without the project, each run, and the second less the first.
 * Runs on different base cases are not set side by side. No mark picks a value; a value a run lacks is empty, never zero.
 */
function CompareRunsView({
  first,
  second,
  station,
  lang,
  onEnd,
}: {
  first: ScenarioRunListed;
  second: ScenarioRunListed;
  station: string;
  lang: Lang;
  onEnd: () => void;
}) {
  const { t } = useTranslation("headroom");
  const heading = useId();
  const a = useScenarioRun(first.run_id);
  const b = useScenarioRun(second.run_id);
  const same = sameBaseCase(first.base_case, second.base_case);
  const refused = a.run.error ?? a.kpis.error ?? b.run.error ?? b.kpis.error;
  const rows: CompareRunsRow[] | null =
    same && a.kpis.data && b.kpis.data
      ? compareRuns(
          { kpis: a.kpis.data, base_case: first.base_case },
          { kpis: b.kpis.data, base_case: second.base_case },
          station,
        )
      : null;
  const head = (r: ScenarioRunListed) => {
    const m = projectAt(r, station);
    return m ? projectText(t, m, lang) : "";
  };
  const projects = [first, second].flatMap((r) => {
    const m = projectAt(r, station);
    return m ? [{ kind: m.type, label: projectText(t, m, lang), size: projectOf(m).size }] : [];
  });
  const kinds = KINDS.flatMap((k) => HEADROOM_KINDS[k]).filter(
    (k, i, all) => all.indexOf(k) === i && projects.some((p) => HEADROOM_KINDS[p.kind].includes(k)),
  );
  const { figure, change } = figuresOf(t, lang);
  const cell = (v: number | null, kpi: string) => (v === null ? "" : figure(v, kpi));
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
      {rows && rows.length > 0 && (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs" data-testid="whatif-compare-runs-table">
            <thead>
              <tr>
                <td />
                <th scope="col">{t("What-if, column, base")}</th>
                <th scope="col">{head(first)}</th>
                <th scope="col">{head(second)}</th>
                <th scope="col">{t("What-if, compare, difference")}</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.kpi} data-testid="whatif-runs-kpi" data-kpi={r.kpi}>
                  <th scope="row" className="font-normal">
                    {t(`What-if, kpi, ${r.kpi}`)}
                  </th>
                  <td data-testid="whatif-base">{cell(r.base, r.kpi)}</td>
                  <td data-testid="whatif-first">{cell(r.first, r.kpi)}</td>
                  <td data-testid="whatif-second">{cell(r.second, r.kpi)}</td>
                  <td data-testid="whatif-difference">{r.difference === null ? "" : change(r.difference, r.kpi)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <button type="button" className={button()} onClick={onEnd} data-testid="whatif-compare-end">
        {t("What-if, compare, end")}
      </button>
    </section>
  );
}

/** The result as a file the data side makes (#1467), saved under the name it gives, as the station export saves its file. */
function Download({ runId, lang }: { runId: string; lang: Lang }) {
  const { t } = useTranslation("headroom");
  const [failed, setFailed] = useState(false);
  const save = async (format: StationExportFormat) => {
    setFailed(false);
    try {
      const file = await gridData.getScenarioExport(runId, format, lang);
      downloadFile(file.filename, file.text, format === "csv" ? "text/csv" : "application/geo+json");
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
      </div>
      {failed && (
        <p role="alert" data-testid="whatif-download-failed">
          {t("Export, not created", { ns: "workbench-controls" })}
        </p>
      )}
    </div>
  );
}

const HEADROOM_ROW: Record<HeadroomKind, string> = {
  load: "What-if, headroom, added demand",
  reverse: "What-if, headroom, added generation",
};

/** A project read against the headroom: its size in kW and, in a comparison, its "What-if, my scenarios, project" row. */
interface HeadroomProject {
  size: number;
  label?: string;
}

/**
 * The substation's indicative headroom of each side the projects bear on, from the hook the Headroom tab reads, shown once, and each project's size as a
 * share of it.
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
