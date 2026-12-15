"""Paper A's frozen baseline is not part of PGDT (#728): no live code or configuration reaches it.

The weekly comparison (orchestration/weekly_compare.py, its registry research_candidates.yaml and its Linear poster) scored candidates
against the frozen v6.5 files in the Paper A workspace; it is deleted with its tests. This holds the end state: no tracked file of the code
and configuration folders names the Paper A workspace or the frozen copy, and the deleted files stay deleted. History
(any archive folder) is not live and is not read. The safety rules that tell a session never to touch the workspace live in CLAUDE.md and the
charter, which are not among the folders read here.

The NDA data left with it: db/init/, which builds an empty database, makes no proprietary schema and grants nothing on one.
"""
import pathlib
import re
import subprocess

ROOT = pathlib.Path(__file__).resolve().parents[2]
LIVE = ("orchestration", "dt", "pipelines", "conf", "dbt", "web/src", "governance", "db/pub")
NAMES = ("PaperA_workspace", "freeze_v65")
GONE = ("orchestration/weekly_compare.py", "orchestration/research_candidates.yaml", "orchestration/post_to_linear.py")


def _tracked():
    out = subprocess.run(["git", "ls-files", "--", *LIVE], cwd=ROOT, capture_output=True, text=True, check=True).stdout.splitlines()
    return [p for p in out if "/archive/" not in f"/{p}"]


def test_no_live_file_names_the_frozen_baseline():
    hits = []
    for rel in _tracked():
        path = ROOT / rel
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            continue
        hits += [f"{rel}: {name}" for name in NAMES if name.lower() in text.lower()]
    assert not hits, "live code or configuration still reaches Paper A's frozen baseline (#728):\n" + "\n".join(hits)


def test_the_weekly_comparison_stays_deleted():
    assert [p for p in GONE if (ROOT / p).exists()] == []


def test_an_empty_database_is_built_without_the_proprietary_tier():
    """db/init/ builds a fresh warehouse; the NDA data is not part of PGDT, so no init file makes the proprietary schema, a table in it or a grant
    on it. The sensitivity class 'proprietary' in the dictionary's CHECK is a label, not a schema (db/init/README.md)."""
    init = ROOT / "db" / "init"
    assert not (init / "07_tables_proprietary.sql").exists()
    schema = re.compile(r"\bSCHEMA\s+(?:IF\s+NOT\s+EXISTS\s+)?[\w\s,]*\bproprietary\b|\bproprietary\.\w", re.IGNORECASE)
    hits = [f"{p.name}:{n}" for p in sorted(init.glob("*.sql"))
            for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1) if schema.search(line.split("--", 1)[0])]
    assert not hits, "db/init still builds or grants on the proprietary schema (#728):\n" + "\n".join(hits)
