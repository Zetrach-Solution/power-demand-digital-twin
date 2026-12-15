# 0026. One way to version: semantic versions on releases, run ids for experiments, one baseline for every comparison

- Date: 2026-10-09
- Decided by: project lead
- Status: accepted, amended by 0072 (point 5: a change is recorded as a changelog fragment, and the release's last pull request assembles the entry) and by 0080 (points 1, 3 and 4, for models: a model's version is its MLflow registry version, production runs what a `data-platform-X.Y.Z` release names, and no new `estimate-X.Y.Z` tag is set)
- Amended: 2026-10-10 by the project lead: the estimate has never been released, so its current version is
  `estimate-0.6.5`, not `estimate-6.5.0` (point 1 and Consequences)

## Context

On 2026-10-09 the project lead described a pattern in the team's output:
- versions named `v1`, `v1a`, `v1b`, `v2`, with no log of what each changed;
- comparisons whose denominator or baseline is not stated;
- agents that "fix" each other's work against different baselines;
- optimisation that picks whatever makes a number look good;
- superseded intermediate material that is never removed;
- records whose format changes from one conversation to the next.

What `main` holds at cd51393 bears this out:

- **Version labels in file names: 23 files outside `legacy/`.** Examples:
  - `national_verdict_v4.py`, which writes `national_verdict_v5.csv` and `national_verdict_v6.csv`;
  - `station_levels_v6.csv` and `station_levels_v7.csv`;
  - `micro_accuracy_v62.csv`, `lf_adj_v5.py`, `build_mesh_allocation_v2.py` and `build_v5r_reconciled.py`;
  - `grid_platform_v0.py`, added on 2026-10-08.

  None says what changed between its versions.
- **One git tag** (`freeze-v65-paperA`), and **one changelog** (`contracts/CHANGELOG.md`). The estimate, the map and the
  data platform have neither.
- The only part of the project that already versions properly is the contract layer: semantic versions, a changelog,
  and `contracts/COMPATIBILITY.md`. This record extends that practice to everything that is released.

## Mainstream equivalent

- **Semantic Versioning 2.0.0** (semver.org): `MAJOR.MINOR.PATCH`, where the version says what kind of change it is.
- **Keep a Changelog 1.1.0** (keepachangelog.com): one changelog per product, newest entry first, fixed sections.
- **Git tags and GitHub Releases**: the version lives in the repository's history, not in file names.
- **A model registry with champion and challenger** (MLflow Model Registry aliases): one released model is the
  champion, and a candidate is compared with it on the same frozen evaluation set before it can replace it.
- **A pre-registered evaluation protocol**: the evaluation set, its denominator and the metrics are fixed before the
  result is seen, so a change cannot pick the subset where it looks best.

## Decision

1. **Three products carry semantic versions.**

   | Product | Tag | Current version |
   |---|---|---|
   | The estimate (the engine's published output) | `estimate-X.Y.Z` | `estimate-0.6.5`, the "v6.5" of Paper A, which was never released; the local tag `freeze-v65-paperA` marks the same commit |
   | The grid platform (the grid data and its map) | `grid-X.Y.Z` | Demo 1 is released as `grid-0.1.0` |
   | The data platform (catalog, runs, freshness) | `data-platform-X.Y.Z` | Demo 2 is released as `data-platform-0.1.0` |

   The contract layer keeps its own versions, as `contracts/COMPATIBILITY.md` defines them.

   For the estimate, the version says what a reader may compare:
   - **MAJOR**: the method or the scope changes, so results before and after are not comparable without a bridge;
   - **MINOR**: new or corrected input data under the same method and scope, so values move and the changelog
     states by how much;
   - **PATCH**: no persisted value moves beyond float round-off (1e-9 MW).

   Until the project lead declares the estimate released as `estimate-1.0.0`, it stays in `0.Y.Z`, as Semantic
   Versioning item 4 provides for work not yet released: Y plays MAJOR's role and Z plays MINOR's and PATCH's.
   `0.6.5` keeps the digits of the "v6.5" that Paper A and the team already use; the next method is `0.7.0`.

   For the platforms, MAJOR means a consumer must change, MINOR means something new, and PATCH means a fix.
2. **A version lives in a tag and a changelog, never in a name.**
   - No new file, module, table or column is named with a version or a state, such as `_v2`, `_v1b`, `_new`, `_old`,
     `_final` or `_tmp`.
   - The 23 existing names are renamed when their file is next changed for another reason. They are not renamed in
     bulk, because a bulk rename breaks references for no gain in the result.
   - A tag is set by the operator, after the release's gate run. It goes only on a `main` commit that the gate
     merged or that the project lead merged.
   - **Tags are immutable.** A tag is never moved, deleted or pushed again. A correction is the next version. A
     moved tag would silently change every baseline that point 4 relies on.
   - No tag is set before this record is accepted.
3. **An experiment is not a version.** Work in progress and the research lane have run ids (the run registry, later
   MLflow), never version labels. Only a result that is promoted becomes a release, and a release gets the next
   version.
4. **Every comparison has one baseline and one denominator.** A claim that something improved states:
   - the baseline, which is a released tag;
   - the evaluation set, with its denominator on the station-count ladder and its period;
   - the metric, computed by the validator's scorer.

   Further rules:
   - The current release is the champion. A candidate is scored against it on the same evaluation set, and every
     area and every metric of the protocol is reported, not a chosen subset.
   - Changing the evaluation set is a change of its own, with its own record. It is never made in the same change
     that claims an improvement.
   - A role that changes another role's output compares against the same released tag, not against its own copy.
5. **One changelog per product**, at `docs/changelog/<product>.md`, in the Keep a Changelog format. Each release has
   one entry, newest first, with the same fields every time:

   | Field | Content |
   |---|---|
   | Version and date | `## [grid-0.1.0] - 2026-10-16` |
   | Changed | What a user sees differently, in plain words |
   | Baseline | The tag it is compared against |
   | Scope | The denominator and the period |
   | Numbers | The validator's figures, from `docs/key_numbers.json` or the scorer's output |
   | Pull requests | Links |

   The delivering role writes the entry in the release's last pull request. The reviewer refuses a release without
   one.
6. **Only the current version stays on `main`.** A superseded file, page or output is removed in the change that
   supersedes it. The tag and git history keep it. No document keeps "old version" sections; it links the tag instead.
7. **Records use fixed templates.** Agents fill these in and do not restyle them:
   - the pull request (`.github/pull_request_template.md`);
   - the decision record (this format);
   - the changelog entry (point 5);
   - the weekly status update in Linear (three lines: status, what changed, what needs the project lead).

## Consequences

- The PM's calendar, the meeting packs and Linear name the demos by their versions (`grid-0.1.0`,
  `data-platform-0.1.0`), not "v0".
- Platform:
  - adds one check to `check_contracts.py` that refuses a new tracked path named with a version or a state (point 2)
    and passes the existing 23;
  - writes `docs/changelog/` with the first entries;
  - adds `.github/pull_request_template.md`, which does not exist yet;
  - starts after Demo 1, and owns both.
- The operator tags each release after its gate run. `docs/charter/roles/operator.md` gains tagging in section 2 in the
  implementing pull request; until then no tag is set.
- This record is accepted by the project lead's approval of the pull request that carries it. Before that approval it
  binds nobody, and a declined pull request leaves no record.
- The writer adds the terms (release, champion, baseline, evaluation set) to `docs/GLOSSARY.md` before they are used
  in prose.
- Nothing already published changes. `estimate-0.6.5` is a name for what exists, not a new release.

## Evidence

- The project lead said (project lead, 2026-10-09, Lead session):
  - development naming needs a professional standard, `x.x.x` rather than v0 or v1,
    or it soon becomes a mess;
  - without one, it is unclear what each version changed, what the denominator is or what the baseline is;
  - different agents can even end up working across one another against different
    baselines;
  - optimisation ends up selective, aimed only at making the numbers look good;
  - some intermediate material can be deleted, keeping only the latest version;
  - records of every kind should be concise and easy to follow, and today their styles
    are inconsistent.
- Measured on `main` at cd51393: the file names, tags and changelogs listed under Context.
