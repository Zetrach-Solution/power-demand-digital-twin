"""The product-copy loader (db/pub/load_product_text.py): which rows it lets out, what it refuses, and what the dry run and the apply send.
The SQL is run on a real Postgres by PGDT_state/platform/copy_rehearse.py; here the database is a recorder that echoes the COPY block it was sent."""
import pathlib
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "db" / "pub"))
import apply_pub  # noqa: E402
import load_product_text as loader  # noqa: E402

from dt.core import disclosure_rules as rules  # noqa: E402
from dt.db import bind  # noqa: E402
from dt.publish import product_text  # noqa: E402

NL = chr(10)
JA_HELLO = "".join(chr(c) for c in (0x3053, 0x3093, 0x306B, 0x3061, 0x306F))         # a Japanese greeting without a Japanese character in the source


def copy_file(rows_en, rows_ja):
    """A copy file in the shape of product_text: an English table and a JA fence."""
    en = NL.join(["| Key | EN |", "|---|---|"] + [f"| {k} | {t} |" for k, t in rows_en])
    ja = NL.join(["JA UI copy:", "", "```text"] + [f"| {k} | {t} |" for k, t in rows_ja] + ["```"])
    return "# Copy: a test file" + NL + NL + en + NL + NL + ja + NL


REAL_COPY_ORDER = product_text.copy_order


@pytest.fixture(autouse=True)
def copy_order(monkeypatch):
    """The loader records the copy order it reads from git (product_text.copy_order, tested in test_product_text_order.py); here the temporary copy directories are not a git checkout."""
    monkeypatch.setattr(product_text, "copy_order", lambda repo, base="origin/main": (7, "a" * 40))


@pytest.fixture
def copy_dir(tmp_path, monkeypatch):
    """Three stems: pub (published), hidden (held back whole) and mixed (published, with one row held back and one risk-word row confirmed)."""
    (tmp_path / "pub.md").write_text(copy_file([("Headline", "Hello {run}"), ("Back, slash", "a b\\c")], [("Headline", JA_HELLO + " {run}"), ("Back, slash", "x")]), encoding="utf-8")
    (tmp_path / "hidden.md").write_text(copy_file([("Secret", "internal words")], [("Secret", "x")]), encoding="utf-8")
    (tmp_path / "mixed.md").write_text(copy_file([("Fine", "ok"), ("Basis marker", "basis words"), ("Load failed", "could not load")],
                                                 [("Fine", "y"), ("Basis marker", "z"), ("Load failed", "w")]), encoding="utf-8")
    monkeypatch.setattr(rules, "COPY_PUBLISHED_STEMS", ("pub", "mixed"))
    monkeypatch.setattr(rules, "COPY_HELD_BACK_STEMS", ("hidden",))
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ("mixed.Basis marker",))
    monkeypatch.setattr(rules, "COPY_CONFIRMED_KEYS", ("mixed.Load failed",))
    return tmp_path


def test_the_loaders_real_path_reads_the_order_from_a_git_checkout_with_the_copy_folder_given(tmp_path, monkeypatch, capsys):
    """Unmocked: main() hands the copy folder (not the checkout's root) to copy_order, and git must still count the commits of docs/product/copy from the root."""
    import subprocess
    monkeypatch.setattr(product_text, "copy_order", REAL_COPY_ORDER)
    monkeypatch.setattr(rules, "COPY_PUBLISHED_STEMS", ("pub",))
    monkeypatch.setattr(rules, "COPY_HELD_BACK_STEMS", ())
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ())
    monkeypatch.setattr(rules, "COPY_CONFIRMED_KEYS", ())
    folder = tmp_path / "docs" / "product" / "copy"
    folder.mkdir(parents=True)

    def git(*a):
        r = subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false", *a], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        return r.stdout.strip()
    git("init", "-q", "-b", "main")
    (tmp_path / "README.md").write_text("a", encoding="utf-8")
    (folder / "pub.md").write_text(copy_file([("Headline", "One")], [("Headline", "x")]), encoding="utf-8", newline=NL)
    git("add", "-A"); git("commit", "-q", "-m", "one")
    (folder / "pub.md").write_text(copy_file([("Headline", "Two")], [("Headline", "x")]), encoding="utf-8", newline=NL)
    git("add", "-A"); git("commit", "-q", "-m", "two")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    last = git("rev-parse", "HEAD")
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--copy-dir", str(folder)]) == 0
    assert f"plus the copy order 2 (commit {last[:12]})" in capsys.readouterr().out
    sent = db.writes()[0]
    assert "_copy.order" in sent and last in sent


class Db:
    """Stands in for apply_pub.psql and echoes what the last script's COPY block held, as the table would give it back."""

    def __init__(self, build=True, have=(), tamper=None):
        self.build, self.have, self.tamper, self.sent, self.stored = build, list(have), tamper or {}, [], []

    @staticmethod
    def unescape(field):
        out, i = "", 0
        while i < len(field):
            if field[i] == chr(92) and i + 1 < len(field) and field[i + 1] in "tnr" + chr(92):
                out += {"t": chr(9), "n": NL, "r": chr(13), chr(92): chr(92)}[field[i + 1]]
                i += 2
            else:
                out += field[i]
                i += 1
        return out

    def block(self, text):
        header = text.split("COPY pc_in (", 1)[1].split(")", 1)[0]
        columns = [c.strip() for c in header.split(",")]                                    # the columns the script NAMES
        body = text.split("COPY pc_in (", 1)[1].split("FROM STDIN;" + NL, 1)[1].split(chr(92) + "." + NL, 1)[0]
        return [dict(zip(columns, [self.unescape(f) for f in line.split(chr(9))], strict=False)) for line in body.split(NL) if line]

    def lines(self, rows):
        out = ""
        for r in rows:
            text = self.tamper.get((r["key"], r["lang"]), r["text"])
            out += chr(9).join(("stored", r["key"], r["lang"], text)) + NL
        return out

    def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                      # as apply_pub.psql binds
        self.sent.append((sql, data))
        if data is not None:
            text = data.decode("utf-8")
            if "COPY pc_in" in text:
                rows = sorted(self.block(text), key=lambda r: (r["key"].encode("utf-8"), r["lang"]))
                if text.rstrip().endswith("COMMIT;"):
                    self.stored = rows
                return "BEGIN" + NL + self.lines(rows) + "ROLLBACK" + NL
            return ""
        if "FROM metadata.build_info" in sql:
            return "1" + NL if self.build else "0" + NL
        if sql.startswith("SELECT key || chr(9) || lang"):
            return "".join(f"{k}\t{lang}\n" for k, lang in self.have)
        if sql.startswith("SELECT 'stored'"):
            return self.lines(self.stored)
        raise AssertionError(sql)

    def writes(self):
        return [d.decode("utf-8") for _, d in self.sent if d is not None]


@pytest.fixture
def pub(monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    db = Db()
    monkeypatch.setattr(apply_pub, "psql", db)
    return db


def test_the_rows_are_keyed_by_stem_in_byte_order_with_the_held_back_ones_left_out(copy_dir):
    rows, held = loader.rows_of(copy_dir)
    assert [(r["key"], r["lang"]) for r in rows] == [("mixed.Fine", "en"), ("mixed.Fine", "ja"), ("mixed.Load failed", "en"), ("mixed.Load failed", "ja"),
                                                      ("pub.Back, slash", "en"), ("pub.Back, slash", "ja"), ("pub.Headline", "en"), ("pub.Headline", "ja")]
    assert held == 4                                                               # hidden.Secret in two languages and mixed.Basis marker in two
    assert {r["text"] for r in rows if r["key"] == "pub.Headline"} == {"Hello {run}", JA_HELLO + " {run}"}      # placeholders are left as they are
    assert not [r for r in rows if r["key"].startswith("hidden.") or r["key"] == "mixed.Basis marker"]


def test_a_stem_in_neither_list_a_missing_listed_row_a_risk_word_and_an_empty_text_each_stop_the_load(copy_dir, monkeypatch):
    (copy_dir / "new.md").write_text(copy_file([("A", "b")], [("A", "c")]), encoding="utf-8")
    with pytest.raises(SystemExit, match=r"new\.md is in neither"):
        loader.rows_of(copy_dir)
    (copy_dir / "new.md").unlink()
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ("mixed.Basis marker", "mixed.Renamed row"))
    with pytest.raises(SystemExit, match="no copy file has that row"):
        loader.rows_of(copy_dir)
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ())                          # the Basis marker row now publishes under its own name, and its name holds a risk word
    with pytest.raises(SystemExit, match="holds a risk word"):
        loader.rows_of(copy_dir)
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ("mixed.Basis marker",))
    (copy_dir / "pub.md").write_text(copy_file([("Headline", " ")], [("Headline", "x")]), encoding="utf-8")
    with pytest.raises(SystemExit, match="empty en text"):
        loader.rows_of(copy_dir)


def test_the_real_copy_files_are_all_classified_and_nothing_held_back_is_in_the_rows():
    rows, held = loader.rows_of(loader.COPY_DIR)
    published = {r["key"] for r in rows}
    assert held > 0 and len(rows) > 0
    for full in rules.COPY_HELD_BACK_KEYS:
        assert full not in published, full
    stems = {k.split(".", 1)[0] for k in published}
    assert stems <= set(rules.COPY_PUBLISHED_STEMS) and not stems & set(rules.COPY_HELD_BACK_STEMS)
    nested = product_text.nested_all(loader.COPY_DIR)
    assert set(nested) <= set(rules.COPY_PUBLISHED_STEMS) | set(rules.COPY_HELD_BACK_STEMS)           # a new copy file is a decision, not a default
    total = sum(len(v["en"]) + len(v["ja"]) for v in nested.values())
    assert len(rows) + held == total                                                                  # every row is published or held back, none is lost


def test_the_dry_run_rehearses_in_a_transaction_that_rolls_back_and_the_apply_commits_and_reads_the_committed_table_back(pub, copy_dir, monkeypatch, capsys):
    args = ["--run-id", "r1", "--copy-dir", str(copy_dir)]
    assert loader.main(args) == 0
    (script,) = pub.writes()
    assert script.startswith("BEGIN;") and script.rstrip().endswith("ROLLBACK;") and NL + "COMMIT;" not in script.replace("ON COMMIT DROP;", "")
    assert "dry run: nothing was written" in capsys.readouterr().out
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db2 = Db()
    monkeypatch.setattr(apply_pub, "psql", db2)
    assert loader.main(args + ["--apply"]) == 0
    first, second = db2.writes()
    assert first.rstrip().endswith("ROLLBACK;") and second.rstrip().endswith("COMMIT;")
    assert "8 product copy rows from the copy files (4 rows held back)" in capsys.readouterr().out
    assert len(db2.stored) == 12                                                    # the 8 rows of the files and the 4 reserved rows of the copy order
    assert {(r["key"], r["lang"]): r["text"] for r in db2.stored if r["key"].startswith("_copy.")} == {("_copy.order", "en"): "7", ("_copy.order", "ja"): "7", ("_copy.commit", "en"): "a" * 40, ("_copy.commit", "ja"): "a" * 40}


def test_a_text_with_a_backslash_goes_through_the_copy_block_unharmed(pub, copy_dir, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    assert loader.main(["--run-id", "r1", "--copy-dir", str(copy_dir), "--apply"]) == 0
    assert {(r["key"], r["lang"]): r["text"] for r in pub.stored}[("pub.Back, slash", "en")] == "a b" + chr(92) + "c"


@pytest.mark.parametrize("fault", [{("pub.Headline", "en"): "Hello"}, {("mixed.Fine", "ja"): "changed"}])
def test_a_stored_text_that_differs_stops_the_rehearsal_and_nothing_is_committed(pub, copy_dir, monkeypatch, fault):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(tamper=fault)
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match="rehearsal read back something other than the files"):
        loader.main(["--run-id", "r1", "--copy-dir", str(copy_dir), "--apply"])
    assert len(db.writes()) == 1                                                    # only the rolled-back rehearsal was sent


def test_a_committed_row_that_differs_stops_with_the_message_to_roll_back(pub, copy_dir, monkeypatch):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")

    class Late(Db):
        def __call__(self, name, sql=None, data=None, single_transaction=False, params=None):
            if sql is not None and sql.startswith("SELECT 'stored'"):
                self.tamper = {("pub.Headline", "ja"): "changed after the commit"}
            return super().__call__(name, sql, data, single_transaction, params)

    monkeypatch.setattr(apply_pub, "psql", Late())
    with pytest.raises(SystemExit, match="COMMITTED, but what was read back differs"):
        loader.main(["--run-id", "r1", "--copy-dir", str(copy_dir), "--apply"])


@pytest.mark.parametrize("kwargs, message", [({"build": False}, "load the build record first"), ({"have": [("pub.Gone", "en")]}, "that the files do not give")])
def test_a_missing_build_record_or_a_stray_row_stops_before_any_write(copy_dir, monkeypatch, kwargs, message):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    db = Db(**kwargs)
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match=message):
        loader.main(["--run-id", "r1", "--copy-dir", str(copy_dir), "--apply"])
    assert not db.writes()


def test_writing_modes_need_the_opt_in_the_container_and_a_strict_run_id(copy_dir, monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.delenv("ALLOW_DB_WRITE", raising=False)
    monkeypatch.setattr(apply_pub, "psql", lambda *a, **k: pytest.fail("the container was reached"))
    args = ["--run-id", "r1", "--copy-dir", str(copy_dir)]
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="ALLOW_DB_WRITE"):
            loader.main(args + [mode])
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    for container in ("pgdt-db", "frozen_baseline", "other"):
        monkeypatch.setenv("DT_PUB_CONTAINER", container)
        with pytest.raises(SystemExit, match="refusing container"):
            loader.main(args + ["--apply"])
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    for run in ("", "r1'; --", "a" * 65):
        with pytest.raises(SystemExit, match="refusing run id"):
            loader.main(["--run-id", run, "--copy-dir", str(copy_dir)])


def test_the_rollback_removes_only_the_runs_rows(pub, monkeypatch, capsys):
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    assert loader.main(["--run-id", "r1", "--rollback"]) == 0
    (script,) = pub.writes()
    assert "DELETE FROM pub.product_copy WHERE run_id = 'r1'" in script and script.rstrip().endswith("COMMIT;")


def test_publishing_a_held_back_row_takes_a_change_to_disclosure_rules_and_never_just_a_file_edit(copy_dir, monkeypatch):
    """The lists in dt/core/disclosure_rules.py are the only gate. Editing, adding or renaming the copy files cannot publish a held-back row: a held-back row stays out, a renamed one stops
    the load, a new one in a held-back file stays out; only taking the row off the list lets it out."""
    published = {r["key"] for r in loader.rows_of(copy_dir)[0]}
    assert "mixed.Basis marker" not in published and "hidden.Secret" not in published
    (copy_dir / "hidden.md").write_text(copy_file([("Secret", "internal words"), ("Another", "more")], [("Secret", "x"), ("Another", "y")]), encoding="utf-8")           # a new row in a held-back file
    assert not {r["key"] for r in loader.rows_of(copy_dir)[0]} & {"hidden.Secret", "hidden.Another"}
    (copy_dir / "mixed.md").write_text(copy_file([("Fine", "ok"), ("Basis marker, renamed", "basis words"), ("Load failed", "could not load")],
                                                 [("Fine", "y"), ("Basis marker, renamed", "z"), ("Load failed", "w")]), encoding="utf-8")                  # the held-back row renamed
    with pytest.raises(SystemExit, match="no copy file has that row"):
        loader.rows_of(copy_dir)
    (copy_dir / "mixed.md").write_text(copy_file([("Fine", "ok"), ("Basis marker", "basis words"), ("Load failed", "could not load")],
                                                 [("Fine", "y"), ("Basis marker", "z"), ("Load failed", "w")]), encoding="utf-8")
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ())
    monkeypatch.setattr(rules, "COPY_CONFIRMED_KEYS", ("mixed.Load failed", "mixed.Basis marker"))                 # only a change to the lists lets the row out
    assert "mixed.Basis marker" in {r["key"] for r in loader.rows_of(copy_dir)[0]}


def test_a_published_row_whose_text_calls_the_site_an_internal_preview_stops_the_load_in_either_language(tmp_path, monkeypatch):
    ja_preview = "".join(chr(c) for c in (0x5185, 0x90e8, 0x30d7, 0x30ec, 0x30d3, 0x30e5, 0x30fc))
    for en, ja in (("This is an Internal Preview of the estimate", "x"), ("fine", ja_preview + "x")):
        (tmp_path / "pub.md").write_text(copy_file([("Note", en)], [("Note", ja)]), encoding="utf-8")
        monkeypatch.setattr(rules, "COPY_PUBLISHED_STEMS", ("pub",))
        monkeypatch.setattr(rules, "COPY_HELD_BACK_STEMS", ())
        monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ())
        monkeypatch.setattr(rules, "COPY_CONFIRMED_KEYS", ())
        with pytest.raises(SystemExit, match="internal preview"):
            loader.rows_of(tmp_path)
    (tmp_path / "pub.md").write_text(copy_file([("Note", "an internal preview"), ("Fine", "ok")], [("Note", "x"), ("Fine", "y")]), encoding="utf-8")
    monkeypatch.setattr(rules, "COPY_HELD_BACK_KEYS", ("pub.Note",))                  # held back by name, the row no longer stops the load
    rows, held = loader.rows_of(tmp_path)
    assert [r["key"] for r in rows] == ["pub.Fine", "pub.Fine"] and held == 2


def test_a_held_key_is_held_in_its_singular_form_too_and_a_confirmed_key_confirms_it():
    rules = loader.rules
    assert rules.copy_class("grid-web", "Ranking, left out, internal") == "held" and rules.copy_class("grid-web", "Ranking, left out, internal_one") == "held"
    assert rules.copy_class("grid-web", "Ranking, left out_one") == "published"                    # a different row; only the base name decides
    assert rules.copy_unconfirmed_risk("headroom", "Headroom, side, load_one") is False and rules.copy_unconfirmed_risk("headroom", "Headroom, side, load") is False
    assert rules.copy_unconfirmed_risk("headroom", "Unlisted load note_one") is True


def test_the_counts_of_the_real_files_are_pinned():
    """1844 rows published and 213 held back. Changed on 2026-12-22, when the headroom page's inspector gained its What-if tab, its label in workbench and forty-four rows of the tab in headroom, in each language (#1440) (it was 1754). Before that, on 2026-12-15, when the sources table's long terms cells gained their more and less control, two rows in each language in shell (#217) (it was 1750). Before that, also on 2026-12-15, when the phone's time row gained its previous-day and next-day buttons, two rows in each language in workbench-controls (#314) (it was 1746). Before that, also on 2026-12-15, when the data console copy dropped the run history's five EN-only failure lines, which no page shows (#371) (it was 218 held back). Before that, on 2026-12-04, when the sign-in page gained its sentence for an identity provider that does not answer, one row in each language in account (it was 1744). Before that, on 2026-11-27, when the freshness producer came to name a year with no record in words instead of FYNone, three measured rows in each language in workbench (no loaded year, no published year, neither; backlog row 30) (it was 1738). Before that, also on 2026-11-27, when Monitoring gained the Japanese words of the check results' producer text (the freshness producer's measured text and five outcome sentences, the restore check's eight step texts), fourteen rows in each language in workbench (#352, backlog 30) (it was 1710). Before that, on 2026-11-26, when the net-flow page's details panel came to hold the selection only (no tabs; a properties table, the context and a third line in its empty state), four rows in each language added to workbench-controls and one removed from it, and the Profile tab's label removed from workbench, a net gain of two rows in each language (#349, slice 3) (it was 1706). Before that, also on 2026-11-26, when the time dock gained its derived views (the heat map, the duration curve and the daily profile, each with its caption and info text), six rows in each language in workbench-controls (#349, slice 2) (it was 1694). Before that, on 2026-11-25, when the data console's back link, which serve_demo.py no longer shows (Zetrach-Solution/power-grid-dt-history#1838), was removed from shell, one row in each language (it was 1696). Before that, on 2026-11-24, when the Data page's phone list gained its note for a ZIP file, one row in each language in workbench (#351, slice 1) (it was 1694). Before that, on 2026-11-24, when the Data page gained its table's rows: the count, the search, the four groups and their lines, the columns, the format switch, the grain, period and area words, the download buttons and their name, the CSV packaging note, the search's result lines and the two failure lines, thirty-four rows in each language in workbench (#351, slice 1) (it was 1626). Before that, on 2026-11-24, when the Data page's datasets gained their titles and one-line summaries, ten rows in each language in workbench (#351) (it was 1606). Before that, on 2026-11-24, when the net-flow time dock's copy replaced the panel rows it retires in workbench-controls, four EN rows and five JA rows fewer, one of them the new EN-only singular "Time dock, substations_one" (#349) (it was 1615). Before that, on 2026-11-24, when the net-flow page's old mark control was removed in favour of Screening, ten EN rows and nine JA rows (#350) (it was 1634). Before that, on 2026-11-23, when the phone's search field gained a short placeholder, one row in each language (the walk of 18443, #337) (it was 1632). Before that, on 2026-11-21, when the nearby count line gained a form with its denominator for when rows show above it, one row in each language and one EN singular (the Validator on Zetrach-Solution/power-grid-dt-history#1682) (it was 1629). Before that, on 2026-11-20, when the map legend's closed chip gained its two layer names, two rows in each language (the Designer's note, Zetrach-Solution/power-grid-dt-history#1643) (it was 1625). Before that, on 2026-11-20, when the headroom card's capacity block gained its source line, one row in each language (the Lead's order of 2026-11-20) (it was 1623). Before that, on 2026-11-19, when the rows the laptop frame and the time card no longer read were removed: seven opening rows in grid-web, the year strip's scope rows, the band chart caption, the year chart hint, the three map chips and the finding strip's four sentences in workbench-controls, and the key figures' hour in workbench, twenty rows in each language (Zetrach-Solution/power-grid-dt-history#1614, Zetrach-Solution/power-grid-dt-history#1622) (it was 1663). Before that, on 2026-11-19, when the time card's opening-hour button gained its accessible name, one row in each language (the Lead's ruling of 2026-11-19, Zetrach-Solution/power-grid-dt-history#1618) (it was 1661). Before that, on 2026-11-19, when the station Profile gained the label and hour line of its lowest net flow of the year, two rows in each language (slice C, Zetrach-Solution/power-grid-dt-history#1595) (it was 1657). Before that, on 2026-11-19, when the status bar's count line and screening line, which the laptop frame's status bar no longer draws, were removed from workbench, two rows in each language (Zetrach-Solution/power-grid-dt-history#1600) (it was 1661). Before that, on 2026-11-19, when the laptop frame gained its empty strip's hint and name, not-counted mark and its info button, short reason words, map credit, info-button names and their status bar text, short Profile heads and below-zero bar label in workbench, and the headroom page's strip cells, area bar label and Headroom tab heads in headroom, twenty-five rows in each language and three EN singulars (Zetrach-Solution/power-grid-dt-history#1589) (it was 1608). Before that, on 2026-11-19, when the station grid gained the two lines an order by headroom carries, its key line and its count line with an all-have-a-value form, three rows in each language and two EN singulars (decision 0044 point 4) (it was 1600). Before that, on 2026-11-18, when the Method page gained the heading of its map colours section, one row in each language (the Designer's legend-compaction ruling) (it was 1598). Before that, on 2026-11-18, when the legend gained one collapsed row over its two not-drawn notes, one row in each language and one EN singular (Zetrach-Solution/power-grid-dt-history#1567) (it was 1595). Before that, on 2026-11-18, when the rail gained Monitoring's short label and the screen gained the forms of a later condition, the mid-line side names and the no-values tag, eight rows in each language (Zetrach-Solution/power-grid-dt-history#1542, Zetrach-Solution/power-grid-dt-history#1551) (it was 1579). Before that, on 2026-11-17, when the time window retired the range's rows: the range, Range mean and range time-mode rows, the map chip's range row and the disabled-slider row in workbench-controls, and "Net flow mark, range off" in workbench, eleven rows in each language (#320) (it was 1601). Before that, on 2026-11-17, when "Documentation, tab, validation" was retired because the Validation tab moved to Monitoring (one row in each language) (#318) (it was 1603). Before that, on 2026-11-17, when the screen's condition line gained the row that closes it as a sentence, one row in each language (Zetrach-Solution/power-grid-dt-history#1545) (it was 1601). Before that, on 2026-11-17, when the Monitoring entry's How to read view gained its two block headings and the definition of a current source, the phone bar gained its More item, and the screen's headroom condition gained a condition-only form of its statistic, five rows in each language (#318, Zetrach-Solution/power-grid-dt-history#1542, Zetrach-Solution/power-grid-dt-history#1545) (it was 1591). Before that, on 2026-11-17, when the time control's window gained its label, reset, year chart hint, two handle names and three chart captions, eight rows in each language (#320) (it was 1575). Before that, on 2026-11-17, when the unused Layer menu label was retired and the status bar gained its short claim (one row each in each language), and the inspector's head related its count to the register (Zetrach-Solution/power-grid-dt-history#1506) (it was 1575). Before that, on 2026-11-17, when the screen control gained its rows (#317) (it was 1497). Before that, on 2026-11-17, when the inspector's one frame gained its rows (#319) (it was 1445). Before that, on 2026-11-17, when the Monitoring entry gained its rail label and its views' rows (#318) (it was 1355). Before that, on 2026-11-16 by the map's ten utility area labels (ten rows in each language) (it was 1335). Before that, on 2026-11-16, when the search list gained its place line and the top bar its info button name (it was 1331). Before that, on 2026-11-16, when the net flow legend gained its finer-near-zero line (it was 1329). Before that, on 2026-11-16, when the time mode gained each segment's name row and the range caption (it was 1321). Before that, on 2026-11-16, when the frame copy added the Day and Month time modes, their map chips, the KPI cells' map label and the inspector's two heads (it was 1307). Before that, on 2026-11-16 by the opening line's disclosure label (one row in each language) (it was 1305). Before that, on 2026-11-16 by the tablet's details panel button and the status bar's Show all link (three rows in each language) (it was 1299). Before that, on 2026-11-15 by the net-flow mark's range-off line (one row in each language) (it was 1297). Before that, on 2026-11-15 by the net-flow mark, a member-set value in place of a bottom-n selection (nine rows in each language and one EN singular) (it was 1278). Before that, on 2026-11-14 by the size mark's filter and set label, the details panel's close and sheet names and the rail's labels (Zetrach-Solution/power-grid-dt-history#799 item 21) (it was 1254). Before that, on 2026-11-14 by the Layer menu label and the slow-start line (Zetrach-Solution/power-grid-dt-history#799 item 21) (it was 1248). Before that, on 2026-11-14 by the station panel's rows (Zetrach-Solution/power-grid-dt-history#799 item 22) (it was 1237). Before that, on 2026-11-14 by the Sources and terms tab's link to the third-party notices (one row in each language) (it was 1235). Before that, on 2026-11-14 by the map's borders credit, beside the basemap's (one row in each language) (it was 1233). Before that, on 2026-11-13 by keying the card's not-counted rows to the served codes: compared-with-measurements goes and no-own-series becomes series-shared (one row in each language) (it was 1235). Before that, on 2026-11-13 by the shell slots' empty states (fourteen rows in each language) (it was 1207). Before that, on 2026-11-13 by the shell frame's own labels and lines, with the scope bar's line naming what each scope's figures are (thirty-four rows in each language and one EN singular) (it was 1138). Before that, on 2026-11-13 by overview C's sentence and two cards, and the data-file list (50 rows) (it was 1088). Before that, on 2026-11-13 by retiring the station floor's rows (ten rows) (it was 1098). Before that, on 2026-11-12 by the time cursor's keys hint (two rows) (it was 1096). Before that, on 2026-11-11: the legend gains the outline ring of substations shown from the list (Zetrach-Solution/power-grid-dt-history#799 item 15). (it was 1092). Before that, on 2026-11-11: the export panel gains the series-limit sentence for an area over the hourly file's limit (Zetrach-Solution/power-grid-dt-history#1331). (it was 1090). Before that, on 2026-11-11: the substation export gains its panel rows and its file's header rows (Zetrach-Solution/power-grid-dt-history#799 item 17, Zetrach-Solution/power-grid-dt-history#1190). (it was 1041). Before that, on 2026-11-11: the series gain their in-text names for the year strip's scope line, and the search list gains its not-on-the-map tag (Designer's walk, Zetrach-Solution/power-grid-dt-history#799). (it was 1033). Before that, on 2026-11-11: the place-name layer gains its credit, its English-interface note and the extended tile-source note (Zetrach-Solution/power-grid-dt-history#1307, Zetrach-Solution/power-grid-dt-history#799 item 20). (it was 1030). Before that, on 2026-11-11: the collapsed legend gains a short row for the day's-average mark and the phone chip's three rows go (#308); the Overview register link goes with the chip groups (#306). (it was 1036). Before that, on 2026-11-11: the no-service-area note and card line replace the point rows, and the year strip gains its three scope rows (#305, #307). (it was 1032). Before that, on 2026-11-11: "Data, tab, stations" is removed in each language, because Data's register tab reads "Shell, navigation, register" as the Modules rules say (it was 1034). Before that, on 2026-11-11: the station grid, thirty-three rows in each language in workbench-controls, and the Data entry's Substations tab, one row in each language in workbench, are published (it was 966). Before that, on 2026-11-11: the Sources and terms tab's heading and scope line, two rows in each language, are published in workbench (it was 962). Before that, on 2026-11-10: the accuracy panel by area, with the Validation tab's label, its figures as labelled values and the singulars of its count-only, small-count and range lines in EN, and the headroom panel's municipality heading, are published; workbench gains thirty-three rows in EN and thirty in JA, headroom one in each language (it was 897). Before that, on 2026-11-10: the size mark, eleven rows in each language in headroom and its two counts' singular in EN, is published (it was 873). Before that, on 2026-11-10: the map file's scope line and its all-areas word, two rows in each language and the scope line's singular in EN, are published in headroom (it was 868). Before that, on 2026-11-10: the headroom map's docked list, five rows in each language in workbench-controls (compare selected, too few, clear, the load-side count and the discharging-side button), is published (it was 858). Before that, on 2026-11-10: the one-line footer and its method link, two rows in each language, are published in workbench (it was 854). Before that, on 2026-11-09: the headroom redesign's opening view and day chart, seven rows in each language in workbench-controls (the day control and its opening-day note, the compact key's ramp title and two no-value lines, and the strip's two first lines) and the headroom map's empty panel, one in each language in headroom, are published (it was 838). Before that, on 2026-11-08: the member series export, eight rows in each language for the file (title, columns, sign, empty hours, model estimate, counts, left out and terms) in workbench and nine for its buttons and states in workbench-controls, is published (it was 804). Before that, the same day: the method page's trust section, six rows in each language in the Validator's words, is published in workbench (it was 792). Before that, the same day: the method page's inputs, criteria lists, freshness and PDF rows, twenty-one in each language, are published in workbench (it was 750). Before that, on 2026-11-07: the method page's contact heading and row are removed in each language until a contact route exists (it was 754). Before that, the same day: the method page's rows for sections 2, 4, 6 and 10, twelve in each language with the Validator's share-of-hours sentence, are published in workbench (it was 730). Before that, the same day: the headroom legend chip names its side, one row becoming two in each language, and "Finding, range" and "Finding, range, hour mode" are removed in each language, since the strip writes the range once and the by-area note says why no share is shown (it was 732). Before that, the same day: the legend marks and the finding strip, twelve rows in each language, are published in workbench-controls, and "Navigation, investment analysis", unread since Zetrach-Solution/power-grid-dt-history#1159, is removed in each language (it was 710). Before that, the same day: the navigation rows Zetrach-Solution/power-grid-dt-history#1159 stopped using, fifteen in workbench and one in headroom, are removed in each language, and the Overview's register link and the range-mean note, one row each in each language, are published in workbench and workbench-controls (it was 738). Before that, on 2026-11-06: navigation by task, eight rows in each language (four entries, three tabs and the validation-pending line), is published in workbench (it was 722). Before that, the same day: the time mode's eight rows, in each language, are published in workbench-controls, and "Range, map note" is retired because the map chip carries it (it was 708). Before that, the same day: the duration curve's axis caption, one row in each language, is published in workbench-controls (it was 706). Before that, on 2026-11-05: the Overview's headroom card, one row in each language, is published in workbench (it was 704). Before that, the same day: "No value, load, level from capacity", whose wording now says "equipment capacity", is published in each language (it was 702 and 220). Before that, the same day: the load map's count line and its five reason lines, in each language (the count line also in the singular in EN), are published in headroom (it was 689). Before that, on 2026-11-04: the net-flow map's legend title, play, pause and search no-result rows, four in each language, are published in workbench-controls (it was 681). Before that, the same day: the internal rows with {run}, "Headroom, caveat" and "Download, file note", are held back, and "Headroom, caveat, member" is published (it was 683 and 218). Before that, on the files of 2026-10-29 (the service-areas map note, the legend's day's-average highlight label, the short opening line, the range placeholder the card's details label and the member About text, one row each in each language, and the four reason rows of decision 0038, in each language, the headroom map's layer and value rows, three in each language, and the long-feeder chip, one in each language), after the Validator's copy-list ruling (the Lead asks for the counts in the PR body and a test on them). A new row or file in
    docs/product/copy changes them on purpose: the PM's change then shows here, and the Validator sees it with the lists."""
    rows, held = loader.rows_of(loader.COPY_DIR)
    assert (len(rows), held) == (1856, 213)


def test_loading_or_rolling_back_copy_in_a_sealed_run_is_refused_before_anything_is_read_or_written(monkeypatch):
    seen = []

    def psql(name, sql=None, data=None, single_transaction=False, params=None):
        sql = sql if params is None else bind(sql, params)                  # as apply_pub.psql binds
        seen.append(sql)
        assert sql and "run_sealed" in sql, sql
        return "1" + chr(10)
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    monkeypatch.delenv("DT_PUB_CONTAINER", raising=False)
    monkeypatch.setattr(apply_pub, "psql", psql)
    for mode in ("--apply", "--rollback"):
        with pytest.raises(SystemExit, match="is sealed: it is the run the API serves"):
            loader.main(["--run-id", "r1", mode])
    assert len(seen) == 2


RESERVED = [(f"{rules.COPY_META_STEM}.{row}", lang) for row in rules.COPY_META_ROWS for lang in ("en", "ja")]


def test_the_expected_rows_are_the_files_rows_and_exactly_the_four_reserved_ones_in_the_order_the_stored_read_uses(copy_dir):
    """The one source of the expected set (a check of a stored table calls this): the Validator's condition on the copy-order rows, 2026-11-19."""
    rows, files, held, order, commit = loader.expected_rows(copy_dir)
    assert len(rows) == len(files) + 4 and (order, commit) == (7, "a" * 40) and held == 4
    assert sorted(set((r["key"], r["lang"]) for r in rows) - set((r["key"], r["lang"]) for r in files)) == sorted(RESERVED)
    assert [(r["key"].encode("utf-8"), r["lang"]) for r in rows] == sorted((r["key"].encode("utf-8"), r["lang"]) for r in rows)
    assert {(r["key"], r["lang"]): r["text"] for r in rows if r["key"].startswith(rules.COPY_META_STEM)} == {
        (f"{rules.COPY_META_STEM}.order", "en"): "7", (f"{rules.COPY_META_STEM}.order", "ja"): "7",
        (f"{rules.COPY_META_STEM}.commit", "en"): "a" * 40, (f"{rules.COPY_META_STEM}.commit", "ja"): "a" * 40}


def test_the_stray_guard_accepts_exactly_the_four_reserved_keys_and_nothing_else(copy_dir):
    rows, _, _, _, _ = loader.expected_rows(copy_dir)
    have = [(r["key"], r["lang"]) for r in rows]
    assert loader.stray_of(have, rows) == []                                              # a run that already holds the files' rows and the four: not refused
    assert loader.stray_of(have + [(f"{rules.COPY_META_STEM}.extra", "en")], rows) == [(f"{rules.COPY_META_STEM}.extra", "en")]       # a fifth reserved-looking row is a stray
    assert loader.stray_of(have + [(f"{rules.COPY_META_STEM}.order", "fr")], rows) == [(f"{rules.COPY_META_STEM}.order", "fr")]      # so is a reserved key in another language
    assert loader.stray_of(have + [("pub.Gone", "en")], rows) == [("pub.Gone", "en")]
    assert loader.stray_of([h for h in have if h != RESERVED[0]], rows) == []             # a missing reserved row is not a stray: the comparison of the stored rows reports it


def test_a_stored_table_with_a_fifth_stray_row_or_one_of_the_four_missing_differs_from_the_expected_rows(copy_dir):
    rows, _, _, _, _ = loader.expected_rows(copy_dir)
    stored = {(r["key"], r["lang"]): r["text"] for r in rows}
    assert loader.problems(rows, stored) == []
    assert loader.problems(rows, {**stored, (f"{rules.COPY_META_STEM}.extra", "en"): "x"}) == [f"stored but not in the files: {rules.COPY_META_STEM}.extra (en)"]
    gone = dict(stored)
    del gone[RESERVED[1]]
    assert loader.problems(rows, gone) == [f"not stored: {RESERVED[1][0]} ({RESERVED[1][1]})"]
    assert loader.problems(rows, {**stored, RESERVED[0]: "other"}) == [f"differs: {RESERVED[0][0]} ({RESERVED[0][1]})"]


def test_a_load_into_a_run_that_already_holds_the_four_reserved_rows_is_not_refused_and_a_real_stray_still_is(copy_dir, monkeypatch):
    monkeypatch.setenv("DT_PUB_CONTAINER", "pgdt_pub_rehearsal")
    monkeypatch.setenv("ALLOW_DB_WRITE", "1")
    rows, _, _, _, _ = loader.expected_rows(copy_dir)
    have = [(r["key"], r["lang"]) for r in rows]
    db = Db(have=have)
    monkeypatch.setattr(apply_pub, "psql", db)
    assert loader.main(["--run-id", "r1", "--copy-dir", str(copy_dir)]) == 0              # the dry run goes through
    db = Db(have=have + [(f"{rules.COPY_META_STEM}.extra", "en")])
    monkeypatch.setattr(apply_pub, "psql", db)
    with pytest.raises(SystemExit, match="that the files do not give"):
        loader.main(["--run-id", "r1", "--copy-dir", str(copy_dir)])

