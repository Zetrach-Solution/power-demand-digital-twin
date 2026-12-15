# 0050. The research lane reads every dataset, and a result is promoted by forward scoring

- Date: 2026-11-25
- Decided by: the project lead (in the Lead session, 2026-11-25: the research lane has open access to every dataset the project holds, the purchased NDA smart-meter data in `proprietary` included; no data is sealed away from it; NDA rows may be read through the AI service provider), and the Lead (the three defaults for the production side in points 3 to 5, which stand until the project lead says otherwise)
- Status: proposed (accepted when the pull request that carries it merges on the reviewer's verdict and the Validator's READY at its head, decision 0047); amended by 0069 (point 3: the production estimate's discipline 1 and C17 are gone) and by 0080 (point 5, for the intake of the manuscript's engine only: it is promoted on the FY2024 evaluation set, not scored forward)
- Amends:
  - 0036 point 5, for the research lane: the ban on learning from measured flows and examiner statistics before the hold-out contract merges no longer binds the research lane;
  - 0036 point 7, for the research lane: a research model may learn from `proprietary`; no production engine does;
  - 0019 §2, the research lane's bullet "truth stays behind it": the research lane reads truth directly;
  - 0049, Scheduling and the guardrail, rule 4, the words "registered or not": the rule binds the steps of the production estimate;
  - CLAUDE.md discipline 1 and `docs/HOLDOUT_CONTRACT.md`, as worded in this pull request.

## Context

Decision 0036 point 5 kept every engine and every fitted model, of any class, registered or not, in this repository or the exploration lane, from learning from measured flows or examiner statistics outside the calibration area until the hold-out contract merged. The research lane could not test a supervised or forecast method at all while that contract was a draft. On 2026-11-24 the Validator lens set out three ways to seal a hold-out away from the research lane (by area, by station, by time; a note in the Lead's state folder). Each cost the lane data, and none could be renewed once spent except the time seal.

On 2026-11-25 the project lead ruled that the research lane has free access to every dataset, the public data the project has curated and the purchased NDA data alike, decides itself how to use it, and that nothing is sealed. None of the three seals is taken up. Asked in the same session, the project lead allowed NDA rows to be read through the AI service provider: a Claude session may read them.

## Decision

1. **The research lane reads every dataset.** That covers the platform's data products, `validation` (measured flows and the answer key), the examiner statistics (sales, municipal, area supply-demand) and `proprietary`. A research model may learn from any of them, in any area, by any design the lane chooses. Nothing is sealed away from the lane, and no hold-out split is registered for it.
2. **NDA data through the AI provider.** A Claude session may read `proprietary` rows, although they travel through the provider's service. NDA data goes to no other third party.
3. **The production estimate keeps discipline 1 and C17.** The production estimate is every engine registered in this repository (each is class R today) and anything published. Outside the calibration area, no measured flow and no examiner statistic enters a class R engine, and 0036 point 5 binds it as before: until the hold-out contract's section 7 checks are built and green, no engine of any class learns from measured flows or examiner statistics on the production side. C17 keeps its code and its scope; `dbt/firewall_check.py` keeps its. If truth entered the published engine, the accuracy published against truth would be in-sample.
4. **NDA data stays out of every delivered artifact**: no member page, no export, no release, no paper figure (C12, C13, `dt/disclosure`). No production engine learns from `proprietary`; changing that needs a decision of the project lead.
5. **A research result is promoted frozen and scored forward.**
   - It is frozen first: its code tag, the sha256 of each model artifact and its configuration are recorded with the time of the freeze, where the Validator reads them.
   - It is then scored on data loaded after that time, and only on such data. The Validator scores it with the standard scorer, against the champion at its tag on the same rows, and checks from the load records that every scored row was loaded after the freeze.
   - The claim names its engine class, the baseline tag, the denominator and the validator's metric (decision 0026). A result that learned from measured flows or examiner statistics outside TEPCO is class S, F or W, never class R (0036 points 1 and 2), and enters production under point 3.
   - Promotion is the boundary of 0019 §2: one pull request, with the model card and the forward-scoring report.
   - This restricts no access. It is how a claim of improvement stays checkable without a sealed set.
6. **Reading truth for analysis and scoring** is unchanged on both sides (decision 0003).

## Mainstream equivalent

An open research sandbox beside a gated production model, with a champion and challengers, is the ordinary arrangement in applied machine learning. Without a sealed test set, the standard check is a prospective, out-of-time test: freeze the model, then score it on data that did not exist when it was frozen, as forecasting competitions do in their live rounds. It is the forward end of the rolling-origin evaluation 0036 already names. A sealed hold-out for the lab was weighed (the three options of 2026-11-24) and not taken up.

## Consequences

- The research lane can try supervised and forecast methods on every area now, without waiting for the hold-out contract.
- `docs/HOLDOUT_CONTRACT.md` governs engines on the production side only; the research lane is outside it.
- Every result the research lane offers for promotion waits for data loaded after its freeze. The forward window is what limits how fast a result can be promoted.
- A research result's scores on data it may have seen (any row loaded before its freeze) are development scores and are not reported as a challenger score.
- Rules out: a class R claim from a model that learned from truth outside TEPCO; any NDA-derived value in a delivered artifact; a promotion scored on data loaded before the freeze.
- 0036, 0019 and 0049 carry a forward pointer to this record.

## Evidence

- The project lead's ruling of 2026-11-25 in the Lead session, recorded in the Lead's state folder (`rulings/research_open_access_2026-11-25.md`), with the answer on reading NDA rows through the AI provider.
- The three seal options: `research/holdout_options_2026-11-24.md` in the Lead's state folder, marked not taken up.
- The pull request that carries this record.
