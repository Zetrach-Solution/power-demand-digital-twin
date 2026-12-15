# 0036. The answer key is a registered hold-out, and engines have classes

- Date: 2026-10-23
- Decided by: project lead
- Status: superseded by 0069; earlier amended by 0050 (point 5 and point 7, for the research lane: it reads every dataset, `proprietary`
  included, with no sealed hold-out; the production side keeps both points)
- Amends:
  - 0034's "Unchanged" list, for the validation firewall (C17): it is re-scoped here, not removed;
  - 0017 point 1 (estimation-method work stays stopped), for engine classes S and F only;
  - CLAUDE.md discipline 1 and the README's "what it is not", as worded in this pull request.

## Context

On 2026-10-23, in the Lead session, the project lead said, paraphrased:
- public measured distribution flows may enter an engine when there is a real need, because supervised learning needs labels as well as inputs;
- the ESI member companies care more about how flows will change than about how past flows can be reproduced;
- the current estimator cannot forecast without assumed future weather, assumed changes in gridded attributes such as population, and future transmission flows (it takes its shape from them by the residual method);
- forecasting therefore comes onto the schedule earlier than planned; otherwise the twin stays a reproduction and never reaches scenario-based what-if analysis;
- the most urgent work is a framework solid enough to scale up on.

The project lead accepted the Lead's draft rule (issue [Zetrach-Solution/power-grid-dt-history#862](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/862)) the same evening.

Until now, discipline 1 kept every measured flow and every examiner statistic off the estimating side for every engine. That rule is what makes the claim "how far public data alone reaches" checkable, and it stays exactly as strong for the engine class that claim is about. What changes is that it no longer forbids a different kind of engine, as long as that engine has a different, equally fenced answer key.

## Decision

1. **Every engine has a class, registered under decision 0034's seam and named in every claim made from its output.**
   - **R, reconstruction.** Infers the past from public covariates, with no measured flow and no examiner statistic from outside the calibration area. estimate-0.6.5 and its challengers are class R.
   - **S, supervised reconstruction.** Infers the past and learns from public measured flows as labels.
   - **F, forecast.** Projects forward in time from inputs known as of an issue time.
   - **W, scenario.** Projects the consequence of a stated assumption ("what if").
2. **Class R keeps discipline 1 unchanged.** Outside the calibration area, no measured flow and no examiner statistic enters a class R engine. Leave-one-out and similar designs stay forbidden for class R. The paper's claim and the frozen Paper A baseline are class R, and nothing in this record weakens them.
3. **For classes S, F and W, the answer key is a registered hold-out.**
   - Before an engine's first fit, a split is registered and frozen: held-out stations, held-out areas and a held-out time window.
   - Nothing in the held-out partition is reachable from the engine's training or fitting path. That includes model selection, hyper-parameter tuning and feature preparation: any scaler, encoder or statistic is fitted on the training partition only. A contract enforces this the way C17 enforces discipline 1 today. Its scope is derived from the registry, and its self-test proves it still bites; a checker that narrows fails.
   - Results are reported on all three hold-outs and scored by the Validator. A claim of improvement still names its baseline tag, its denominator and the validator's metric (decision 0026).
   - Spatial generalisation is shown on the area hold-out. The transfer failures in `docs/REJECTED.md` (seasonal correction, degree-days, uncertainty bands) are the reason this test exists, not a ban on attempting it.
4. **Examiner statistics** (sales, municipal and area supply-demand statistics) may be targets or features for classes S, F and W, and fall under the same hold-out rule. They never reach a class R engine.
5. **Until the contract in point 3 has merged, no engine and no model fit of any class, registered or not, in this repository or the exploration lane, learns from measured flows or examiner statistics outside the calibration area.** C17 stays exactly as it is and enforces this where it can see; elsewhere it is binding as a rule. Reading truth for analysis and scoring is unchanged (decision 0003).
6. **Output stays separate.** An engine's output reaches shared tables and the publication database only as decision 0034 allows for challengers. Every published figure carries its engine class. Class R figures may keep saying "estimated from public data only"; class S figures say they learned from measured flows.
7. **Proprietary NDA data enters no engine of any class.** The NDA line (contracts C12 and C13, `dt/disclosure`) is untouched by this record.

## Mainstream equivalent

Supervised machine learning with a frozen, registered test set, and grouped cross-validation (by station and by area) for spatial generalisation. Forecast evaluation by rolling-origin backtests with as-of features (the M-competition and GEFCom practice). These are used as they are; the project's addition is that the hold-out is fenced by a machine-checked contract rather than by convention.

## Consequences

- A follow-up pull request from the platform engineer adds the engine class to the registry and to `governance/firewall_scope.py`, and adds the hold-out contract and its self-test. It also rewrites `docs/DATA_CONTRACT.md` §5.1 to match. That pull request widens the firewall's scope definition, so the project lead merges it (decision 0035 §3).
- The Validator builds the evaluation harness: registered splits, backtests, probabilistic metrics.
- The build order is in issue [#249](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/249): the engine seam ([#235](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/235)–[#239](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/239)), a time axis in the data platform, historical ETL, the evaluation harness, experiment tracking, then the first forecast engine ([Zetrach-Solution/power-grid-dt-history#860](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/860)).
- `docs/REJECTED.md` entries bind class R. A scope line saying so is added by its owner, the estimation role, in its own pull request; where an entry also binds other classes, it says so.
- When the hold-out contract merges, the README's line that measured truth is "used only to score" is rewritten for the classes that train on it.
- Ruled out: any engine reading measured flows before point 5 holds; a class S or F result reported without its hold-out scores; a class R claim made from a class S or F output.

## Evidence

- Issue [Zetrach-Solution/power-grid-dt-history#862](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/862) (the draft rule, accepted by the project lead on 2026-10-23).
- Issue [#249](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/249) (the framework plan), [Zetrach-Solution/power-grid-dt-history#860](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/860) (forecast track), [#248](https://github.com/Zetrach-Solution/power-demand-digital-twin/issues/248) (assistant).
- README: the engine "is not a forecast"; anything forward-looking belongs in a different package.
- `dt/ingest/etl_msm_gpv.py` keeps weather forecast hours 0–2 only, so as-of forecasting needs new ingestion ([Zetrach-Solution/power-grid-dt-history#860](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/860)).
