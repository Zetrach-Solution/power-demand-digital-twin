"""The 2020 Population Census on the JIS half mesh (500 m), from e-Stat's statistical GIS, loaded through dlt: households, labour force and
commuting, and housing tenure and type.

Source: the regional mesh statistics of the 2020 Population Census (Statistics Bureau, Ministry of Internal Affairs and Communications), survey
date 2020-10-01, distributed by e-Stat's statistical GIS as one zip per table and first-level mesh. The government standard terms of use,
version 2.0 (https://www.e-stat.go.jp/terms-of-use), compatible with CC BY 4.0: no consent, no login, no API key; the source is credited with
ATTRIBUTION and the processing is stated.
  - T001141: population and households, the household items (households by size and family type).
  - T001144: migration, labour force status, and place of work or schooling.
  - T001194: households by the tenure of their dwelling and the type of building. It counts households, not dwellings.
The mesh is the JIS half mesh (level 4, 9-digit code) on JGD2011.

The second e-Stat mesh slice, on the first's helpers (dt/ingest/estat_econ_census_2021.py, #1219): the files, their layout, the suppression
and no-value marks, the fetch, the pinning, the long form, the dlt load and its checks are that module's, and its module docstring says
how each works. This module names what differs, as a Slice (POP): the tables, the folder data/estat/pop_census_2020/<table>/, the survey
year, the catalogue words, the English labels and the indicators the staging model pivots.

What lands, in public_data (one dlt resource per table, each replaced whole):
  estat_pop_census_2020_mesh500_households         T001141 in long form: one row per (mesh_code, indicator_code)
  estat_pop_census_2020_mesh500_labour_commuting   T001144 in long form, the same
  estat_pop_census_2020_mesh500_housing            T001194 in long form, the same
      columns: mesh_code (9 digits), survey_year (2020), indicator_code (e-Stat's column code, as published), value (null when suppressed),
      suppressed (true where the publisher suppressed the value: never imputed), and the provenance (source_id, the file's sha256, the batch)
  estat_pop_census_2020_indicator                  one row per indicator_code of the three tables: its column, the published Japanese
                                                   label, an English label and the unit
Processing, as the terms ask us to state it: the published wide rows are turned into one row per mesh and indicator; a suppressed cell is a
null value with the flag set; the mark for "no such value" is 0; the English label and the unit are ours, composed from the Japanese label
(label_en). The e-Stat bookkeeping columns are not kept.

Not here: any use of these tables by the estimate. dbt's stg_estat__census_2020_mesh500 pivots four household indicators into wide columns
(total households, single-person households, households in detached houses and in apartment buildings).
"""

import re
import unicodedata

from dt.ingest import estat_econ_census_2021 as estat

Refused = estat.Refused

# ---- the source ------------------------------------------------------------------------------------------------------------------------
EDITION = "2020"
SURVEY_YEAR = 2020
SURVEY_DATE = "2020-10-01"
PUBLISHER = "Statistics Bureau, Ministry of Internal Affairs and Communications, via e-Stat (statistical GIS)"
# The credit the source asks for, verbatim, as escapes so that no literal CJK character is in the code (the language rule). In English:
# 'Source: Statistics Bureau, MIC, "2020 Population Census", regional mesh statistics (e-Stat statistical GIS), processed by us'.
ATTRIBUTION = (
    "\u51fa\u5178\uff1a\u7dcf\u52d9\u7701\u7d71\u8a08\u5c40"
    "\u300c\u4ee4\u548c2\u5e74\u56fd\u52e2\u8abf\u67fb\u300d"
    "\u5730\u57df\u30e1\u30c3\u30b7\u30e5\u7d71\u8a08"
    "\uff08e-Stat \u7d71\u8a08\u5730\u7406\u60c5\u5831\u30b7\u30b9\u30c6\u30e0\uff09"
    "\u3092\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
)
RAW_DIR = ("estat", "pop_census_2020")  # under data/, untracked, pinned in data/MANIFEST.yaml

HOUSEHOLDS, LABOUR, HOUSING = "T001141", "T001144", "T001194"
STATS = {
    HOUSEHOLDS: {
        "table": "estat_pop_census_2020_mesh500_households",
        "source_id": "estat_t001141_2020",
        "dataset_name": "2020 Population Census, half mesh: households by size and family type",
    },
    LABOUR: {
        "table": "estat_pop_census_2020_mesh500_labour_commuting",
        "source_id": "estat_t001144_2020",
        "dataset_name": "2020 Population Census, half mesh: migration, labour force status, place of work or schooling",
    },
    HOUSING: {
        "table": "estat_pop_census_2020_mesh500_housing",
        "source_id": "estat_t001194_2020",
        "dataset_name": "2020 Population Census, half mesh: households by tenure of dwelling and type of building",
    },
}
LOOKUP = "estat_pop_census_2020_indicator"
PIPELINE = "estat_pop_census_2020"  # dlt's pipeline and schema name, as _dlt_version and _dlt_loads record them
# Written out, as STATS names them (a unit test holds the two equal): the module does nothing at import but define names.
DATA_TABLES = (
    "estat_pop_census_2020_mesh500_households",
    "estat_pop_census_2020_mesh500_labour_commuting",
    "estat_pop_census_2020_mesh500_housing",
)
TABLES = DATA_TABLES + (LOOKUP,)
STATS_OF = {DATA_TABLES[0]: HOUSEHOLDS, DATA_TABLES[1]: LABOUR, DATA_TABLES[2]: HOUSING}

# The four indicators stg_estat__census_2020_mesh500 pivots into columns: {column: (table, English label)}.
STAGED = {
    "total_households": (HOUSEHOLDS, "households, total"),
    "single_person_households": (HOUSEHOLDS, "single-person households"),
    "detached_house_households": (HOUSING, "households in detached houses"),
    "apartment_households": (HOUSING, "households in apartment buildings"),
}

# ---- the English labels ----------------------------------------------------------------------------------------------------------------
# label_en reads a published label as NFKC with every space removed, 'households count' read as 'households' and 'persons count' as
# 'persons'; then a trailing 'total', 'male' or 'female' is a qualifier of the term before it. The terms, as escapes (the language rule).
_COUNT_OF = (("\u4e16\u5e2f\u6570", "\u4e16\u5e2f"), ("\u8005\u6570", "\u8005"))
_QUALIFIERS = (("\u7dcf\u6570", "total"), ("\u7537", "male"), ("\u5973", "female"))
_HH = "\u4e16\u5e2f"  # households
_GENERAL_HH = "\u4e00\u822c\u4e16\u5e2f"  # general households
_PERSONS_TERMS = ("\u4eba\u53e3", "\u8005")  # population; persons
TERMS = {
    _HH: ("households", "households"),
    _GENERAL_HH: ("general households", "households"),
    "\u89aa\u65cf\u306e\u307f\u306e\u4e16\u5e2f": ("relatives-only households", "households"),
    "\u6838\u5bb6\u65cf\u4e16\u5e2f": ("nuclear family households", "households"),
    "\u592b\u5a66\u306e\u307f\u306e\u4e16\u5e2f": ("married-couple-only households", "households"),
    "\u592b\u5a66\u3068\u5b50\u4f9b\u304b\u3089\u6210\u308b\u4e16\u5e2f": (
        "households of a married couple with children",
        "households",
    ),
    "\u7537\u89aa\u3068\u5b50\u4f9b\u304b\u3089\u6210\u308b\u4e16\u5e2f": (
        "households of a father with children",
        "households",
    ),
    "\u5973\u89aa\u3068\u5b50\u4f9b\u304b\u3089\u6210\u308b\u4e16\u5e2f": (
        "households of a mother with children",
        "households",
    ),
    "\u5358\u72ec\u4e16\u5e2f": ("one-person households", "households"),
    "6\u6b73\u672a\u6e80\u4e16\u5e2f\u54e1\u306e\u3044\u308b\u4e00\u822c\u4e16\u5e2f": (
        "general households with a member under 6",
        "households",
    ),
    "65\u6b73\u4ee5\u4e0a\u4e16\u5e2f\u54e1\u306e\u3044\u308b\u4e00\u822c\u4e16\u5e2f": (
        "general households with a member aged 65 or over",
        "households",
    ),
    "\u9ad8\u9f62\u5358\u8eab\u4e16\u5e2f": ("elderly one-person households", "households"),
    "\u9ad8\u9f62\u592b\u5a66\u4e16\u5e2f": ("elderly couple households", "households"),
    "\u4e3b\u4e16\u5e2f": ("main households", "households"),
    "\u4f4f\u5b85\u306b\u4f4f\u3080\u4e00\u822c\u4e16\u5e2f": (
        "general households in dwellings",
        "households",
    ),
    "\u4eba\u53e3": ("population", "persons"),
    "15\u6b73\u4ee5\u4e0a\u4eba\u53e3": ("population aged 15 or over", "persons"),
    "\u52b4\u50cd\u529b\u4eba\u53e3": ("labour force", "persons"),
    "\u5c31\u696d\u8005": ("employed persons", "persons"),
    "\u5b8c\u5168\u5931\u696d\u8005": ("unemployed persons", "persons"),
    "\u975e\u52b4\u50cd\u529b\u4eba\u53e3": ("persons not in the labour force", "persons"),
}
# T001194's tenures and building types, each counted as households 'in' it; a label may lead with the households it counts.
DWELLINGS = {
    "\u6301\u3061\u5bb6": "owned houses",
    "\u516c\u55b6\u30fb\u90fd\u5e02\u518d\u751f\u6a5f\u69cb\u30fb\u516c\u793e\u306e\u501f\u5bb6": (
        "public rented houses (local government, UR or public corporation)"
    ),
    "\u6c11\u55b6\u306e\u501f\u5bb6": "privately rented houses",
    "\u7d66\u4e0e\u4f4f\u5b85": "employer-provided houses",
    "\u9593\u501f\u308a": "rented rooms",
    "\u4e00\u6238\u5efa": "detached houses",
    "\u9577\u5c4b\u5efa": "row houses",
    "\u5171\u540c\u4f4f\u5b85": "apartment buildings",
}
_DWELLING_LEADS = (
    "\u4f4f\u5b85\u306b\u4f4f\u3080\u4e00\u822c\u4e16\u5e2f",  # general households in dwellings
    "\u4e3b\u4e16\u5e2f",  # main households
    _GENERAL_HH,
)
# 'n persons households', 'n persons or more households', perhaps after 'general households'.
_BY_SIZE = re.compile(rf"(?:{_GENERAL_HH})?([0-9]+)\u4eba(\u4ee5\u4e0a)?{_HH}")
# 'apartment buildings of a.b storeys', 'of a~b storeys', 'of n storeys or more'.
_STOREYS = re.compile(
    r"\u5171\u540c\u4f4f\u5b85([0-9]+)(?:([\u30fb~])([0-9]+))?\u968e\u5efa(\u4ee5\u4e0a)?"
)


def _dwelling(t):
    """The English term of a tenure or building type, as households in it, or None."""
    t = t.removesuffix(_HH)
    if t in DWELLINGS:
        return f"households in {DWELLINGS[t]}"
    m = _STOREYS.fullmatch(t)
    if not m:
        return None
    low, sep, high, more = m.groups()
    if high:
        span = f"{low} or {high}" if sep == "\u30fb" else f"{low} to {high}"
        return f"households in apartment buildings of {span} storeys"
    return f"households in apartment buildings of {low} storeys{' or more' if more else ''}"


def _term(t):
    """(English, unit) of a label with no qualifier, or (None, None)."""
    if t in TERMS:
        return TERMS[t]
    m = _BY_SIZE.fullmatch(t)
    if m:
        n, more = int(m.group(1)), m.group(2)
        if more:
            return f"households of {n} persons or more", "households"
        return ("single-person households" if n == 1 else f"{n}-person households"), "households"
    for lead in _DWELLING_LEADS:
        if t.startswith(lead) and t != lead:
            t = t[len(lead) :]
            break
    en = _dwelling(t)
    return (en, "households") if en else (None, None)


def label_en(label_ja):
    """(English label, unit) composed from a published Japanese label, or (None, unit) where the label says more than the terms above; the
    unit is households or persons, by the term the label counts, or None where it names neither."""
    t = re.sub(r"\s+", "", unicodedata.normalize("NFKC", label_ja)).replace("\u301c", "~")
    for count, term in _COUNT_OF:
        t = t.replace(count, term)
    qualifier = None
    for mark, word in _QUALIFIERS:
        if t.endswith(mark) and t != mark:
            t, qualifier = t[: -len(mark)], word
            break
    en, unit = _term(t)
    if en is None:
        unit = (
            "households" if _HH in t else "persons" if any(p in t for p in _PERSONS_TERMS) else None
        )
        return None, unit
    return (f"{en}, {qualifier}" if qualifier else en), unit


# ---- the load --------------------------------------------------------------------------------------------------------------------------
# The rows each table holds from dlt load %(load)s, as 'table=count' pairs in TABLES' order: one statement, the table names written out.
LANDED_SQL = (
    "SELECT string_agg(t || '=' || n, ',' ORDER BY o) FROM ("
    "SELECT 1 o, 'estat_pop_census_2020_mesh500_households' t, count(*) n FROM public_data.estat_pop_census_2020_mesh500_households "
    "WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 2, 'estat_pop_census_2020_mesh500_labour_commuting', count(*) FROM public_data.estat_pop_census_2020_mesh500_labour_commuting "
    "WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 3, 'estat_pop_census_2020_mesh500_housing', count(*) FROM public_data.estat_pop_census_2020_mesh500_housing "
    "WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 4, 'estat_pop_census_2020_indicator', count(*) FROM public_data.estat_pop_census_2020_indicator WHERE _dlt_load_id = %(load)s"
    ") c"
)


class POP(estat.Slice):
    """The 2020 Population Census slice."""

    name = PIPELINE
    stats = STATS
    data_tables = DATA_TABLES
    lookup = LOOKUP
    tables = TABLES
    stats_of = STATS_OF
    raw_dir = RAW_DIR
    survey_year = SURVEY_YEAR
    survey_date = SURVEY_DATE
    edition = EDITION
    provider = "MIC Statistics Bureau (e-Stat)"
    category = "population"
    attribution = ATTRIBUTION
    staged = STAGED
    label = label_en
    landed_sql = LANDED_SQL


def main(argv=None):
    """`--fetch` downloads the files not on disk yet into data/estat/pop_census_2020/ (no database; pin them afterwards). `--check` (the
    default) reads and profiles the pinned files and prints the counts, the national totals of the staged indicators and the indicators with
    no English label, with no database. `--load` also writes, with ALLOW_DB_WRITE=1, over the session's DSN. Run as
    `dt.ingest.estat_pop_census_2020:main` (orchestration/pgdt_pins.call)."""
    return estat.operate(POP, argv)
