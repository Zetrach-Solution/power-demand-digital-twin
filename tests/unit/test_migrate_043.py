"""migrate_043 (public_data.fit_area_pv): what needs no database. The SQL itself is applied on a throwaway database in an Operator-approved rehearsal."""
import pathlib
import re

REPO = pathlib.Path(__file__).resolve().parents[2]

SQL = (REPO / "db" / "migrate_043_fit_area_pv.sql").read_text(encoding="utf-8")
CODE = re.sub(r"--[^\n]*", "", SQL)
COLUMNS = ("snapshot_end", "table_code", "area_label_ja", "prefecture_ja", "is_total", "measure", "quantity", "size_band", "of_which", "value",
           "source_file", "source_sha256", "load_batch_id")                                    # the loader's COLUMNS_SQL (data-engineer/fit-area-tables at 326725af)
SIX = ("lt10kw_with_onsite_generation", "ge10kw_lt50kw", "ge50kw_lt500kw", "ge500kw_lt1000kw", "ge1000kw_lt2000kw", "ge2000kw")


def test_it_only_creates_and_grants_nothing():
    assert not re.search(r"\b(GRANT|UPDATE|DELETE|DROP|ALTER)\b", CODE)
    assert "REVOKE ALL ON public_data.fit_area_pv FROM PUBLIC" in SQL


def test_the_columns_are_the_loaders_in_its_order_and_the_key_is_the_one_agreed():
    body = SQL[SQL.index("CREATE TABLE IF NOT EXISTS public_data.fit_area_pv"):SQL.index("COMMENT ON TABLE")]
    found = re.findall(r"^  ([a-z_0-9]+)\s+(?:date|text|boolean|double precision|bigint|timestamptz)", body, re.M)
    assert tuple(found[:len(COLUMNS)]) == COLUMNS and found[len(COLUMNS):] == ["loaded_at"]
    assert "PRIMARY KEY (snapshot_end, table_code, area_label_ja, measure, quantity, size_band)" in body
    assert "prefecture_ja" not in body[body.index("PRIMARY KEY"):body.index("PRIMARY KEY") + 120]      # outside the key


def test_the_of_which_flag_is_bound_to_the_six_bands():
    body = SQL[SQL.index("CONSTRAINT fit_area_pv_of_which_is_the_band"):SQL.index("COMMENT ON TABLE")]
    assert all(f"'{b}'" in body for b in SIX) and "of_which = (size_band IN" in body


def test_provenance_is_not_null_and_the_hash_is_64_lowercase_hex_and_a_value_is_not_negative():
    assert "source_sha256  text    NOT NULL CHECK (source_sha256 ~ '^[0-9a-f]{64}$')" in SQL
    assert re.search(r"source_file\s+text\s+NOT NULL", SQL) and re.search(r"load_batch_id\s+bigint\s+NOT NULL", SQL)
    assert "CHECK (value >= 0)" in SQL and "prefecture_ja  text    NOT NULL CHECK (btrim(prefecture_ja) <> '')" in SQL


def test_it_is_a_reference_table_with_a_public_catalogue_row_and_no_foreign_key_and_no_index():
    row = SQL[SQL.index("INSERT INTO metadata.table_catalog"):SQL.index("ON CONFLICT")]
    assert "'public', 'platform', 'reference'" in row and "evaluation_only" not in SQL
    assert "REFERENCES" not in CODE and "CREATE INDEX" not in CODE


def test_no_non_ascii_character_in_the_file():
    assert not [c for c in SQL if ord(c) > 127]
