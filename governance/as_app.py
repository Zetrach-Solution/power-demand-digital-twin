#!/usr/bin/env python3
"""Run one git or gh command as one of two GitHub Apps, so its commits, pushes, comments and
reviews are the App's, not the project lead's (decision 0015, decision 0019 §4, plan B).

    python governance/as_app.py --whoami
    python governance/as_app.py --check-form comment.md      # the form check a verdict comment gets at the post
    python governance/as_app.py -- git commit -m "…"
    python governance/as_app.py -- git push origin <branch>
    python governance/as_app.py -- gh pr create --title "…" --body-file body.md
    python governance/as_app.py --identity reviewer -- gh pr review 123 --comment --body-file review.md

Two identities, chosen with `--identity` (default `agents`):

  agents    every agent's ordinary identity: commits, pushes, opens pull requests, comments,
            merges its own pull requests (SO-11). Contents and pull requests read-write.
  reviewer  used only to post a review or a comment on a pull request, and to apply or remove
            the `reserved` label on one. It runs `gh` only — never `git` — and only
            `gh pr comment`, `gh pr review` (approve or comment, never request changes, 2026-12-21: the native
            review is the verdict, decision 0023 item 1) and `gh pr edit N --add-label reserved`
            / `--remove-label reserved` (nothing else about a pull request may be edited);
            every other command, `git` included, is refused before any token is minted. Contents read-only, pull
            requests read-write, no Workflows, no Administration. This is decision 0019's
            plan B: a review counts only from this identity or the project lead, so the
            agents' own reviews of their own work do not.

What it does, each time:
  1. signs a nine-minute JWT for the chosen identity's App (GitHub allows ten). The key
     stays where the project lead put it: this program is given its path (PGDT_APP_KEY for
     `agents`, PGDT_REVIEWER_KEY for `reviewer`) and hands the path to openssl, which signs.
     The key is never read into this program, printed or copied, and a key that sits inside
     a git work tree is refused, so it cannot be committed by accident;
  2. exchanges the JWT for an installation token scoped to the product repository (an hour's
     life), or to the repositories PGDT_APP_REPO names (below);
  3. runs the command with that token and the identity's git author/committer in its
     environment only:
       GH_TOKEN                        gh acts as the App;
       a git credential helper         for https://github.com only, given as GIT_CONFIG_* for
                                       this one process, after clearing every other helper,
                                       so git never falls back to the project lead's stored
                                       credential; it reads GH_TOKEN at run time, so the
                                       token is on no command line and in no config file;
       url.https://github.com/.insteadOf  SSH remotes are rewritten to HTTPS, so nothing pushes
                                       with the project lead's SSH key;
       GIT_AUTHOR_* / GIT_COMMITTER_*  <slug>[bot] and its noreply address (moot for
                                       `reviewer`, which never runs git).

For `agents`, only git and gh run, from absolute paths outside the working directory, and
the forms that would print the token are refused (gh auth token, gh auth status
--show-token, git credential). For `reviewer`, only `gh pr comment` and `gh pr review` run;
everything else — including every git command, `gh pr create`, `gh pr merge`, `gh api`, and
any command that would print the token — is refused the same way. Nothing persists: no git
or gh config is written, and the token dies with the process's environment. --whoami prints
the identity only.

The root guard (agents): the product repository starts from one root commit; the private
history before it lives in the archive. A `git push` to the product repository is checked
after a fresh fetch of its main, and refused when a commit it would send reaches any root
other than the root of that main (an empty product repository takes one lone root commit
only). Once the repository is public, history pushed to it cannot be taken back.

These guards are against accidents, not malice: a program given the token can use it.

Settings, from the environment (none is a secret):
  PGDT_APP_KEY            the path to the `agents` App's .pem (required for that identity)
  PGDT_APP_ID / PGDT_APP_INSTALLATION
                          default to the App the project lead created on 2026-09-13
  PGDT_REVIEWER_KEY       the path to the `reviewer` App's .pem (required for that identity)
  PGDT_REVIEWER_APP_ID / PGDT_REVIEWER_INSTALLATION
                          default to the App the project lead created on 2026-09-15
  PGDT_APP_REPO           the token's scope: unset, the product repository; for `agents` only,
                          pgdt-ops, power-grid-dt-history (the archive, by its id) or
                          power-grid-dt-history+power-demand-digital-twin (both, for the transfers)

**The residual (decision 0019 §4):** both private keys sit under the same operating-system
user. The separation between the two identities is by tooling and by the record, not by the
operating system — misusing the reviewer key would take a deliberate act, and it would be
visible in the record (GitHub's review record and the ruleset's Rule insights, which name the
actor of every review and every bypass).
"""
import base64
import http.client
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request

OWNER = "Zetrach-Solution"                    # the organization that owns the repositories
REPOSITORY = "power-demand-digital-twin"        # the product repository: the token is scoped to it only, by default
OPS_REPOSITORY = "pgdt-ops"                   # the agents' operating repository (2026-11-22); the agents identity only
# The private repository before the cut-over to the product repository's single root commit (the project lead's rulings of 2026-12-03): renamed
# power-grid-dt-history and archived. Its token is minted by id, so it reaches the repository under its old name and after the rename alike.
# Both archive scopes serve the cut-over (the issue transfers, the rename, the archive); the first pull request after the transfers deletes them.
ARCHIVE_REPOSITORY = "power-grid-dt-history"
ARCHIVE_REPOSITORY_ID = 1324706573
ARCHIVE_AND_PRODUCT = f"{ARCHIVE_REPOSITORY}+{REPOSITORY}"   # one token for both, for the issue transfers
API = "https://api.github.com"
ALLOWED = ("git", "gh")
DEFAULT_IDENTITY = "agents"
# Each identity's App id, installation id and the environment variable naming its key path.
# Not secrets: ids are public once the App exists; the key path names a file, never its bytes.
IDENTITIES = {
    "agents": {
        "app_id": os.environ.get("PGDT_APP_ID", "4929812"),
        "installation": os.environ.get("PGDT_APP_INSTALLATION", "187762128"),
        "key_env": "PGDT_APP_KEY",
        "slug": "pgdt-agents",
    },
    "reviewer": {
        "app_id": os.environ.get("PGDT_REVIEWER_APP_ID", "4954199"),
        "installation": os.environ.get("PGDT_REVIEWER_INSTALLATION", "187762197"),
        "key_env": "PGDT_REVIEWER_KEY",
        "slug": "pgdt-reviewer",
    },
}
# The reviewer identity's entire vocabulary: comment on, review, or (un)label `reserved` on a pull request. Nothing
# else — not `gh pr create`, not `gh pr merge`, not `git` at all, since it never needs to.
REVIEWER_ALLOWED = (["pr", "comment"], ["pr", "review"], ["pr", "edit"])
RESERVED_LABEL = "reserved"
# Answers for github.com only, from GH_TOKEN at run time.
CREDENTIAL_HELPER = "!f() { echo username=x-access-token; echo \"password=$GH_TOKEN\"; }; f"


class AppError(SystemExit):
    """A refusal, with a message; never a traceback that might carry a token. `transient` is True when the same request may succeed
    later: the network failed or the answer was cut short, or GitHub answered a 5xx or 429 (_call). Any other refusal is False."""

    def __init__(self, message, transient=False):
        super().__init__(message)
        self.transient = transient


def b64url(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def jwt_signing_input(app_id, now):
    """The JWT's header.payload, before signing. iat is back-dated a minute for clock drift,
    and it expires nine minutes after `now`, under GitHub's ten-minute limit."""
    header = {"alg": "RS256", "typ": "JWT"}
    payload = {"iat": int(now) - 60, "exp": int(now) + 540, "iss": str(app_id)}
    return b64url(json.dumps(header, separators=(",", ":")).encode()) + "." + \
        b64url(json.dumps(payload, separators=(",", ":")).encode())


def _outside_cwd(path, what):
    """An absolute path that is not under the working directory, or a refusal: a program
    planted in the checkout must not be run with the App's token. Both the path as given
    and the path it resolves to are checked, so a symlink under the checkout is refused
    wherever it points."""
    resolved = pathlib.Path(path).resolve()
    for p, cwd in ((pathlib.Path(os.path.abspath(path)), pathlib.Path(os.path.abspath(os.getcwd()))),
                   (resolved, pathlib.Path.cwd().resolve())):
        if p == cwd or cwd in p.parents:
            raise AppError(f"[as_app] refusing {what} under the working directory: {p}")
    return str(resolved)


def executable(name):
    exe = shutil.which(name)
    if not exe:
        raise AppError(f"[as_app] {name} was not found")
    return _outside_cwd(exe, name)


def openssl():
    """openssl, by absolute path: on PATH, or the one that ships with Git for Windows."""
    exe = shutil.which("openssl")
    if exe:
        return _outside_cwd(exe, "openssl")
    p = subprocess.run([executable("git"), "--exec-path"], capture_output=True, text=True)
    if p.returncode == 0:
        # Git for Windows: <git>/mingw64/libexec/git-core; openssl is in <git>/mingw64/bin or
        # <git>/usr/bin. Walk up from git's own directory rather than count levels.
        for d in pathlib.Path(p.stdout.strip()).parents:
            for cand in (d / "bin" / "openssl.exe", d / "usr" / "bin" / "openssl.exe"):
                if cand.is_file():
                    return _outside_cwd(cand, "openssl")
    raise AppError("[as_app] openssl was not found; it is needed to sign the App's JWT")


def sign(signing_input, key_path, run=subprocess.run):
    """RS256 over the signing input, by openssl, which reads the key from its path."""
    p = run([openssl(), "dgst", "-sha256", "-sign", str(key_path)], input=signing_input.encode("ascii"),
            capture_output=True)
    if p.returncode or not p.stdout:
        raise AppError("[as_app] openssl could not sign with the App's key "
                       f"(exit {p.returncode}); check the key path")
    return signing_input + "." + b64url(p.stdout)


def key_path(ident=DEFAULT_IDENTITY, run=subprocess.run):
    env_var = IDENTITIES[ident]["key_env"]
    k = os.environ.get(env_var)
    if not k:
        raise AppError(f"[as_app] {env_var} is not set: give the path of the {ident!r} identity's "
                       "private key (the .pem in the project lead's Secrets folder). The key itself "
                       "is never read here.")
    p = pathlib.Path(k)
    if not p.is_file():
        raise AppError(f"[as_app] {env_var} names no file: {k}")
    inside = run([executable("git"), "-C", str(p.resolve().parent), "rev-parse", "--is-inside-work-tree"],
                 capture_output=True, text=True)
    if inside.returncode == 0 and inside.stdout.strip() == "true":
        raise AppError(f"[as_app] the {ident!r} identity's key is inside a git work tree, where it could "
                       "be committed; keep it outside every repository")
    return k


# Config keys a per-command -c or --config-env could use to swap the credential, the
# transport or the command itself: refused whatever their value (review of Zetrach-Solution/power-grid-dt-history#82).
DANGEROUS_KEYS = ("credential.", "url.", "protocol.", "core.sshcommand", "alias.")
# Arguments whose value is text, not configuration: a commit or PR message may say "credential".
TEXT_FLAGS = {"-m", "--message", "-f", "--file", "-t", "--title", "-b", "--body", "--body-file", "--subject"}


def _text_values(args):
    """Indexes of arguments that are the value of a text flag (-m "…", --title "…")."""
    skip = set()
    for i, a in enumerate(args[:-1]):
        if a.lower() in TEXT_FLAGS:
            skip.add(i + 1)
    return skip


# ── the form of a verdict comment, checked when it is posted ──────────────────────────────────────────────────────────────────
# The Operator's chain reads the Validator's latest comment with a regex and the Reviewer's with the pgdt-verdict block. A comment of the wrong
# form used to stall the chain silently (Zetrach-Solution/power-grid-dt-history#928 `READY (delta) at`, Zetrach-Solution/power-grid-dt-history#922 an 8-character sha). The writer learns at the post, with the expected form.
VALIDATOR_LINE = re.compile(r"^(?:Validator: |\[validator\] )(?P<verdict>NOT READY|READY)(?P<variant> re-confirmed)? at (?:head )?(?P<sha>\S+)")
FULL_SHA = re.compile(r"^[0-9a-f]{40}$")
VERDICT_BLOCK = re.compile(r"<!--\s*pgdt-verdict\s*(\{.*?\})\s*-->", re.S)
VERDICT_KEYS = ("pr", "reviewed_head", "tier", "verdict", "must_fix", "reserved", "reserved_class")
VERDICT_VALUES = ("merge", "merge_after_notes", "do_not_merge")
REVIEWER_HEADLINE = re.compile(r"^#*\s*\**Reviewer verdict:\s*(?P<verdict>[A-Za-z_ ]+?)\s+at\s+(?P<sha>[0-9A-Za-z]+)", re.M)
VALIDATOR_FORMS = ("`Validator: READY at <40-character head sha>`, `Validator: NOT READY at <sha>`, `Validator: READY re-confirmed at <sha>`; "
                   "any other comment that starts `Validator: ` is refused, a delta line included (put a delta in the body, below the plain line)")


def verdict_form_problems(body):
    """[str]: what is wrong with the FORM of a Validator or Reviewer comment, each naming the expected form. Empty when the comment is not a
    verdict comment or is well formed. Pure; never judges the content of a verdict, only that the chain can read it."""
    out = []
    first = next((l for l in (body or "").splitlines() if l.strip()), "")
    plain = first.replace("*", "").replace("`", "").strip()
    if re.match(r"(?i)^(validator:|\[validator\])", plain):   # the prefix the chain reads; prose such as "Validator, a correction" is not one
        m = VALIDATOR_LINE.match(plain)
        if not m:
            out.append(f"a Validator comment's first line must be {VALIDATOR_FORMS}; this one starts {first.strip()[:80]!r}")
        elif not FULL_SHA.match(m.group("sha").rstrip(".,;:)")):
            out.append(f"a Validator comment must name the FULL 40-character head sha (the chain compares whole shas); this one names "
                       f"{m.group('sha')!r}")
    for raw in VERDICT_BLOCK.findall(body or ""):
        try:
            v = json.loads(raw)
        except ValueError:
            out.append("the pgdt-verdict block is not valid JSON")
            continue
        missing = [k for k in VERDICT_KEYS if k not in v]
        if missing:
            out.append(f"the pgdt-verdict block lacks {', '.join(missing)} (it needs {', '.join(VERDICT_KEYS)})")
        if not FULL_SHA.match(str(v.get("reviewed_head", ""))):
            out.append(f"the pgdt-verdict block's reviewed_head must be the full 40-character head sha, not {str(v.get('reviewed_head'))[:12]!r}")
        if v.get("verdict") not in VERDICT_VALUES:
            out.append(f"the pgdt-verdict block's verdict must be one of {' | '.join(VERDICT_VALUES)}, not {v.get('verdict')!r}")
        if v.get("must_fix") and v.get("verdict") != "do_not_merge":
            out.append("a verdict with a non-empty must_fix is do_not_merge")
    h = REVIEWER_HEADLINE.search(body or "")
    if h and not FULL_SHA.match(h.group("sha")):
        out.append(f"the Reviewer verdict headline must name the full 40-character head sha, not {h.group('sha')!r}")
    return out


def _comment_body(args):
    """The text of a `gh pr comment` / `gh pr review` / `gh issue comment` body from --body/-b or --body-file/-F, or None when it is not
    given there (stdin, an editor, a web form) and so cannot be read here."""
    i = 0
    while i < len(args):
        a = args[i]
        name, eq, val = a.partition("=")
        if name in ("--body", "-b", "--body-file", "-F"):
            if not eq:
                val = args[i + 1] if i + 1 < len(args) else ""
            if name in ("--body", "-b"):
                return val
            if val and val != "-":
                try:
                    return pathlib.Path(val).read_text(encoding="utf-8", errors="replace")
                except OSError:
                    return None
            return None
        i += 1
    return None


def check_comment_form(prog, rest, args):
    if prog == "gh" and rest[:2] in (["pr", "comment"], ["pr", "review"], ["issue", "comment"]):
        body = _comment_body(args[2:])
        if body:
            problems = verdict_form_problems(body)
            if problems:
                raise AppError("[as_app] refusing a verdict comment the chain could not read:\n  - " + "\n  - ".join(problems)
                               + "\n  Nothing was posted; fix the form and post again.")


def _check_reviewer_edit(args, text_offset):
    """The reviewer may do exactly one kind of edit: apply or remove the `reserved` label. `args` is what follows
    `gh pr edit`. One positional (the pull request), and any number of `--add-label reserved` /
    `--remove-label reserved` (or the `=` form); a title, a body, a base, a reviewer, another label, a repository
    override or a comma list is refused. Mainstream equivalent: a GitHub label, which the timeline records with its actor."""
    positionals, labels, i = 0, 0, 0
    while i < len(args):
        a = args[i]
        flag, eq, val = a.partition("=")
        if flag in ("--add-label", "--remove-label"):
            if not eq:
                i += 1
                val = args[i] if i < len(args) else ""
            if val != RESERVED_LABEL:
                raise AppError(f"[as_app] the reviewer identity may only apply or remove the `{RESERVED_LABEL}` "
                               f"label, not {val!r}")
            labels += 1
        elif flag in ("-R", "--repo"):
            if not eq and flag == "-R" and len(a) > 2:                       # -Rowner/name
                val = a[2:]
            elif not eq:
                i += 1
                val = args[i] if i < len(args) else ""
            if val.lower() != full_name().lower():
                raise AppError(f"[as_app] the reviewer identity may only name this repository with -R, not {val!r}")
        elif a.startswith("-R") and len(a) > 2:                                # -Rowner/name, one token
            if a[2:].lower() != full_name().lower():
                raise AppError(f"[as_app] the reviewer identity may only name this repository with -R, not {a[2:]!r}")
        elif a.startswith("-"):
            raise AppError("[as_app] the reviewer identity may only run `gh pr edit N --add-label/--remove-label "
                           f"{RESERVED_LABEL}`; {flag!r} is not allowed")
        else:
            positionals += 1
        i += 1
    if positionals != 1:
        raise AppError("[as_app] give `gh pr edit` exactly one pull request number")
    if labels != 1:
        raise AppError(f"[as_app] the reviewer identity's `gh pr edit` must carry exactly one --add-label "
                       f"{RESERVED_LABEL} or --remove-label {RESERVED_LABEL}; a bare edit, or several, is refused")


def check_command(argv, ident=DEFAULT_IDENTITY):
    """Refuse anything the identity may not do. For `reviewer`: only `gh pr comment` or
    `gh pr review`, never `git` at all. For `agents`: git or gh, but not the forms of either
    that would print the token, and not git options that would swap the credential or the
    transport."""
    if not argv:
        raise AppError("[as_app] give a git or gh command after --")
    prog = pathlib.Path(argv[0]).name.lower()
    prog = prog[:-4] if prog.endswith(".exe") else prog
    args = list(argv[1:])
    rest = [a.lower() for a in args]
    text = _text_values(args)
    check_comment_form(prog, rest, args)

    if ident == "reviewer":
        if prog != "gh":
            raise AppError(f"[as_app] the reviewer identity runs gh only, to comment on or review a pull "
                           f"request, never {argv[0]!r}")
        if rest[:2] not in REVIEWER_ALLOWED:
            raise AppError("[as_app] the reviewer identity may only run `gh pr comment`, `gh pr review` or "
                           f"`gh pr edit N --add-label/--remove-label {RESERVED_LABEL}`, "
                           f"never `gh {' '.join(rest[:2])}`" if rest[:2] else
                           "[as_app] the reviewer identity may only run `gh pr comment`, `gh pr review` or "
                           f"`gh pr edit N --add-label/--remove-label {RESERVED_LABEL}`")
        if rest[:2] == ["pr", "edit"]:
            _check_reviewer_edit(args[2:], text_offset=2)
        if rest[:2] == ["pr", "comment"]:
            # Should-fix, delta review of Zetrach-Solution/power-grid-dt-history#108: each hides an earlier verdict the same way an
            # edit or deletion of the comment itself would (must-fix 1) — a new comment is the
            # only way to change a verdict.
            # Match on the flag name alone (delta review of Zetrach-Solution/power-grid-dt-history#108, second round): `gh` accepts
            # a boolean flag as `--edit-last=true` too, and a bare `in` check against the two
            # exact strings above let that form through.
            if any(a.split("=", 1)[0] in ("--edit-last", "--delete-last")
                   for i, a in enumerate(rest) if i not in text):
                raise AppError("[as_app] the reviewer identity may not edit or delete a comment; "
                               "post a new one")
        if any(a.startswith("--show-token") for i, a in enumerate(rest) if i not in text):
            raise AppError("[as_app] refusing --show-token: it prints the token")
        return [executable(prog), *args]

    if prog not in ALLOWED:
        raise AppError(f"[as_app] only {' and '.join(ALLOWED)} run as the App, not {argv[0]!r}")
    if prog == "gh":
        if rest[:2] in (["auth", "token"], ["auth", "git-credential"]):
            raise AppError(f"[as_app] refusing `gh {' '.join(rest[:2])}`: it hands out the token")
        if any(a == "-t" or a.startswith("--show-token") for i, a in enumerate(rest)
               if i not in text and rest[:2] == ["auth", "status"]) or \
                any(a.startswith("--show-token") for i, a in enumerate(rest) if i not in text):
            raise AppError("[as_app] refusing --show-token: it prints the token")
    if prog == "git":
        for i, a in enumerate(rest):
            if i in text:
                continue
            if "credential" in a:
                raise AppError(f"[as_app] refusing an argument that names a credential: {args[i]!r}")
            key = None
            if a in ("-c", "--config-env") and i + 1 < len(rest):
                key = rest[i + 1].split("=", 1)[0]
            elif a.startswith("-c") and len(a) > 2:
                key = a[2:].split("=", 1)[0]
            elif a.startswith("--config-env="):
                key = a[len("--config-env="):].split("=", 1)[0]
            if key and key.startswith(DANGEROUS_KEYS):
                raise AppError(f"[as_app] refusing a per-command setting of {key!r}: it could swap "
                               f"the credential or the transport")
    return [executable(prog), *args]


RETRIES = 3          # attempts at one request; GitHub answers a transient 500 to the token request now and then (three in a day, 2026-11-02)
RETRY_PAUSE_S = 2


def _call(method, url, auth, body=None, sleep=time.sleep):
    """One request, tried up to RETRIES times when GitHub answers a 5xx or the network fails (an answer cut short, as http.client's
    IncompleteRead or RemoteDisconnected, counts as the network); a 4xx is the answer and is not retried. The AppError of a 5xx, a 429
    or the network is transient, for a caller that polls to try again later. A 204 (No Content, as a DELETE gives) is None; any other
    answer must be JSON."""
    for attempt in range(1, RETRIES + 1):
        req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": auth, "Accept": "application/vnd.github+json",
                                              "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "pgdt-as-app"})
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                if getattr(r, "status", 200) == 204:
                    return None
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            if e.code >= 500 and attempt < RETRIES:
                sleep(RETRY_PAUSE_S * attempt)
                continue
            raise AppError(f"[as_app] {method} {url.replace(API, '')}: HTTP {e.code} {e.reason}",
                           transient=e.code >= 500 or e.code == 429) from None
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
            if attempt < RETRIES:
                sleep(RETRY_PAUSE_S * attempt)
                continue
            raise AppError(f"[as_app] {method} {url.replace(API, '')}: the network failed ({type(e).__name__})", transient=True) from None
        except json.JSONDecodeError:
            raise AppError(f"[as_app] {method} {url.replace(API, '')}: the answer was not JSON") from None


def git_identity(slug, user_id):
    """The App's git identity, as GitHub shows it for a commit's author/committer. Moot for
    the `reviewer` identity, which never runs git."""
    name = f"{slug}[bot]"
    return name, f"{user_id}+{name}@users.noreply.github.com"


def full_name(repo=REPOSITORY):
    """`owner/name` of one of the two repositories, as the API and `gh -R` spell it. The one place the owner is joined to a name."""
    return f"{OWNER}/{repo}"


def token_scope(ident=DEFAULT_IDENTITY):
    """(name, body): the repositories the installation token is scoped to, as PGDT_APP_REPO names them, and the body of the token request.
    The product repository by default; for the agents identity only, PGDT_APP_REPO may name the operating repository, the archive (minted by
    its id) or the archive and the product together. Every other identity, and every other name, fails closed."""
    repo = os.environ.get("PGDT_APP_REPO", REPOSITORY)
    agents = {OPS_REPOSITORY: {"repositories": [OPS_REPOSITORY]},
              ARCHIVE_REPOSITORY: {"repository_ids": [ARCHIVE_REPOSITORY_ID]},
              ARCHIVE_AND_PRODUCT: {"repositories": [REPOSITORY], "repository_ids": [ARCHIVE_REPOSITORY_ID]}}
    if repo == REPOSITORY:
        return repo, {"repositories": [REPOSITORY]}
    if ident == "agents" and repo in agents:
        return repo, agents[repo]
    raise AppError(f"[as_app] PGDT_APP_REPO={repo!r} is not allowed for the {ident!r} identity; only {REPOSITORY!r}, "
                   f"or for agents {', '.join(repr(r) for r in agents)}")


def mint(ident=DEFAULT_IDENTITY):
    """(token, expires_at, name, email). The token is for the caller's process only."""
    cfg = IDENTITIES[ident]
    scope = token_scope(ident)[1]                 # a name this identity may not use is refused before any request
    jwt = sign(jwt_signing_input(cfg["app_id"], time.time()), key_path(ident))
    app = _call("GET", f"{API}/app", f"Bearer {jwt}")
    # Should-fix, review of Zetrach-Solution/power-grid-dt-history#108: with the default ids this already fails closed, since
    # GitHub's own 401 on a mismatched (app_id, key) pair stops it before this line. What it
    # does not catch is PGDT_APP_ID/PGDT_APP_KEY quietly pointed at the reviewer App: that
    # JWT verifies fine, and without this check the `agents` identity's full command set
    # would run under the reviewer's name.
    if app["slug"] != cfg["slug"]:
        raise AppError(f"[as_app] the {ident!r} identity's key signed a JWT for App "
                       f"{app['slug']!r}, not {cfg['slug']!r}; PGDT_APP_ID/PGDT_APP_KEY "
                       "(or the reviewer equivalents) point at the wrong pair")
    tok = _call("POST", f"{API}/app/installations/{cfg['installation']}/access_tokens", f"Bearer {jwt}", scope)
    bot = _call("GET", f"{API}/users/{app['slug']}%5Bbot%5D", f"Bearer {tok['token']}")
    name, email = git_identity(app["slug"], bot["id"])
    return tok["token"], tok.get("expires_at"), name, email


def command_env(token, name, email, base=None):
    """The environment for one command acting as an App. The token appears only as GH_TOKEN."""
    env = dict(os.environ if base is None else base)
    # Nothing that injects config behind these entries, and nothing that would print what
    # passes over the wire (GIT_TRACE_REDACT stays on below).
    for k in list(env):
        if k in ("GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GIT_CONFIG_PARAMETERS", "GH_DEBUG",
                 "GIT_CURL_VERBOSE", "GIT_SSH", "GIT_ASKPASS", "SSH_ASKPASS") or k.startswith("GIT_TRACE"):
            env.pop(k)
    n = int(env.get("GIT_CONFIG_COUNT", "0") or 0)
    extra = [
        ("credential.helper", ""),                                     # clear every other helper
        ("credential.https://github.com.helper", ""),
        ("credential.https://github.com.helper", CREDENTIAL_HELPER),   # github.com only
        ("url.https://github.com/.insteadOf", "git@github.com:"),       # never the lead's SSH key
        ("url.https://github.com/.insteadOf", "ssh://git@github.com/"),
        ("protocol.ssh.allow", "never"),                               # and no SSH at all
    ]
    for i, (k, v) in enumerate(extra):
        env[f"GIT_CONFIG_KEY_{n + i}"], env[f"GIT_CONFIG_VALUE_{n + i}"] = k, v
    env.update({
        "GIT_CONFIG_COUNT": str(n + len(extra)),
        "GH_TOKEN": token,
        "GIT_AUTHOR_NAME": name, "GIT_AUTHOR_EMAIL": email,
        "GIT_COMMITTER_NAME": name, "GIT_COMMITTER_EMAIL": email,
        "GIT_TERMINAL_PROMPT": "0", "GCM_INTERACTIVE": "never",
        "GIT_SSH_COMMAND": "false",                                   # an SSH transport fails outright
        "GIT_TRACE_REDACT": "1",
    })
    return env


# ── the root guard: no history but the product's own reaches the product repository ───────────────────────────────────────────────────
# The product repository starts from one root commit whose tree is the private main's at the cut-over; the history before it stays in the
# archive. Any push to the product repository of a branch based on that history uploads it, and a pull request ref keeps it reachable after
# the branch is deleted; once the repository is public it cannot be taken back. The pre-push hook `cutover.sh repoint` writes guards the
# main checkout; this guard covers every clone the agents push from. It reads the push the way git will, fetches the product's main afresh,
# and refuses unless every commit the push would send reaches the root of that main and no other root. Fail closed: a push it cannot read,
# or a product repository it cannot read, is refused.
GIT_GLOBAL_WITH_VALUE = {"-c", "-C", "--git-dir", "--work-tree", "--namespace", "--config-env", "--attr-source", "--super-prefix"}
PUSH_WITH_VALUE = {"--repo", "-o", "--push-option", "--receive-pack", "--exec"}
PUSH_EVERY_BRANCH, PUSH_EVERY_REF, PUSH_EVERY_TAG = {"--all", "--branches"}, {"--mirror"}, {"--tags"}
PUSH_DELETE = {"-d", "--delete"}


def is_product_url(url):
    """True when a push URL names the product repository on github.com (https, ssh or scp form, with or without .git)."""
    return bool(re.fullmatch(r"(?:https?://(?:[^@/]+@)?(?:www\.)?github\.com/|ssh://git@github\.com/|git@github\.com:)"
                             + re.escape(OWNER) + "/" + re.escape(REPOSITORY) + r"(?:\.git)?/?", (url or "").strip(), re.I))


def _git_out(git, args, what):
    """stdout of one git call, or a refusal naming what could not be read. Never the call's output, which could carry a URL with a token."""
    p = git(args)
    if p.returncode:
        raise AppError(f"[as_app] root guard: could not {what} (git exit {p.returncode}); nothing was pushed")
    return p.stdout


def split_git(args):
    """(global options, subcommand, its arguments) of a git command line, or None with no subcommand. `args` follows the program's name."""
    i = 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] in GIT_GLOBAL_WITH_VALUE else 1
    return (args[:i], args[i], args[i + 1:]) if i < len(args) else None


def read_push(push_args):
    """(repository or None, [refspecs], flags): the push's target and what it sends, from its arguments."""
    repo, specs, flags, i, options = None, [], set(), 0, True
    while i < len(push_args):
        a = push_args[i]
        name, eq, val = a.partition("=")
        if options and a == "--":
            options = False
        elif not options or not a.startswith("-") or a == "-":
            if repo is None and not specs:
                repo = a
            else:
                specs.append(a)
        elif name in PUSH_WITH_VALUE:
            if not eq:
                i += 1
                val = push_args[i] if i < len(push_args) else ""
            if name == "--repo":
                repo = val
        elif a.startswith("--"):
            flags.add(name)
        else:
            for k, ch in enumerate(a[1:], 1):                                  # a cluster of short flags; -o takes the rest or the next
                if ch == "o":
                    if k == len(a) - 1:
                        i += 1
                    break
                flags.add("-" + ch)
        i += 1
    return repo, specs, flags


def _push_sources(git, remote, specs, flags):
    """The local objects the push would send, each named as git resolves it: (label, object name). Deletions send nothing."""
    out = []
    if flags & PUSH_DELETE:
        return out
    refs = None

    def every(prefixes):
        nonlocal refs
        if refs is None:
            refs = _git_out(git, ["for-each-ref", "--format=%(refname)"], "list the local refs").split()
        return [(r, r) for r in refs if r.startswith(prefixes)]

    if flags & PUSH_EVERY_REF:
        out += every(("refs/",))
    if flags & PUSH_EVERY_BRANCH:
        out += every(("refs/heads/",))
    if flags & PUSH_EVERY_TAG:
        out += every(("refs/tags/",))
    if not specs and not flags & (PUSH_EVERY_REF | PUSH_EVERY_BRANCH):
        configured = git(["config", "--get-all", f"remote.{remote}.push"]).stdout.split() if remote else []
        mode = git(["config", "--get", "push.default"]).stdout.strip()
        if configured:
            specs = configured
        elif mode == "matching":
            out += every(("refs/heads/",))                                     # conservative: every branch, matched or not
        else:
            out.append(("HEAD", "HEAD"))
    i = 0
    while i < len(specs):
        s = specs[i]
        if s == "tag" and i + 1 < len(specs):
            out.append((f"tag {specs[i + 1]}", f"refs/tags/{specs[i + 1]}"))
            i += 2
            continue
        src = s[1:] if s.startswith("+") else s
        src = src.split(":", 1)[0] if ":" in src else src
        if src == "":
            pass                                                               # `:dst` deletes; nothing is sent
        elif "*" in src:
            pattern = re.compile(re.escape(src).replace(r"\*", ".*"))
            out += [(r, n) for r, n in every(("refs/",)) if pattern.fullmatch(r)
                    or pattern.fullmatch(r.split("/", 2)[-1])]
        else:
            out.append((s, src))
        i += 1
    return out


def product_root(git, url):
    """The root of the product repository's main after a fresh fetch, or None when the repository holds no ref at all (before its first push).
    Refuses when main is missing from a repository that has refs, or when main reaches more than one root."""
    heads = _git_out(git, ["ls-remote", url], "read the product repository's refs")
    main = [ln.split("\t")[0] for ln in heads.splitlines() if ln.endswith("\trefs/heads/main")]
    if not heads.strip():
        return None
    if not main:
        raise AppError("[as_app] root guard: the product repository has refs but no main; nothing was pushed")
    _git_out(git, ["fetch", "--quiet", "--no-tags", "--no-write-fetch-head", url, "refs/heads/main"], "fetch the product repository's main")
    roots = _git_out(git, ["rev-list", "--max-parents=0", main[0]], "list the roots of the product repository's main").split()
    if len(roots) != 1:
        raise AppError(f"[as_app] root guard: the product repository's main reaches {len(roots)} roots, not one; nothing was pushed")
    return roots[0]


def check_push(cmd, env, run=subprocess.run):
    """Refuse a `git push` to the product repository that would send a commit reaching any root other than the root of the product's main.
    `cmd` is check_command's result (the program's absolute path, then its arguments); any other command passes untouched."""
    if pathlib.Path(cmd[0]).name.lower() not in ("git", "git.exe"):
        return
    split = split_git(list(cmd[1:]))
    if split is None:
        return
    pre, sub, push_args = split

    def git(args):
        return run([cmd[0], *pre, *args], env=env, capture_output=True, text=True)

    if sub != "push":                                                          # an alias that expands to a push is read as the push
        alias = git(["config", "--get", f"alias.{sub}"]).stdout.strip()
        if alias.startswith("!") and "push" in alias:
            raise AppError(f"[as_app] root guard: the alias {sub!r} runs a shell that pushes; run `git push` itself")
        if alias.split()[:1] != ["push"]:
            return
        push_args = alias.split()[1:] + push_args
    repo, specs, flags = read_push(push_args)
    remote = repo
    if repo is None:
        branch = git(["symbolic-ref", "--quiet", "--short", "HEAD"]).stdout.strip()
        for key in ([f"branch.{branch}.pushRemote"] if branch else []) + ["remote.pushDefault"] + \
                   ([f"branch.{branch}.remote"] if branch else []):
            remote = git(["config", "--get", key]).stdout.strip()
            if remote:
                break
        remote = remote or "origin"
    named = git(["remote", "get-url", "--push", remote])
    url = named.stdout.strip() if named.returncode == 0 else remote          # not a remote's name: a URL or a path
    if not is_product_url(url):
        return
    sources = _push_sources(git, remote if named.returncode == 0 else None, specs, flags)
    if not sources:
        return
    root = product_root(git, url)
    seen = {}
    for label, name in sources:
        p = git(["rev-parse", "--verify", "--quiet", f"{name}^{{commit}}"])
        if p.returncode or not p.stdout.strip():
            raise AppError(f"[as_app] root guard: {label!r} names no commit here, so what it sends cannot be checked; nothing was pushed")
        sha = p.stdout.strip()
        roots = seen.get(sha) or _git_out(git, ["rev-list", "--max-parents=0", sha], f"list the roots of {label}").split()
        seen[sha] = roots
        if root is None:
            if roots != [sha]:
                raise AppError(f"[as_app] root guard: the product repository is empty, and its first push is one lone root commit; {label!r} "
                               f"({sha[:12]}) has history. Nothing was pushed")
        elif roots != [root]:
            raise AppError(f"[as_app] root guard: {label!r} ({sha[:12]}) reaches the root(s) {', '.join(r[:12] for r in roots)}, not the "
                           f"product's root {root[:12]}: it carries the private history. Move it onto the product's main first "
                           f"(git rebase --onto origin/main <its base> <branch>). Nothing was pushed")
    if root is None and len(seen) != 1:
        raise AppError("[as_app] root guard: the first push to the empty product repository sends one root commit, not several; nothing was pushed")


def main(argv=None, run=subprocess.run):
    argv = list(sys.argv[1:] if argv is None else argv)
    ident = DEFAULT_IDENTITY
    if argv[:1] == ["--identity"]:
        if len(argv) < 2 or argv[1] not in IDENTITIES:
            print(f"[as_app] --identity needs one of: {', '.join(IDENTITIES)}", file=sys.stderr)
            return 2
        ident, argv = argv[1], argv[2:]
    if argv[:1] == ["--check-form"]:                                  # a dry run of the post-time check on a file; mints nothing
        problems = verdict_form_problems(pathlib.Path(argv[1]).read_text(encoding="utf-8")) if len(argv) > 1 else ["give the comment file"]
        print("\n".join(problems) if problems else "form ok")
        return 2 if problems else 0
    try:
        if argv[:1] == ["--whoami"]:
            _, expires, name, email = mint(ident)
            print(f"acting as {name} <{email}> ({ident}); installation token for {token_scope(ident)[0]} minted, "
                 f"expires {expires} (not shown)")
            return 0
        if argv[:1] == ["--"]:
            argv = argv[1:]
        if not argv:
            print(__doc__)
            return 2
        cmd = check_command(argv, ident)              # refused before any token exists
        token, _, name, email = mint(ident)
        env = command_env(token, name, email)
        check_push(cmd, env)                          # the root guard: reads the product repository with the token, pushes nothing
    except AppError as e:
        print(e.code if isinstance(e.code, str) else "[as_app] refused", file=sys.stderr)
        return 2
    return run(cmd, env=env).returncode


if __name__ == "__main__":
    sys.exit(main())
