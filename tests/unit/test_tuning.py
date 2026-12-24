"""db/tuning.py: the ALTER SYSTEM statement binds its value. No database."""

import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "db"))
import tuning  # noqa: E402


def test_tuning_a_value_with_an_apostrophe_is_one_literal():
    assert tuning.alter_sql("work_mem", "6'4MB") == """ALTER SYSTEM SET "work_mem" = '6''4MB'"""
