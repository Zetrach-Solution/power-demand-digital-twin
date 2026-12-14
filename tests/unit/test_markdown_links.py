"""Relative Markdown links (architecture review, action 7): every one names a tracked file or folder, so a link to a file that moved or was
removed fails here, not in a reader's browser. It moved out of governance/lint_ratchet.py with no change of rule (#878).

A link is `[text](path)`, `![alt](path)` or a reference definition `[id]: path`, outside fenced code and code spans. It resolves from the linking
file's folder (a leading `/` from the repository root, as GitHub does); a link with a scheme (`https:`, `mailto:`) or a bare `#anchor` is not
followed, and the anchor of a path is dropped. A file under an `archive/` folder is history and is not checked; a link from a living document
into one is.
"""
import pathlib
import posixpath
import re
import subprocess
import urllib.parse

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]

LINK_INLINE = re.compile(r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*(<[^>]*>|[^)\s]+)(?:\s+[\"'(][^)]*)?\)")
LINK_REF = re.compile(r"^ {0,3}\[(?!\^)[^\]]+\]:\s*(<[^>]*>|\S+)")       # a reference definition; `[^1]: ...` is a footnote, not a link
LINK_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")
FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
CODE_SPAN = re.compile(r"(`+).*?\1")


def markdown_links(text):
    """[(1-based line, target)] for the links of a Markdown text, outside fenced code blocks and code spans."""
    out, fence = [], None
    for n, line in enumerate(text.splitlines(), 1):
        m = FENCE.match(line)
        if m:
            run = m.group(1)
            if fence is None:
                fence = run
            elif run[0] == fence[0] and len(run) >= len(fence) and not line.strip()[len(run):].strip():
                fence = None                                                # only a bare fence at least as long as the opening one closes it
            continue
        if fence is not None:
            continue
        bare = CODE_SPAN.sub("", line)
        out += [(n, x.group(1)) for x in LINK_INLINE.finditer(bare)] + [(n, x.group(1)) for x in LINK_REF.finditer(bare)]
    return out


def link_path(source, target):
    """The repository path a link in `source` points at, or None when it is not a relative link (a scheme, a bare anchor, empty)."""
    target = target.strip().strip("<>")
    if not target or target.startswith("#") or LINK_SCHEME.match(target):
        return None
    path = urllib.parse.unquote(target.split("#", 1)[0].split("?", 1)[0])
    if not path:
        return None
    if path.startswith("/"):
        return posixpath.normpath(path.strip("/")) if path.strip("/") else "."
    return posixpath.normpath(posixpath.join(posixpath.dirname(source), path))


def dead_links(root):
    """['path:line: target (-> resolved): ...'] for every relative link of a tracked Markdown file outside archive/ that names no tracked path."""
    p = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True)
    files = sorted(x for x in p.stdout.decode("utf-8").split("\0") if x)
    known = {".", *files}
    for f in files:
        parts = f.split("/")
        known.update("/".join(parts[:i]) for i in range(1, len(parts)))
    out = []
    for f in files:
        if not f.endswith(".md") or "archive" in pathlib.PurePosixPath(f).parts[:-1]:
            continue
        try:
            text = (pathlib.Path(root) / f).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for n, target in markdown_links(text):
            path = link_path(f, target)
            if path is not None and path.rstrip("/") not in known:
                out.append(f"{f}:{n}: {target} (-> {path}): not a tracked file or folder")
    return out


def test_links_are_found_outside_code_and_footnotes_are_not_links():
    text = "\n".join(["See [a](a.md) and ![img](pics/x.png \"title\").", "`[not](code.md)` and [b](<b c.md>)",
                      "```bash", "[inside](fence.md)", "```", "[ref]: refs/r.md", "[^1]: a footnote, not a link",
                      "~~~~", "[x](tilde.md)", "~~~", "[still](fenced.md)", "~~~~", "[[wiki]](prose)"])
    assert markdown_links(text) == [(1, "a.md"), (1, "pics/x.png"), (2, "<b c.md>"), (6, "refs/r.md"), (13, "prose")]


@pytest.mark.parametrize("source,target,want", [
    ("docs/a.md", "b.md", "docs/b.md"), ("docs/a.md", "../README.md", "README.md"), ("docs/a.md", "./x/y.md#part", "docs/x/y.md"),
    ("docs/a.md", "/RUNBOOK.md", "RUNBOOK.md"), ("docs/a.md", "b%20c.md", "docs/b c.md"), ("docs/a.md", "<b c.md>", "docs/b c.md"),
    ("docs/a.md", "https://example.org/x.md", None), ("docs/a.md", "mailto:x@example.org", None), ("docs/a.md", "#anchor", None),
    ("docs/a.md", "../../outside.md", "../outside.md")])
def test_a_link_resolves_from_the_linking_file(source, target, want):
    assert link_path(source, target) == want


def test_dead_links_names_each_missing_target_and_skips_history(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    for name, text in {"README.md": "[ok](docs/a.md) [folder](docs) [dead](docs/gone.md#x) [web](https://example.org)\n",
                       "docs/a.md": "[up](../README.md)\n[sibling repo](../../pgdt-ops/x.md)\n",
                       "docs/archive/old.md": "[moved](gone.md)\n", "docs/b.txt": "[not markdown](gone.md)\n"}.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    assert [x.split(" (")[0] for x in dead_links(tmp_path)] == ["README.md:1: docs/gone.md#x", "docs/a.md:2: ../../pgdt-ops/x.md"]


def test_the_repository_has_no_dead_relative_markdown_link():
    """Over the repository's tracked files (git ls-files), so a change to a document alone is checked."""
    dead = dead_links(ROOT)
    assert dead == [], "dead relative links:\n" + "\n".join(dead)
