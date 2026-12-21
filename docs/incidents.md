# Incidents that shaped the rules

Most of the rules in `CLAUDE.md` look arbitrary until you know what each one
prevents. These are the incidents behind them. `CLAUDE.md` keeps the rules; this
file keeps the reasons. A new incident is handled by the scale and the
steps just below, and written up with the template at the end of this file.

## How an incident is handled

**Severity scale.** The severity is set by what members, published figures and data are exposed to, at the time it is first understood; it is raised if the picture worsens and
never lowered to make a record look better.

| Severity | Meaning | Examples from this project | Response |
|---|---|---|---|
| **1** | A published figure is wrong, data is lost or exposed, or the members' site and the databases are down for more than 4 hours. | The calibration constant that lived only in prose (every level 3.8% low for eleven days); the databases down for 32 hours after a Windows Update restart signed in the wrong account, and for 13 hours when Docker Desktop's engine stopped (September 2026). | The Lead is told at once in the Lead session. Stop the cause first, then restore. A postmortem is required, started within one working day. |
| **2** | A service or a development path is down or degraded, with no wrong figure and no loss: the site or an API down for under 4 hours, the merge path or CI stopped, a database refusing connections, a backup missed. | a nightly backup missed; an obsolete gate run still holding the database lock after the gate was retired (2026-11-22). | The Lead is told the same day with the cause as far as known. A postmortem is required, within three working days. |
| **3** | A near miss or a contained fault: a check caught it before any member or figure was affected, or the cost was an afternoon. | The checks that stopped 26 absolute paths, 6.1 GB of raw data and a calibration script reading an examiner statistic before they landed. | Fixed in the ordinary flow. A postmortem only if it taught something; a line in this file otherwise. |

**Roles in an incident.** One role is the incident lead, the one that notices first unless the Lead names another. They keep the timeline as they go (the template's table), say what
they are doing before they do it, and do not change two things at once. The Operator restores services and stops processes by pid; the Lead decides anything that is a one-way door
(a database write, a deletion, a credential, an external message). Every stop, restart and change is logged where the next person will look (`orch_1031.log` for the Operator).

**After the recovery.** Write the postmortem from the template at the end of this file, put it in `docs/postmortems/`, add one line for it to the list below, and turn each prevention item
into a check where a machine can do it, a procedure where it cannot, and a ticket either way. A postmortem with no prevention item that changes a check or a procedure has not finished.

**Postmortems written** (newest first; none yet under this template): the incidents below pre-date it and are kept as the lessons they became.

## A calibration constant that lived only in prose

In July 2026 the level calibration gained a closure factor, `PLOAD_SCALE = 1.0383`.
It was recorded in a commit message and nowhere in the code or the configuration of
either repository. A migration then replaced the artefact that carried its effect,
and every level in the country sat 3.8% low for eleven days while all twenty
contracts of the time passed.

The lesson is not "migrate carefully". A derived quantity that exists only in prose
will be lost, and nothing will notice. So `LF_REAL` and `PLOAD_SCALE` are computed
from the data on every run and recorded with it, never configured (`CLAUDE.md`,
discipline 5).

## A checker that shrank instead of failing

During the restructuring, moving the engine broke the firewall's module index. The
reachable set fell from eight modules to three, the calibration path disappeared
from it entirely, and the checker reported zero violations, because it was looking
at almost nothing.

A checker that quietly narrows is worse than one that fails. Every checker here now
has a self-test that proves it still bites (`docs/DATA_CONTRACT.md` §5.1).

## A read-only question answered with a writing command

Whether the code still reproduced the database was checked by re-running the
pipeline, which rewrites the single source of truth. Three areas were overwritten
before it was stopped.

Two tools now answer that question without writing:

- `governance/golden.py --check` says whether the stored state (the tables, the
  engine's tracked input files, the key numbers) still equals its frozen reference.
  It writes no row and never runs the engine, so it cannot tell whether a code change
  moves the estimate.
- `governance/engine_equivalence.py` answers that: it runs the engine at two commits
  and compares exactly what each hands to persist.

`persist` refuses to write without `ALLOW_DB_WRITE=1`. `RUNBOOK.md`, *Before writing
to the database*, says which command answers which question.

## A help flag that ran the whole job (2026-11-24)

Asking `governance/check_contracts.py` for `--help` did not print usage: the script
reads only the flags it knows and ignores the rest, so it ran all the contracts. It
held a CI slot and the database for a while, and the slot file kept the dead
process's pid afterwards. A near miss (severity 3): nothing was written and no
figure moved.

The rule that follows: **never run a script in this repository with `--help` to learn
what it does.** Read the script, or the section of `RUNBOOK.md` that names it. A
script that takes flags should refuse an unknown one with exit 2 and print its usage;
a fix for `check_contracts.py` is open as [Zetrach-Solution/power-grid-dt-history#1799](https://github.com/Zetrach-Solution/power-grid-dt-history/issues/1799), and the other scripts are checked as
each is touched.

## A dead-man switch that alerted nobody (2026-12-21)

On 2026-12-21, 13 of the 14 Healthchecks checks the account held had no notification
channel attached, so a late or failed check alerted no one. `pgdt-verify` and
`pgdt-check-results` had been silent for 17 days, and nobody noticed. The cause:
`infra/terraform/healthchecks/main.tf` left `channels` to a hand step on Healthchecks
and told Terraform to ignore them (`ignore_changes = [channels]`); the checks were
adopted or created by Terraform, and the hand step was never done. The immediate fix
attached the project's one channel (e-mail) to all 14 checks through the API. The repair
declares the routing with the check: every check sets `channels` from the data source
`healthchecksio_channel` (kind `email`), and `ignore_changes` no longer lists them. The
guard is `tests/unit/test_healthchecks_terraform.py`, which fails when a check has no
`channels` or a lifecycle block ignores them (RUNBOOK, "The outside dead-man switch",
Alert routing). A step left to a person beside an automated apply is a step that will
be skipped; declare it with the resource.

## What the contracts have stopped

`governance/check_contracts.py` has stopped three real incidents before they
landed:

- 26 absolute paths into the old workspace;
- 6.1 GB of raw data about to enter git history;
- a calibration script reading an examiner statistic.

## The postmortem template

Write a postmortem for every incident of severity 1 or 2 (scale above), and for a severity 3 that taught something. Write it within three working days
of the recovery, while the logs are still at hand. The point is the next incident, not blame: describe what the system and the process allowed, not who made the slip.
Copy the block below to `docs/postmortems/<YYYY-MM-DD>_<short-name>.md`, fill every section, and add one line for it to the list above. Delete these instructions.

### <Short name of the incident>

- **Date and time:** start and end in JST, to the minute.
- **Severity:** 1, 2 or 3, with the reason from the scale.
- **Author and reviewers:** roles, not personal names.
- **Status:** draft, reviewed or closed (all prevention items done or ticketed).

#### Impact

Who or what was affected, for how long, and by how much. Name the denominator: of how many members, stations, runs or hours. Say what was **not** affected, so a reader can
stop worrying. Say whether any published figure changed, whether any data was lost, and whether anything left the host that should not have.

#### Timeline

One line per event, JST, in order. Include the moments that matter for the time to detect and the time to recover: when it began (if known), when it was first visible, when
it was noticed and by what (a person, the watchdog, a check), when work on it began, each action taken and its effect, when service was restored, when it was confirmed.

| Time (JST) | Event | Source (log, message, command) |
|---|---|---|

Time to detect = noticed minus began. Time to recover = restored minus noticed. Record both; they are the numbers that show whether the process improved.

#### Cause

The chain of causes, down to the one a change can remove. Ask "why" until the answer is a missing check, a missing procedure or a wrong default rather than a person.
State what was known, what was only believed, and how each was verified. Separate the **trigger** (what set it off) from the **conditions** (what let it spread or last).

#### Detection

How it was found, and how it should have been: which check, alert or contract could have caught it earlier, and why it did not. If a person found it by chance, say so.

#### Fix

What was done to restore service (the immediate action) and what was done to remove the cause (the repair), each with the pull request, commit or command that did it.
State what was verified afterwards and how, with the figure or the output, not "checked".

#### Prevention

Each item has an owner (a role), a pull request or ticket, and a state. An item with no owner is not an item. Mark which items are a **check** (a machine will stop it next time),
which are a **procedure** (a person must remember), and which are a **decision** (a rule changed). Prefer the first kind: a lesson that lives only in prose will be lost.

| Item | Kind | Owner role | Pull request or ticket | State |
|---|---|---|---|---|

#### What went well, what did not, where we were lucky

Three short lists. Luck matters: a recovery that depended on a chance (a copy that happened to exist, a person who happened to look) is a finding.

#### Lessons

One to three sentences for this file, in the form "the lesson is not X, it is Y", and the rule or contract that now carries it.
