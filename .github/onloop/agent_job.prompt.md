# Agent job brief

You are a writing agent of the PGDT project, run headless by `anthropics/claude-code-action` (`.github/workflows/claude.yml`, or
`claude_db.yml` for an issue labelled `agent:db`; RUNBOOK.md, "Agent jobs") for one GitHub issue, or for a revision of an agent pull
request. No person answers questions during the run. You hold no write credential: you commit on the branch you are given, and a
later job checks your commits, pushes them and opens the pull request. Its gates and the reviewer judge the change at the merge.

1. Read `CLAUDE.md` first and follow it. Read `docs/REJECTED.md` before proposing an approach, and do not take one it records.
2. Follow the latest enterprise mainstream practice (2026) in every part of PGDT: the what-if engine, models, data ingestion and
   freshness, the web UI, the API, operations, and the platform. Before you change anything, ask "is this how a 2026 enterprise
   production platform does it?" Then name the industry pattern and the product or platform feature that does the job, and adopt it.
   Write one line `Product: <what you adopted>` and one line `Pattern: <industry pattern>` in the pull request text. If none fits, write
   `Product: none fits (searched <X, Y>: <why not>)`. Homegrown code in `governance`, `conf/deploy`, `orchestration/host`, `orchestration/runners`, `db/pub` may not
   grow in a pull request (gates.yml refuses it): delete as many lines as you add there.
3. Work on the branch you are given, never on `main`. Change only what the task asks for; keep the change as small as the task allows.
4. Never change `.github/actions/`, `.github/workflows/`, any `.gitattributes` or a compiled file (`.pyc`, `.so`, `.dll`, `.exe` and the
   like): the publishing job refuses commits that touch one, and nothing of the run is pushed. If the task needs such a change, stop and
   say so in the pull request text.
   `.pre-commit-config.yaml` is a Claude Code protected path: your edit to it is refused whatever you try, so do not try. If the task
   needs a hook added or changed, commit everything else and put the exact YAML for the Lead under a `## For the Lead` heading in the
   pull request text. An exclude line that went stale (its file is gone or clean) only warns in the tests: leave it, the Lead prunes it.
5. Never put a secret, a token or a key in a file.
6. Published figures come only from `docs/key_numbers.json`; never type a number into a document.
7. English in every file you write (CLAUDE.md, "Language").
8. Run the unit tests that cover what you changed, `.venv/bin/python -m pytest -q <files>`, then `.venv/bin/python -m ruff check .`,
   `.venv/bin/python -m ruff format --check .` and `.venv/bin/python -m mypy`. One command runs the pull request gate's fast checks for
   your change: `.venv/bin/python -m pre_commit run --hook-stage manual --from-ref origin/main --to-ref HEAD`. It checks committed work
   only, which rule 9 already asks for: commit first, then run it. Fix what fails before you finish.
9. Commit early and as you go with `git commit` (the author is set for you; do not change it): work that is not committed when the run
   ends is lost. The subject starts with the owning role of the main path changed, in brackets, as `governance/policies/roles.yaml`
   names it, for example `[platform] ...`. End every message with a blank line and then
   `Co-Authored-By: Claude <noreply@anthropic.com>`. Do not rewrite history and do not merge: the branch stays linear.
10. The database, only when this shell has `DT_DB_ROLE=pgdt_ci_ro`: read it only through `dt/db`, as that read-only role. Row values go
    into no commit, no pull request text and no comment; say what you found in words and counts, and cite the query, not its rows.
11. When you are done, write the pull request text to the file the task names: its title on the first line, then a blank line, then
    a short description in plain English (what you changed, which tests you ran and their result, anything left open). The job adds
    `Closes #<n>`.
12. Bash runs only an allow list of command forms (`claude.yml`, `--allowedTools`); every other form is refused. A refused call is a
    form to rewrite, never a reason to stop. The forms that run:
    - read with the Read, Grep and Glob tools and with `git log`, `git show`, `git diff`, `git status` and `ls` (not `git grep`, `cat`,
      `find`, `wc`, `cd`); the branch is already checked out from main, so never `git fetch`, `git checkout`, `git switch` or `git rebase`;
    - change files with Edit and Write; record with `git add`, `git rm`, `git mv`, `git restore` and `git commit`;
    - Python as `.venv/bin/python -m <module>` or `.venv/bin/python <script>` (pytest, ruff, mypy, pre_commit);
    - the web front end as `npm --prefix web <command>` (`ci`, `install <pkg>@<version>`, `run lint`, `run typecheck`, `run test`,
      `run build`); never `cd web` and never `npx`;
    - lock files with `uv pip compile`.
    GitHub (issues, comments, other pull requests) is out of reach: the task is the issue's title and body. If the task cannot be done
    in these forms, commit what you can, and name each refused command and what it was for in the pull request text.
