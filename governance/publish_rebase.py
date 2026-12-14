"""An agent job's commits onto the base as it is now, before `claude_publish.yml` checks and pushes them (issue #749; RUNBOOK.md, "Agent jobs").

    python3 -I -S -c "import sys; sys.path.insert(0, 'governance'); import publish_rebase as r; sys.exit(r.main())" \
        --base origin/main --head SHA

Main moves while a model works: a run of half an hour often finds it some commits ahead. The commits, already fetched from the job's bundle
as `--head`, are left as they are when they start from `--base`; otherwise they are rebased onto it, in a worktree of their own under the
temporary folder (the checkout that holds this file is never touched), as the agents App's bot identity and with no hook
(`core.hooksPath=/dev/null`). A rebase that stops on a conflict is aborted, and the commits stay as the model made them.

Prints one JSON object: `state` (`current`, `rebased` or `conflict`), `head` (the commit to check and push), `base` (the commit the checks
compare it with: the base itself, or for a conflict the commit where the model's work leaves it) and `onto` (the base's commit). Exits 1
when the commits share no history with the base. It reads no network and uses the standard library alone, because the runner image's
`python3 -I -S` runs it. No `if __name__ == "__main__":` guard, on purpose: the entry-point hook (.pre-commit-config.yaml) takes no new
runnable script, so the workflow imports the module and calls `main`.
"""
import argparse
import json
import shutil
import subprocess
import sys
import tempfile

BOT_NAME = "pgdt-agents[bot]"
BOT_EMAIL = "328700928+pgdt-agents[bot]@users.noreply.github.com"   # claude_publish.yml's `bot`; the agent jobs commit as it
# Every git command here: no hook, the bot as committer, and none of the user's rebase settings that would change what is replayed.
QUIET = ("-c", "core.hooksPath=/dev/null", "-c", f"user.name={BOT_NAME}", "-c", f"user.email={BOT_EMAIL}", "-c", "commit.gpgSign=false",
         "-c", "rebase.autoSquash=false", "-c", "rebase.autoStash=false", "-c", "rebase.updateRefs=false", "-c", "rerere.enabled=false")


class NoCommonHistory(Exception):
    """The commits and the base share no commit."""


def _git(repo, *args, check=True):
    r = subprocess.run(["git", "-C", str(repo), *QUIET, *args], capture_output=True, text=True)
    if check and r.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed ({r.returncode}): {r.stderr.strip()}")
    return r


def _rev(repo, ref):
    if not ref or ref.startswith("-"):
        raise ValueError(f"'{ref}' is not a commit")
    return _git(repo, "rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}").stdout.strip()


def rebase(base, head, repo="."):
    """{state, head, base, onto}: the commits ending at `head` on `base` as it is now (see the module's text)."""
    onto, head = _rev(repo, base), _rev(repo, head)
    r = _git(repo, "merge-base", onto, head, check=False)
    if r.returncode != 0:
        raise NoCommonHistory(f"{head} shares no history with {base}")
    fork = r.stdout.strip()
    if fork == onto:
        return {"state": "current", "head": head, "base": onto, "onto": onto}
    tmp = tempfile.mkdtemp(prefix="publish-rebase-")
    wt = f"{tmp}/work"
    try:
        _git(repo, "worktree", "add", "--quiet", "--detach", wt, head)
        if _git(wt, "rebase", "--quiet", onto, check=False).returncode == 0:
            return {"state": "rebased", "head": _rev(wt, "HEAD"), "base": onto, "onto": onto}
        _git(wt, "rebase", "--abort", check=False)
        return {"state": "conflict", "head": head, "base": fork, "onto": onto}
    finally:
        _git(repo, "worktree", "remove", "--force", wt, check=False)
        _git(repo, "worktree", "prune", check=False)
        shutil.rmtree(tmp, ignore_errors=True)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--base", required=True, help="the ref the commits go onto: origin/main, or a revision's origin/<branch>")
    ap.add_argument("--head", required=True, help="the last commit of the bundle")
    ap.add_argument("--repo", default=".")
    a = ap.parse_args(argv)
    try:
        out = rebase(a.base, a.head, a.repo)
    except NoCommonHistory as e:
        print(e, file=sys.stderr)
        return 1
    print(json.dumps(out))
    return 0
