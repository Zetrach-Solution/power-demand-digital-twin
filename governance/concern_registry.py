#!/usr/bin/env python3
"""One canonical mechanism per registered concern: contract C44 (the architecture review of 2026-11-26, section B; the project lead's ask A4).

The registry is the section `concerns` of docs/architecture/model.yaml. Each concern the project already handles names its one canonical
mechanism, what it owns, the other files that may carry its signature (`allow`, each with why), and its known second mechanisms (an
`allow` entry with `second`, or an `elsewhere` entry for what no scan here lists). This module holds the tree to it and reads no
database; contract C44 runs it, so CI fails when a second mechanism appears, and the subagent briefs say which mechanism to extend.

  check: auto    with a signature in SIGNATURES below: every tracked file of code or configuration that implements the signature is part
                 of the canonical mechanism or listed under `allow`, or C44 fails. An `allow` entry whose file no longer implements it fails
                 too, so a second mechanism that is retired leaves the list. With `checked_by` instead: the contract it names (C43)
                 holds the concern with its own allow-list or ledger, and this module checks only that the contract exists.
  check: manual  no signature is reliable enough to scan for: every path the concern names must be tracked, nothing more.

What a signature reads. Each kind is one rule, the same for every concern that uses it:
  program   a program started from code. In Python, a string (docstrings left out) that is the program's name, as an argv item or a path
            ending in it, or a command line that starts with it and a flag; in any other file, the name followed by a flag on a line that
            is not a comment.
  text      a pattern in a Python string (docstrings left out), or on a line of another file once its comment is cut.
  module    a Python import of the module.
  filename  the tracked path itself.
The files read are the code and configuration that the pre-commit hook no-host-path reads (its `files` filter in .pre-commit-config.yaml:
one rule for what is code; a filename signature reads every tracked path). Out of scope, by rule: tests/ (a test plants or mocks a mechanism, it implements none), any path
with a folder named archive, docs/changelog, the registry itself and this file, which name every signature.

The ratchet, like C43's baseline: the registry may shrink and never grow without a record. Each concern is judged against its first
committed version (the oldest commit of model.yaml that holds it, read with git). An entry of `canonical` or `allow` that version did
not hold must name the decision record that admits it (`decision: "NNNN"`, a file in docs/decisions/) or the entry of that version it
is part of (`extends: <path>`, for a file split out of a canonical one); a new entry with `second` always fails, and so does an entry
that was a known second mechanism and is listed without `second` but with no decision. One entry with `second` is not new: a file that
version named under `elsewhere` (a known second mechanism outside the tree) and that has since come into the tree, listed still as a
second mechanism to retire. A concern once registered is never removed.

    python governance/concern_registry.py      prints each finding, and exits 1 if there is one
"""
import ast
import pathlib
import re
import subprocess
import sys
import tempfile
from typing import NamedTuple

import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "governance"))
import contract_scope  # noqa: E402  (HEADING: the one rule for what a contract section is)
import data_files  # noqa: E402  (tracked: the one way to list the files)

MODEL_REL = "docs/architecture/model.yaml"
RUNNER_REL = "governance/check_contracts.py"
DECISIONS_REL = "docs/decisions/"
SELF_REL = "governance/concern_registry.py"
SECOND = re.compile(r"#\d+|untracked")
# What is code or configuration: the `files` filter of the pre-commit hook no-host-path, the one rule.
CODE = re.compile(next(h for r in yaml.safe_load((ROOT / ".pre-commit-config.yaml").read_text(encoding="utf-8"))["repos"]
                       for h in r["hooks"] if h["id"] == "no-host-path")["files"])
DECISION_FILE = re.compile(r"docs/decisions/(\d{4})-[^/]+\.md")


class Signature(NamedTuple):
    kind: str            # program, text, module or filename
    patterns: tuple      # program and module: names; text and filename: compiled patterns
    needles: tuple       # lower-case substrings, one of which a file holds before it is parsed (speed only, never the verdict)


def program(*names):
    return Signature("program", names, tuple(n.lower() for n in names))


def text(needles, *patterns):
    return Signature("text", tuple(re.compile(p, re.I) for p in patterns), tuple(needles))


def module(*names):
    return Signature("module", names, names)


def filename(pattern):
    return Signature("filename", (re.compile(pattern),), ())


# concern id -> its signatures. A concern of the registry with `check: auto` and no `checked_by` has an entry here, and the reverse.
SIGNATURES = {
    "backups": (program("pg_dump", "pg_dumpall", "pg_restore"),),
    "scheduling": (text(("scheduledtask", "schtasks", "oncalendar"),
                        r"\bRegister-ScheduledTask\b", r"\bNew-ScheduledTaskTrigger\b", r"\bschtasks(?:\.exe)?\b.*\s/create\b", r"^\s*OnCalendar\s*="),
                   filename(r"\.timer$")),
    "alerting": (text(("slack", "webhook", "mailmessage", "hc-ping", "healthchecks_"),
                      r"hooks\.slack\.com", r"\bslack_webhook", r"webhook\.office\.com", r"discord(?:app)?\.com/api/webhooks",
                      r"\bSend-MailMessage\b", r"hc-ping\.com", r"^healthchecks_$", r"\bhealthchecks_[\w.${}-]*\.url\b"),
                 module("smtplib")),
    "stack_definitions": (filename(r"(?:^|/)(?:docker-)?compose[^/]*\.ya?ml$"),),
    "python_envs": (filename(r"(?:^|/)(?:uv\.lock|poetry\.lock|Pipfile(?:\.lock)?|pylock[^/]*\.toml|[^/]*requirements[^/]*\.(?:txt|in)"
                             r"|constraints[^/]*\.txt)$"),),
    "decision_records": (filename(r"(?:^|/)(?:decisions|adrs?)/\d{4}-[^/]+\.md$"),),
    "map_front_end": (text(("maplibregl", "l.map(", "deckgl"),
                           r"\bnew\s+maplibregl\.Map\s*\(", r"(?<![\w.])L\.map\s*\(", r"\bnew\s+(?:deck\.)?DeckGL\s*\("),
                      filename(r"(?:^|/)(?:leaflet|maplibre(?:-gl)?|deckgl)(?:\.min)?\.(?:js|css)$")),
}

_COMMENT_LINE = re.compile(r"^\s*(?:#|--|//|::|;|rem\s|<#)", re.I)
_TRAILING_COMMENT = re.compile(r"(?:^|\s)#.*$")


def out_of_scope(path):
    """True for a path no signature reads, by rule (see the module text)."""
    p = pathlib.PurePosixPath(path)
    return (path.startswith(("tests/", "docs/changelog")) or "archive" in p.parts[:-1] or path in (MODEL_REL, SELF_REL))


def _python_strings(source):
    """(the strings of a Python file with its docstrings left out, the modules it imports), or None when it does not parse."""
    try:
        tree = ast.parse(source)
    except (SyntaxError, ValueError):
        return None
    docs = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docs.add(id(first.value))
    strings = [n.value for n in ast.walk(tree) if isinstance(n, ast.Constant) and isinstance(n.value, str) and id(n) not in docs]
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module and not n.level}
    return strings, mods


def _code_lines(source):
    return [_TRAILING_COMMENT.sub("", line) for line in source.splitlines() if not _COMMENT_LINE.match(line)]


def _program_res(names):
    alt = "|".join(re.escape(n) for n in names)
    return (re.compile(rf"^(?:.*[\\/])?(?:{alt})(?:\.exe)?$", re.I),                        # an argv item, or a path ending in the program
            re.compile(rf"^(?:{alt})(?:\.exe)?\s+-", re.I),                                  # a command line: the program and a flag
            re.compile(rf"(?<![\w./$-])(?:{alt})(?:\.exe)?(?:['\"]?\s*,\s*['\"]|\s+)-", re.I))  # the same on a shell, PowerShell or YAML line


def implements(path, source, signatures):
    """True when the file at `path` with text `source` carries one of `signatures`."""
    for sig in signatures:
        if sig.kind == "filename" and sig.patterns[0].search(path):
            return True
    content = [s for s in signatures if s.kind != "filename"]
    if not content or not CODE.search(path) or source is None:
        return False
    low = source.lower()
    content = [s for s in content if any(n in low for n in s.needles)]
    if not content:
        return False
    parsed = _python_strings(source) if path.endswith((".py", ".pyi")) else None
    strings, mods = parsed if parsed is not None else (None, set())
    lines = None if parsed is not None else _code_lines(source)          # a Python file that does not parse is read as lines: never skipped
    for sig in content:
        if sig.kind == "module":
            if mods & set(sig.patterns) or (lines is not None and any(re.search(rf"^\s*(?:import|from)\s+{re.escape(m)}\b", ln) for ln in lines
                                                                       for m in sig.patterns)):
                return True
        elif sig.kind == "program":
            exact, command, shell = _program_res(sig.patterns)
            if strings is not None and any(exact.match(s) or command.match(s) for s in strings):
                return True
            if lines is not None and any(shell.search(ln) for ln in lines):
                return True
        elif sig.kind == "text":
            pool = strings if strings is not None else lines
            if any(p.search(s) for p in sig.patterns for s in pool):
                return True
    return False


# ---------------------------------------------------------------- the registry and its history
def section(model_text):
    """The `concerns` mapping of a model.yaml text, or None when it has none. Only that section is parsed."""
    m = re.search(r"^concerns:[ \t]*$", model_text, re.M)
    if not m:
        return None
    rest = model_text[m.start():].split("\n")
    end = next((i for i, ln in enumerate(rest[1:], 1) if ln and not ln[0].isspace() and not ln.startswith("#")), len(rest))
    got = yaml.safe_load("\n".join(rest[:end]))
    return (got or {}).get("concerns") if isinstance(got, dict) else None


def load(root=ROOT):
    return section((pathlib.Path(root) / MODEL_REL).read_text(encoding="utf-8")) or {}


def history(root=ROOT):
    """[(commit, concerns)], oldest first: the registry as each commit that changed model.yaml left it, for each that holds one. Raises
    RuntimeError when git cannot answer: a ratchet that cannot read its first version must not report that nothing grew."""
    log = subprocess.run(["git", "-C", str(root), "log", "--reverse", "--format=%H", "--", MODEL_REL], capture_output=True, text=True,
                         encoding="utf-8", timeout=120)
    if log.returncode != 0:
        raise RuntimeError(f"git log of {MODEL_REL} failed: {log.stderr.strip()[:200]}")
    shas = log.stdout.split()
    if not shas:
        return []
    cat = subprocess.run(["git", "-C", str(root), "cat-file", "--batch"], input="".join(f"{s}:{MODEL_REL}\n" for s in shas).encode(),
                         capture_output=True, timeout=120)
    if cat.returncode != 0:
        raise RuntimeError(f"git cat-file failed: {cat.stderr.decode('utf-8', 'replace').strip()[:200]}")
    out, i, past = cat.stdout, 0, []
    for sha in shas:
        nl = out.index(b"\n", i)
        head = out[i:nl].decode("utf-8", "replace").split()
        i = nl + 1
        if len(head) < 3:                                   # "<name> missing": a commit that deleted the file
            continue
        size = int(head[2])
        reg = section(out[i:i + size].decode("utf-8", "replace"))
        i += size + 1
        if reg:
            past.append((sha, reg))
    return past


def _entries(concern, field):
    return [{"path": e} if isinstance(e, str) else dict(e or {}) for e in (concern.get(field) or [])]


def _covers(entry_path, path):
    return path == entry_path or (entry_path.endswith("/") and path.startswith(entry_path))


def _exists(entry_path, tracked):
    return entry_path in tracked or (entry_path.endswith("/") and any(t.startswith(entry_path) for t in tracked))


def judge(registry, tracked, sources, past, signatures=None, decisions=(), sections=()):
    """[finding] for the registry against the tree. `tracked`: the tracked paths; `sources`: path -> text for the files that may carry a
    signature (None for a file that cannot be read); `past`: history(); `decisions`: the record numbers in docs/decisions/; `sections`:
    the contract ids of the runner."""
    signatures = SIGNATURES if signatures is None else signatures
    tracked = set(tracked)
    bad = []
    if not registry:
        return ["the registry is empty: model.yaml has no `concerns` section, so nothing would be checked"]
    for cid in sorted(set(signatures) - set(registry)):
        bad.append(f"{cid}: has a signature in {SELF_REL} but is not a concern of the registry")
    for cid, c in registry.items():
        c = c or {}
        where = f"{cid} ({MODEL_REL})"
        for field in ("description", "owns"):
            if not str(c.get(field) or "").strip():
                bad.append(f"{where}: no {field}")
        canonical, allow = _entries(c, "canonical"), _entries(c, "allow")
        check, by = c.get("check"), c.get("checked_by")
        if not canonical and check != "manual":      # a concern with nothing built yet is `canonical: []` and `check: manual` (decision 0059)
            bad.append(f"{where}: no canonical mechanism")
        scanned = check == "auto" and not by
        if check not in ("auto", "manual"):
            bad.append(f"{where}: check is {check!r}, not auto or manual")
        elif check == "manual" and (cid in signatures or by):
            bad.append(f"{where}: manual, yet it has a signature or a checked_by")
        elif check == "auto" and (cid in signatures) == bool(by):
            bad.append(f"{where}: auto needs exactly one of a signature in {SELF_REL} and a checked_by contract")
        if by and by not in sections:
            bad.append(f"{where}: checked_by {by}, which is not a contract of {RUNNER_REL}")
        for e in canonical + allow:
            p = str(e.get("path") or "")
            if not p:
                bad.append(f"{where}: an entry with no path: {e}")
            elif not _exists(p, tracked):
                bad.append(f"{where}: {p} is not tracked (delete the entry, or fix the path)")
            if "decision" in e and str(e["decision"]) not in decisions:
                bad.append(f"{where}: {p}: decision {e['decision']} is not a record in {DECISIONS_REL}")
        for e in allow:
            if len(str(e.get("why") or "")) < 20:
                bad.append(f"{where}: allow entry {e.get('path')} gives no reason (why)")
            if "second" in e and not SECOND.fullmatch(str(e["second"])):
                bad.append(f"{where}: allow entry {e.get('path')}: second is {e['second']!r}, not an issue (#NNNN) or untracked")
        for e in _entries(c, "elsewhere"):
            if not str(e.get("where") or "").strip() or not str(e.get("why") or "").strip() or not SECOND.fullmatch(str(e.get("second"))):
                bad.append(f"{where}: an elsewhere entry needs where, why and second (an issue or untracked): {e}")
        if scanned and cid in signatures:
            sigs = signatures[cid]
            permitted = [e["path"] for e in canonical + allow if e.get("path")]
            hits = sorted(p for p, src in sources.items() if not out_of_scope(p) and implements(p, src, sigs))
            for p in hits:
                if not any(_covers(e, p) for e in permitted):
                    bad.append(f"{cid}: {p} implements this concern outside its canonical mechanism ({', '.join(e['path'] for e in canonical)}); "
                               f"extend that instead, or register it in {MODEL_REL} with a decision record")
            for e in allow:
                p = e.get("path")
                if p in tracked and p not in hits:
                    bad.append(f"{cid}: {p} is on the allow-list but no longer implements this concern: delete its entry (the list only shrinks)")
    # the ratchet: each concern against its first committed version
    first = {}
    for _sha, reg in past:
        for cid, c in reg.items():
            first.setdefault(cid, (_sha, c or {}))
    for cid in sorted(set(first) - set(registry)):
        bad.append(f"{cid}: registered in commit {first[cid][0][:12]} and removed since; a registered concern stays (its second mechanisms shrink to none)")
    for cid, c in registry.items():
        if cid not in first:
            continue
        sha, base = first[cid]
        base_entries = {e["path"]: e for e in _entries(base, "canonical") + _entries(base, "allow") if e.get("path")}
        base_elsewhere = " ".join(str(e.get("where") or "") for e in _entries(base, "elsewhere"))
        for e in _entries(c or {}, "canonical") + _entries(c or {}, "allow"):
            p = e.get("path")
            if not p:
                continue
            old = base_entries.get(p)
            admitted = str(e.get("decision", "")) in decisions or (old is None and e.get("extends") in base_entries)
            if old is None and "second" in e and _named(pathlib.PurePosixPath(p).name, base_elsewhere):
                continue                                     # a known second mechanism of that version's `elsewhere`, now in the tree
            if old is None and "second" in e:
                bad.append(f"{cid}: {p} is a new second mechanism (not in the registry of {sha[:12]}); extend the canonical one instead")
            elif old is None and not admitted:
                bad.append(f"{cid}: {p} is new since the registry of {sha[:12]}: it names the decision record that admits it "
                           f"(decision: \"NNNN\") or the entry it is part of (extends)")
            elif old is not None and "second" in old and "second" not in e and not admitted:
                bad.append(f"{cid}: {p} was a known second mechanism in {sha[:12]} and is now listed as allowed with no decision record")
    return bad


def _named(name, text):
    """True when `text` names the file `name` as a whole word (a path ending in it counts; a longer name that ends in it does not)."""
    return re.search(r"(?<![\w.-])" + re.escape(name) + r"(?![\w.-])", text) is not None


def runner_contracts(root=ROOT):
    """The contract ids of the runner: its sections (contract_scope's headings) and the ids its checks are named with (C16b is a check of
    section C16)."""
    path = pathlib.Path(root) / RUNNER_REL
    if not path.is_file():
        return set()
    src = path.read_text(encoding="utf-8")
    return {m.group(1) for m in contract_scope.HEADING.finditer(src)} | set(re.findall(r"""check\(\s*f?["'](C\d+[a-z]?) """, src))


def scan(root=ROOT, files=None, registry=None, past=None, signatures=None):
    """(findings, summary) for the tree at `root`. `files` defaults to the tracked files, `registry` to model.yaml's, `past` to history();
    each can be given, so a test needs no git."""
    root = pathlib.Path(root)
    files = data_files.tracked(root) if files is None else list(files)
    registry = load(root) if registry is None else registry
    past = history(root) if past is None else past
    signatures = SIGNATURES if signatures is None else signatures
    needs_text = any(s.kind != "filename" for sigs in signatures.values() for s in sigs)
    sources = {}
    for f in files:
        if out_of_scope(f):
            continue
        if needs_text and CODE.search(f):
            try:
                sources[f] = (root / f).read_text(encoding="utf-8", errors="replace")
            except (FileNotFoundError, IsADirectoryError):
                continue                                            # tracked, deleted in the working tree: nothing to read
        else:
            sources[f] = None                                       # a filename signature reads the path only
    decisions = {m.group(1) for f in files if (m := DECISION_FILE.fullmatch(f))}
    bad = judge(registry, files, sources, past, signatures, decisions, runner_contracts(root))
    modes = [("auto" if c.get("check") == "auto" and not c.get("checked_by") else "by " + str(c.get("checked_by")) if c.get("checked_by")
              else str(c.get("check"))) for c in registry.values()]
    summary = {"concerns": len(registry), "scanned": modes.count("auto"), "delegated": sum(m.startswith("by ") for m in modes),
               "manual": modes.count("manual"), "files": len(sources),
               "second_in_tree": sum("second" in e for c in registry.values() for e in _entries(c or {}, "allow")),
               "second_elsewhere": sum(len(_entries(c or {}, "elsewhere")) for c in registry.values()),
               "first": past[0][0][:12] if past else None}
    return bad, summary


def self_test():
    """(ok, lines): each fault is planted in a scratch tree and must be found; a clean tree must give nothing. A check that cannot see a
    planted mechanism would let every real one through."""
    sigs = {"backups": SIGNATURES["backups"], "alerting": SIGNATURES["alerting"], "stack_definitions": SIGNATURES["stack_definitions"]}
    reg = {"backups": {"description": "d", "owns": "o", "check": "auto", "canonical": ["db/backup.py"], "allow": []},
           "alerting": {"description": "d", "owns": "o", "check": "auto", "canonical": ["ops/ping.py"], "allow": []},
           "stack_definitions": {"description": "d", "owns": "o", "check": "auto", "canonical": ["docker-compose.yml"], "allow": []}}
    plants = {
        "a program in a Python argv": ("tools/copy.py", 'import subprocess\nsubprocess.run(["docker", "exec", "db", "pg_' + 'dump", "-Fc"])\n'),
        "a program on a shell line": ("tools/copy.sh", "docker exec db pg_" + "restore -d x /tmp/a\n"),
        "a text signature in PowerShell": ("ops/notify.ps1", "Invoke-RestMethod -Uri $u  # to hooks.slack.com\n$u = 'https://hooks.sl" + "ack.com/x'\n"),
        "a module import": ("ops/mail.py", "import smtp" + "lib\n"),
        "a filename": ("infra/compose.extra.yaml", "services: {}\n"),
    }
    base = {"db/backup.py": '"""Takes the pg_' + 'dump."""\nARGV = ["pg_' + 'dump", "-Fc"]\n', "ops/ping.py": "import smtp" + "lib\n",
            "docker-compose.yml": "services: {}\n", "tools/clean.py": '"""Mentions pg_' + 'dump in a docstring only."""\n# pg_' + 'dump -Fc in a comment\n'}
    lines, ok = [], True
    try:
        with tempfile.TemporaryDirectory() as tmp:
            for rel, body in base.items():
                (pathlib.Path(tmp) / rel).parent.mkdir(parents=True, exist_ok=True)
                (pathlib.Path(tmp) / rel).write_text(body, encoding="utf-8")
            clean, _ = scan(tmp, files=list(base), registry=reg, past=[], signatures=sigs)
            lines.append(("  ok      " if not clean else "  FAILED  ") + "a clean tree gives nothing" + (f": {clean}" if clean else ""))
            ok = ok and not clean
            for what, (rel, body) in plants.items():
                (pathlib.Path(tmp) / rel).parent.mkdir(parents=True, exist_ok=True)
                (pathlib.Path(tmp) / rel).write_text(body, encoding="utf-8")
                got, _ = scan(tmp, files=list(base) + [rel], registry=reg, past=[], signatures=sigs)
                hit = any(rel in g for g in got)
                lines.append(("  ok      " if hit else "  FAILED  ") + what + " is found")
                ok = ok and hit
            grown = {k: dict(v) for k, v in reg.items()}
            grown["backups"]["allow"] = [{"path": "tools/copy.py", "why": "a second route for the sake of the self-test", "second": "untracked"}]
            got, _ = scan(tmp, files=list(base) + ["tools/copy.py"], registry=grown, past=[("0" * 40, reg)], signatures=sigs)
            hit = any("new second mechanism" in g for g in got)
            lines.append(("  ok      " if hit else "  FAILED  ") + "a second mechanism added to the allow-list is found")
            ok = ok and hit
            known = {k: dict(v) for k, v in reg.items()}
            known["backups"]["elsewhere"] = [{"where": "a dump script in another folder, my_copy.py", "why": "w", "second": "untracked"}]
            got, _ = scan(tmp, files=list(base) + ["tools/copy.py"], registry=grown, past=[("0" * 40, known)], signatures=sigs)
            hit = any("new second mechanism" in g for g in got)
            lines.append(("  ok      " if hit else "  FAILED  ") + "a file `elsewhere` does not name is still a new second mechanism")
            ok = ok and hit
    except OSError as e:
        return False, [f"  FAILED  the scratch tree could not be written: {e}"]
    return ok, ["concern registry self-test"] + lines


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    ok, lines = self_test()
    if not ok:
        print("\n".join(lines))
        return 1
    try:
        bad, summary = scan()
    except RuntimeError as e:
        print(f"the registry's first version could not be read: {e}")
        return 1
    for line in bad:
        print(line)
    print(f"{summary['concerns']} concerns ({summary['scanned']} scanned, {summary['delegated']} held by another contract, {summary['manual']} manual), "
          f"{summary['files']} files read; {len(bad)} finding(s)")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
