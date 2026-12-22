"""The copy order (issue 1535, the Validator's ruling on the bundled copy): which copy commit a load holds, as one integer a client can compare.

Four things are held here, each from the Validator's conditions of 2026-11-17:
- `_copy` is a META stem of exactly two rows. It is not a published or a held-back stem, a copy file with that name stops the load, and the files' rows never include it.
- A run holds four reserved rows (two keys, two languages) from git (product_text.meta_rows, which dbt's stg_pub__product_text adds), and nothing else under the stem.
- /v1/copy never carries `_copy` in a body, on any language or run path, and sends the order in `X-Copy-Order`; no other reader of pub.product_copy can return it.
- copy_order() reads git and stops on every state in which the number would not name the copy that is loaded.
"""
import ast
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import time

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import test_api_store as store_tests  # noqa: E402
from test_api_disclosure import call, resolve  # noqa: E402

from dt.api import app as api  # noqa: E402
from dt.api import store as pubstore  # noqa: E402
from dt.core import disclosure_rules as rules  # noqa: E402
from dt.publish import product_text  # noqa: E402

SHA = "a" * 40
COPY_DIR = REPO / "docs" / "product" / "copy"
NL = chr(10)


# ---- the META stem in the rules ------------------------------------------------------------------------------------------------------------------------------------------------

def test_the_meta_class_is_exactly_the_two_reserved_rows_and_nothing_else_under_the_stem():
    assert rules.COPY_META_STEM == "_copy" and rules.COPY_META_ROWS == ("order", "commit")
    assert rules.copy_class("_copy", "order") == "meta" and rules.copy_class("_copy", "commit") == "meta"
    for key in ("", "anything", "Order", "order ", "order_one", "commit.x", "order,commit"):
        assert rules.copy_class("_copy", key) is None, key
    assert rules.copy_class("_copy2", "order") is None and rules.copy_class("copy", "order") is None            # only the exact stem
    assert "_copy" not in rules.COPY_PUBLISHED_STEMS + rules.COPY_HELD_BACK_STEMS                              # it is neither a published nor a held-back stem
    assert not rules.copy_unconfirmed_risk("_copy", "order")


def test_an_unlisted_stem_still_stops_and_so_does_a_copy_file_named_copy(tmp_path):
    body = NL.join(["# Copy: a test file", "", "| Key | EN |", "|---|---|", "| order | 9 |", "", "JA UI copy:", "", "```text", "| order | 9 |", "```"]) + NL
    (tmp_path / "_copy.md").write_text(body, encoding="utf-8")
    with pytest.raises(SystemExit, match=r"_copy\.md is in neither"):
        product_text.published_rows(tmp_path, rules)
    (tmp_path / "_copy.md").unlink()
    (tmp_path / "other.md").write_text(body, encoding="utf-8")
    with pytest.raises(SystemExit, match=r"other\.md is in neither"):
        product_text.published_rows(tmp_path, rules)


def test_the_files_rows_never_include_a_meta_row():
    rows, _ = product_text.published_rows(COPY_DIR, rules)
    assert not [r for r in rows if r["key"].split(".", 1)[0] == rules.COPY_META_STEM]                         # the bundle is built from these rows: it never sees `_copy`
    assert not [k for k in product_text.nested_all(COPY_DIR) if k == rules.COPY_META_STEM]


# ---- the reserved rows ---------------------------------------------------------------------------------------------------------------------------------------------------------

def test_the_reserved_rows_are_four_and_an_order_or_a_commit_that_is_not_what_git_gives_is_refused():
    got = product_text.meta_rows(412, SHA, rules)
    assert [(r["key"], r["lang"], r["text"]) for r in got] == [("_copy.order", "en", "412"), ("_copy.order", "ja", "412"), ("_copy.commit", "en", SHA), ("_copy.commit", "ja", SHA)]
    for order, commit in ((0, SHA), (-3, SHA), (True, SHA), ("412", SHA), (4.0, SHA), (412, "A" * 40), (412, "a" * 39), (412, "g" * 40), (412, "")):
        with pytest.raises(SystemExit, match="not a positive integer"):
            product_text.meta_rows(order, commit, rules)


# ---- copy_order reads git --------------------------------------------------------------------------------------------------------------------------------------------------------

GIT_QUIET = ("-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false")


def git(repo, *args):
    """One git call in a throwaway repository. A failure names the command and both streams (a bare stderr once left a failed run undiagnosable), and a call that lost a race for
    `.git/index.lock` (a virus scanner or indexer touching a file of the repository under a loaded machine) is tried again, up to five times: that is a lock, not an answer."""
    for attempt in range(5):
        r = subprocess.run(["git", "-C", str(repo), *GIT_QUIET, *args], capture_output=True, text=True, timeout=120)
        if r.returncode == 0 or "index.lock" not in r.stderr:
            break
        time.sleep(0.2 * (attempt + 1))
    assert r.returncode == 0, f"git {' '.join(args)} in {repo} returned {r.returncode}: stderr={r.stderr!r} stdout={r.stdout!r}"
    return r.stdout.strip()


@pytest.fixture(autouse=True)
def clean_git_environment(monkeypatch):
    """The copy_order tests make their own repositories: no GIT_* variable of the process that runs the suite (a hook, a wrapper, a parent checkout) may point git elsewhere."""
    for name in [n for n in os.environ if n.startswith("GIT_")]:
        monkeypatch.delenv(name)


def refreshed(repo):
    """Make git re-read every tracked file from disk before copy_order asks for the status, so that an edit written in the same second as the commit, or by a coarse clock, is never
    taken for the committed content (git's racy-index case). The check under test is unchanged: it still reads `git status`."""
    git(repo, "update-index", "-q", "--really-refresh")


def commit(repo, name, text):
    path = repo / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline=NL)
    git(repo, "add", "-A")
    git(repo, "commit", "-q", "-m", f"change {name}")
    return git(repo, "rev-parse", "HEAD")


@pytest.fixture
def repo(tmp_path):
    git(tmp_path, "init", "-q", "-b", "main")
    commit(tmp_path, "README.md", "a")
    return tmp_path


def on_main(repo):
    git(repo, "update-ref", "refs/remotes/origin/main", "HEAD")


def test_the_order_counts_only_the_commits_that_touched_the_copy_and_the_commit_is_the_last_of_them(repo):
    commit(repo, "docs/product/copy/a.md", "1")
    commit(repo, "elsewhere.txt", "x")                                                                        # an unrelated commit does not move the order
    last = commit(repo, "docs/product/copy/a.md", "2")
    commit(repo, "elsewhere.txt", "y")
    on_main(repo)
    assert product_text.copy_order(repo) == (2, last)
    after = commit(repo, "docs/product/copy/b.md", "1")
    on_main(repo)
    assert product_text.copy_order(repo) == (3, after)


def test_it_stops_on_an_empty_history_dirty_or_untracked_copy_a_head_off_main_and_a_shallow_clone(repo, tmp_path_factory):
    on_main(repo)
    with pytest.raises(SystemExit, match="no commit .* touched"):
        product_text.copy_order(repo)
    commit(repo, "docs/product/copy/a.md", "1")
    on_main(repo)
    assert product_text.copy_order(repo)[0] == 1
    (repo / "docs/product/copy/a.md").write_text("edited", encoding="utf-8")
    refreshed(repo)
    with pytest.raises(SystemExit, match="uncommitted or untracked"):
        product_text.copy_order(repo)
    git(repo, "checkout", "-q", "--", "docs/product/copy/a.md")
    (repo / "docs/product/copy/new.md").write_text("x", encoding="utf-8")
    refreshed(repo)
    with pytest.raises(SystemExit, match="uncommitted or untracked"):
        product_text.copy_order(repo)
    (repo / "docs/product/copy/new.md").unlink()
    commit(repo, "docs/product/copy/a.md", "2")                                                               # HEAD is now ahead of origin/main
    with pytest.raises(SystemExit, match="not on origin/main"):
        product_text.copy_order(repo)
    on_main(repo)
    shallow = tmp_path_factory.mktemp("shallow") / "c"
    shutil.copytree(repo, shallow)                                                                            # a shallow repository is one whose .git/shallow lists a commit with its parents cut off:
    (shallow / ".git" / "shallow").write_text(git(shallow, "rev-parse", "HEAD") + NL, encoding="utf-8")       # git itself answers `is-shallow-repository` from that file, with no process but git
    assert git(shallow, "rev-parse", "--is-shallow-repository") == "true"
    with pytest.raises(SystemExit, match="shallow clone"):
        product_text.copy_order(shallow)


def test_a_real_depth_one_clone_is_a_shallow_clone_to_copy_order(repo, tmp_path_factory):
    """The same stop on a repository made by `git clone --depth 1`. Making the clone is the host's work, not the code's: if git cannot make it here (it exited 128 once, inside a full
    verify run, and the reason was not kept), the test is skipped with git's own words, and the case above still holds the stop."""
    commit(repo, "docs/product/copy/a.md", "1")
    on_main(repo)
    target = tmp_path_factory.mktemp("clone") / "c"
    for attempt in range(3):
        cloned = subprocess.run(["git", "clone", "-q", "--depth", "1", repo.as_uri(), str(target)], capture_output=True, text=True, timeout=120)
        if cloned.returncode == 0:
            break
        shutil.rmtree(target, ignore_errors=True)
        time.sleep(0.5 * (attempt + 1))
    else:
        pytest.skip(f"git clone --depth 1 of {repo.as_uri()} failed three times in this process: returncode={cloned.returncode} stderr={cloned.stderr!r}")
    git(target, "update-ref", "refs/remotes/origin/main", "HEAD")
    with pytest.raises(SystemExit, match="shallow clone"):
        product_text.copy_order(target)


# ---- /v1/copy: the header, and no `_copy` in any body ---------------------------------------------------------------------------------------------------------------------------

class Db(store_tests.FakeDB):
    """The store tests' fake database, with the reserved rows added to the bulk read and a configurable answer to the order read."""

    def __init__(self, order_text="412"):
        super().__init__()
        self.order_text = order_text

    def __call__(self, view, sql, params=()):
        if "FROM pub.product_copy WHERE run_id = %s AND key = %s AND lang = %s" in sql and params[1] == "_copy.order":
            return [] if self.order_text is None else [{"text": self.order_text}]
        rows = super().__call__(view, sql, params)
        if sql.startswith("SELECT key, lang, text FROM pub.product_copy"):
            rows = rows + [{"key": f"_copy.{row}", "lang": lang, "text": text} for row, text in (("order", "412"), ("commit", SHA)) for lang in params[1]]
        return rows


def serve(order_text="412"):
    db = Db(order_text)
    return db, api.create_app(pubstore.PubStore(db, "0.4.1"), resolve=resolve)


@pytest.mark.parametrize("query", ["", "lang=en", "lang=ja"])
def test_the_body_never_holds_the_meta_stem_and_the_header_carries_the_order_as_an_integer(query):
    _, app = serve()
    for audience in (None, "partner", "internal"):
        got = call(app, "/v1/copy", audience=audience, query=query)
        assert got["status"] == 200
        text = got["body"].decode("utf-8")
        assert "_copy" not in json.loads(text) and "_copy" not in text and SHA not in text and "412" not in text
        assert got["headers"][b"x-copy-order"] == b"412"


@pytest.mark.parametrize("query", ["run_id=r1", "run_id=r1&lang=ja"])
def test_a_run_id_is_refused_for_the_public_route_and_the_refusal_holds_nothing_of_the_stem(query):
    _, app = serve()
    got = call(app, "/v1/copy", query=query)
    assert got["status"] == 400 and b"_copy" not in got["body"] and b"x-copy-order" not in got["headers"]


@pytest.mark.parametrize("order_text", [None, "", "0", "-1", "4.0", "abc", "4 12", "٤"])
def test_a_run_with_no_valid_order_sends_no_header_and_the_body_is_unchanged(order_text):
    _, app = serve(order_text)
    got = call(app, "/v1/copy")
    assert got["status"] == 200 and b"x-copy-order" not in got["headers"]
    assert json.loads(got["body"]) == {"shell": {"en": {"Title": "Grid"}, "ja": {"Title": "G"}}, "grid-web": {"en": {"Opening, short": "Opened at the hour"}, "ja": {"Opening, short": "O"}},
                                        "headroom": {"en": {"Note. Long": "A note."}, "ja": {}}}


def test_a_missing_run_is_still_not_found_and_sends_no_header():
    class NoRun(Db):
        def __call__(self, view, sql, params=()):
            if sql == pubstore.LATEST_RUN:
                return []
            return super().__call__(view, sql, params)
    app = api.create_app(pubstore.PubStore(NoRun(), "0.4.1"), resolve=resolve)
    got = call(app, "/v1/copy")
    assert got["status"] == 404 and b"x-copy-order" not in got["headers"]


def test_no_other_reader_of_the_copy_table_can_be_asked_for_a_meta_row():
    """Every statement of the store that reads pub.product_copy either is the bulk read (which skips the stem) or names its keys; none of the named keys is a `_copy` key."""
    source = (REPO / "dt" / "api" / "store.py").read_text(encoding="utf-8")
    # the string literals as the parser reads them, whatever their quotes or layout: ruff format writes a statement that holds a double quote
    # (COLLATE "C") in single quotes rather than escape it, and adjacent literals split over lines arrive as one constant
    literals = [n.value for n in ast.walk(ast.parse(source)) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
    statements = [t for t in literals if t.startswith("SELECT ") and re.search(r"FROM pub\.product_copy\b", t)]
    # the bulk read, the order read and the four named-key reads; the fourth is the dataset files' notes (copy_rows), whose keys dbt's meta names and
    # dt/api/datasets.py holds to a lower-case stem, so no `_copy` key can be asked
    assert len(statements) == 6, statements
    bulk = [s for s in statements if "AND key" not in s]
    assert len(bulk) == 1 and "lang = ANY" in bulk[0]
    named = [s for s in statements if "AND key" in s]
    assert len(named) == 5
    called = re.findall(r'rules\.COPY_META_STEM', source)
    assert len(called) == 2                                                                                   # exactly the skip in copy() and the order read: no third place uses the stem
    for literal in literals:
        assert not literal.startswith("_copy."), literal


def test_the_readiness_count_of_product_text_leaves_the_reserved_rows_out():
    source = (REPO / "db" / "pub" / "readiness.py").read_text(encoding="utf-8")
    assert "key NOT IN ('_copy.order', '_copy.commit')" in source
