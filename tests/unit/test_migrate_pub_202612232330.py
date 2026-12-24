"""db/pub/migrate_pub_202612232330_build_info_build.sql: the publication build inserts the run's build record, metadata.build_info (epic #1395). Read as
text; nothing runs against a database.

What is held here: the version is the newest of both databases; the file refuses any database but pgdt_pub, one without the table or the headroom's
grants; it grants INSERT alone on the record (no UPDATE, no DELETE) and adds no trigger (the seal function refuses an insert into an unrecorded run, which
is every record); the role's comment names the version; the closing assertions read back the role's exact holdings in grants.yml and the twenty seal
triggers; the reversal is written."""

import pathlib
import re
import sys

import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
PUB = REPO / "db" / "pub"
sys.path.insert(0, str(PUB))
sys.path.insert(0, str(REPO / "db" / "flyway"))
sys.path.insert(0, str(REPO / "tests" / "unit"))
import apply_pub  # noqa: E402
import migrate  # noqa: E402
from pub_build_role import before_area_price  # noqa: E402

FILE = PUB / "migrate_pub_202612232330_build_info_build.sql"
SQL = FILE.read_text(encoding="utf-8")
CODE = "\n".join(re.sub(r"--.*$", "", line) for line in SQL.splitlines())
FLAT = " ".join(CODE.split())


def test_the_version_is_the_newest_of_both_databases_and_flyway_takes_it():
    # a later migration's pull request bounds this to the versions below its own: pub_202612241500 (#1914) came after it
    assert apply_pub.version_of(FILE) == "pub_202612232330" == [v for v in (apply_pub.version_of(p) for p in apply_pub.files()) if v < "pub_202612241500"][-1]
    versions = [int(v) for p in REPO.joinpath("db").rglob("migrate_*.sql") for v in re.findall(r"(?<!\d)(2026\d{8})(?!\d)", p.name)]
    assert versions.count(202612232330) == 1 and max(v for v in versions if v < 202612232330) == 202612232200   # migrate_202612232200, the newest on main when written
    above = [p.name for p in migrate.files_above_baseline("pub")]
    assert above[above.index(FILE.name) + 1] == "migrate_pub_202612241500_series_fiscal_year_length.sql" and migrate.TARGETS["pub"]["pattern"].match(FILE.name)


def test_it_runs_only_in_pgdt_pub_after_the_headroom_grants_without_transaction_control():
    first = CODE.index("DO $$")
    assert CODE[:first].strip() == "" and "current_database() <> 'pgdt_pub'" in CODE[first:first + 300]
    assert "IF to_regclass('metadata.build_info') IS NULL THEN" in FLAT and "has_table_privilege('pub_build_w', 'pub.station_headroom', 'INSERT')" in FLAT
    assert not re.search(r"(?im)^ *(BEGIN|COMMIT|ROLLBACK)\s*;", CODE) and not re.search(r"(?i)WITH +PASSWORD|ENCRYPTED +PASSWORD|PASSWORD +'", CODE)


def test_it_grants_insert_alone_and_adds_no_trigger():
    assert re.findall(r"(?m)^GRANT .*$", CODE) == ["GRANT INSERT ON metadata.build_info TO pub_build_w;"]
    assert not re.search(r"(?m)^\s*(CREATE|REVOKE|ALTER|DROP)\b", CODE) and "DELETE ON" not in FLAT and "UPDATE ON" not in FLAT
    assert "TRIGGER" not in CODE.split("RESET ROLE;")[0]
    assert FLAT.index("SET ROLE pub_owner;") < FLAT.index("GRANT") < FLAT.index("RESET ROLE;")
    assert "COMMENT ON ROLE pub_build_w IS" in FLAT and "SELECT and INSERT on metadata.build_definition and metadata.build_info." in FLAT and "202612232330.'" in FLAT
    role = yaml.safe_load((PUB / "grants.yml").read_text(encoding="utf-8"))["roles"]["pub_build_w"]
    assert "metadata.build_info" in role["insert"] and "metadata.build_info" in role["select"]
    assert "metadata.build_info" not in role["delete"] and "metadata.build_info" not in role["update"]


def test_the_closing_assertions_read_the_roles_exact_holdings_in_grants_yml_and_twenty_triggers_and_the_reversal_is_written():
    tail = FLAT[FLAT.index("RESET ROLE;"):]
    role = before_area_price()                                                   # grants.yml without migrate_pub_202612242301 (#2082)
    held ={(t, p.upper()) for p in ("select", "insert", "delete", "update") for t in role[p]}
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([A-Z]+)'\)", tail[tail.index("NOT IN"):])) == held
    updated = tail[:tail.index("may not update a column")]
    assert set(re.findall(r"\('([a-z_]+\.[a-z_]+)', '([a-z_0-9]+)'\)", updated)) == {(t, c) for t, cs in role["update"].items() for c in cs}
    triggered = re.search(r"unnest\(ARRAY\[([^\]]*)\]\) t WHERE NOT EXISTS \(SELECT 1 FROM pg_trigger", tail)[1]
    assert len(re.findall(r"'[a-z_.]+'", triggered)) == 20 and "'metadata.build_info'" not in triggered and "tgenabled = 'O'" in tail
    never = re.search(r"unnest\(ARRAY\[([^\]]*)\]\) t, unnest\(ARRAY\['UPDATE', 'DELETE'\]\) p", tail)[1]
    assert "'metadata.build_info'" in never and "t IN ('metadata.build_definition', 'metadata.build_info') AND has_any_column_privilege" in tail
    reversal = " ".join(x.removeprefix("--").strip() for x in SQL[SQL.index("-- Reversal"):].split("\n\n", 1)[0].splitlines())
    assert "REVOKE INSERT ON metadata.build_info FROM pub_build_w;" in reversal and "COMMENT ON ROLE of migrate_pub_202612231301 again" in reversal


def test_the_committed_file_is_lf_and_ascii():
    assert b"\r" not in FILE.read_bytes() and SQL.isascii()
