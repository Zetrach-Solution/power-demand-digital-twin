# Template: experiment brief

*The brief for one experiment (`docs/EXPERIMENTATION.md`). Copy everything below the
first rule into a new GitHub issue labelled `kind/build` and `experiment`. These sections
are also the README of the experiment's workspace: `python -m dt experiment new` reads
them from this file, so a section changes here and nowhere else. Everything down to the
decision rule is filled in before the first run.*

---

**Title:** [experiment] one-line claim

## Claim
What changes, and the effect expected. If someone outside the team suggested it,
their words verbatim, with the date.

## Mechanism
Why it should work. Which error component it acts on (see `docs/ACCURACY.md`).

## Headroom
How large that component is in the current scores, and therefore the largest gain
this could deliver. If the expected effect exceeds it, say so here.

## Evaluation data (the data-leakage control, decision 0069)
Does it use data? Is that data public observation, or validation truth or an
examiner statistic? If it is unclear, treat it as truth and escalate.

## Prior evidence
Entries in `docs/REJECTED.md` that touch this idea, and what is new this time.

## The change
The one factor that changes. The champion run everything else is held at: `run_id`.

## Decision rule
Written before the first run; not edited after it.

- Adopt if:
- Reject if:
- Otherwise: park, and state what would decide it.

## Budget
At most five iterations, or a date.

---

## Result (filled in at close)

- Run ids:
- Validator scores: link
- Decision: adopt / reject / park
- Pull request or `docs/REJECTED.md` entry:
- Reply to the source, if external: date sent
