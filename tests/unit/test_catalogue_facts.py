"""The catalogue's source facts (dbt/catalogue_facts.yml, written into dbt/models/sources.yml as `meta` by dbt/catalogue_facts.py).

Reads files only: no dbt, no database. What keeps the facts true: the generated file is exactly what the register produces; every table dbt reads
has a block and a register entry, a catalogue-only one neither, and every input carries the four facts (page, year, terms, consent); and the publishers' names and links are the
ones in the product manager's register copy, so they cannot drift from it unnoticed.
"""
import ast
import csv
import json
import pathlib
import re
import sys

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "dbt"))
import catalogue_facts as cf  # noqa: E402

COPY = REPO / "docs" / "product" / "copy" / "register-sources.md"
@pytest.fixture(scope="module")
def reg_fresh():
    return cf.load()


def _declared(catalogue_only=False):
    """The tables of sources.yml dbt reads, or with `catalogue_only` those declared for the catalogue alone (cf.catalogue_only; #1500)."""
    d = yaml.safe_load(cf.SOURCES.read_text(encoding="utf-8"))
    return {f"{s['name']}.{t['name']}": t for s in d["sources"] for t in s["tables"] if cf.catalogue_only(s, t) is catalogue_only}


def test_a_catalogue_only_table_has_no_register_entry_no_block_and_no_doc_call_and_every_other_table_has_all_three(reg_fresh):
    reg, _ = reg_fresh
    text = cf.SOURCES.read_text(encoding="utf-8")
    marked = {m["table"] for m in (cf.BEGIN.match(l) for l in text.split("\n")) if m}
    only = _declared(catalogue_only=True)
    assert "public_data.jepx_spot" not in only and "public_data.fit_setsubi_pv" in only and "grid.pv_station_weight" in only and "canonical.audit_scorecard" in only   # jepx_spot: #2082
    assert "metadata.table_catalog" in only                                                    # the metadata schema's four (#1542)
    for name, t in only.items():
        assert name not in reg["tables"] and name not in marked and "meta" not in t and "{{ doc(" not in t.get("description", ""), name
    for name in _declared():
        assert name in reg["tables"] and name in marked and cf.description_refers_to_doc(text, name), name


def test_sources_yml_is_exactly_what_the_register_produces(reg_fresh):
    reg, fresh = reg_fresh
    text = cf.SOURCES.read_text(encoding="utf-8")
    assert cf.apply(text, reg, fresh) == text, "run dbt/catalogue_facts.py --write"


def test_every_declared_table_has_a_register_entry_and_a_block_and_the_other_way_round(reg_fresh):
    reg, _ = reg_fresh
    declared = set(_declared())
    marked = {m["table"] for m in (cf.BEGIN.match(l) for l in cf.SOURCES.read_text(encoding="utf-8").split("\n")) if m}
    assert declared == set(reg["tables"]) == marked


def test_every_input_of_every_table_carries_the_four_facts():
    for name, t in _declared().items():
        inputs = t["meta"]["inputs"]
        assert inputs, f"{name} rests on no source"
        for f in inputs:
            for k in cf.FOUR + ("publisher", "source", "terms_read"):
                assert isinstance(f.get(k), str) and f[k].strip(), (name, f.get("publisher"), k)


def test_consent_is_what_the_register_supports_for_each_kind_of_input_not_one_constant(reg_fresh):
    """Review of Zetrach-Solution/power-grid-dt-history#703 by the Validator: the evidence (the freshness page, D52) covers the ten utilities only."""
    reg, _ = reg_fresh
    note = COPY.read_text(encoding="utf-8")
    seen = {}
    for _name, t in _declared().items():
        for f in t["meta"]["inputs"]:
            seen.setdefault(f["publisher"], set()).add(f["consent"])
    assert all(len(v) == 1 for v in seen.values())                      # one answer per publisher, whichever table asks
    for key, name in reg["utilities"].items():
        assert seen[name] == {"Not requested"}, key                       # the ten, whose terms need prior consent
    for pid in ("fit_city", "fit_facility", "n03", "census_2020", "isj", "osm"):
        p = reg["publishers"][pid]
        assert seen[p["name"]] == {p["consent"]} and p["consent"].startswith("Not needed"), pid
        assert "Not requested" not in p["consent"], pid                  # an open licence is not an open request
    assert seen[reg["publishers"]["lab_files"]["name"]] == {"Not applicable: not a public source"}
    assert seen[reg["publishers"]["third_party_map"]["name"]] == {"Unknown: no terms were found"}
    pub = reg["publishers"]
    for pid in ("fit_city", "fit_facility"):                                   # the reason is the register's own terms, not "the register records none"
        assert "Standard Terms of Use 2.0" in pub[pid]["consent"] and "compatible with CC BY 4.0" in pub[pid]["consent"], pid
        assert "Government of Japan Standard Terms of Use, version 2.0, compatible with CC BY 4.0" in note
    assert "is not recorded" in pub["fit_city"]["consent"] and "is not recorded" not in pub["fit_facility"]["consent"]
    assert "CC BY 4.0" in pub["n03"]["consent"] and "compatible" not in pub["n03"]["consent"]       # the register says CC BY 4.0 for N03
    assert "compatible with CC BY 4.0" in pub["census_2020"]["consent"]                             # and "compatible" only for e-Stat
    assert not any("register records no" in p["consent"] for p in pub.values())
    assert "ODbL" in reg["publishers"]["osm"]["consent"] and "ODbL" in note and "CC BY 4.0" in note        # the licence words come from the register's own copy
    for pid, p in reg["publishers"].items():
        assert p["consent"].strip(), pid


def test_lineage_names_what_the_validator_found_the_builders_read(reg_fresh):
    reg, fresh = reg_fresh
    t, n = reg["tables"], reg["nodes"]
    assert "validation.station_key_map" in t["grid.crosswalk_substation"]["built_from"]                       # migrate_027, l.86-88
    assert {"grid.crosswalk_substation", "grid.cell_500m"} <= set(t["grid.pv_rollup_report"]["built_from"])   # migrate_031, l.114-115, 128-129
    assert "canonical.substation_pv" not in t["grid.pv_rollup_report"]["built_from"]                          # and it still does not read this one
    assert set(n["canonical.substation_voronoi"]["built_from"]) == {"canonical.substation_pv", "canonical.japan_land"}   # the builder
    assert n["canonical.japan_land"]["built_from"] == ["public_data.admin_boundaries"]                         # dissolved from N03 by the same builder
    # so the FIT and census sources are inputs of the cells and both crosswalks, as DATA_CONTRACT.md says
    for rel in ("grid.cell_500m", "grid.crosswalk_substation", "grid.crosswalk_municipality", "grid.crosswalk_utility_area"):
        names = {f["publisher"] for f in cf.inputs_of(reg, fresh, rel)}
        assert reg["publishers"]["census_2020"]["name"] in names and reg["publishers"]["fit_city"]["name"] in names, rel


def test_the_fit_municipality_table_keeps_the_register_s_caveat_about_where_it_was_taken_from(reg_fresh):
    reg, _ = reg_fresh
    page = reg["publishers"]["fit_city"]["page"]
    assert page.startswith("https://www.fit-portal.go.jp/PublicInfoSummary") and "is not recorded" in page
    assert "The site the stored table was taken from is not recorded" in COPY.read_text(encoding="utf-8")


def test_a_year_is_never_inferred_it_is_a_recorded_value_or_not_recorded(reg_fresh):
    reg, _ = reg_fresh
    note = COPY.read_text(encoding="utf-8")
    for pid, p in reg["publishers"].items():
        if p["year"] == "not recorded":
            continue
        # the register's own words for the two FIT sources and the census year; nothing else carries a year
        assert pid in ("fit_city", "fit_facility", "census_2020"), pid
    assert "September 2025" in note and "9 June 2026" in note and "10 July 2026" in note and "2020 Population Census" in note


def test_each_utility_list_year_is_a_date_with_its_evidence(reg_fresh):
    """#329: every one of the ten areas has an entry; a shown date is a month and a year in words; the evidence names its file."""
    reg, _ = reg_fresh
    years = reg["utility_list_years"]
    assert set(years) == set(reg["utilities"])
    month = re.compile("(January|February|March|April|May|June|July|August|September|October|November|December).*20[0-9][0-9]")
    for key, y in years.items():
        assert set(y) == {"year", "evidence", "link"}, key
        if y["year"] == "not recorded":
            continue                                          # an area whose file states no date stays empty, its reason in the evidence
        assert month.search(y["year"]), (key, y["year"])
        assert "data/" in y["evidence"], key


def test_names_and_links_are_the_product_managers_register_copy(reg_fresh):
    reg, fresh = reg_fresh
    note = COPY.read_text(encoding="utf-8")
    for pid, p in reg["publishers"].items():
        assert p["name"] in note, (pid, p["name"])
        assert p["source"].split(" (")[0].split(",")[0] in note or p["source"] in note, (pid, p["source"])
        for k in ("page", "terms"):
            if p[k].startswith("http"):
                assert p[k].split(" (")[0] in note, (pid, p[k])        # a trailing parenthesis is the register's own caveat, pinned by its own test
    for key, name in reg["utilities"].items():
        assert name in note, key
        page, terms = fresh["utilities"][key]["page"], fresh["utilities"][key]["terms"]
        assert page in note, key
        assert terms in note, key


def test_the_grid_tables_follow_their_builders_and_the_chain_reaches_public_sources(reg_fresh):
    reg, fresh = reg_fresh
    # read from db/migrate_026, 027, 031, 033: no grid table is built from a utility's flow values
    assert reg["tables"]["grid.pv_rollup_movement"]["built_from"][2] == "canonical.mesh_substation_allocation"
    for name in _declared():
        for f in cf.inputs_of(reg, fresh, name):
            if "flow" in f["source"].lower():
                if name == "public_data.flow_estimation_input":
                    assert f["source"] == reg["utility_flow_source"], (name, f["source"])        # the published flow files themselves, this table only
                else:
                    assert f["source"] == "Flow records (the substation list)", (name, f["source"])    # only the substation list, never flow values


def test_the_check_bites_a_dropped_fact_a_missing_block_and_an_unknown_table(reg_fresh, tmp_path):
    reg, fresh = reg_fresh
    text = cf.SOURCES.read_text(encoding="utf-8")
    assert cf.apply(text, reg, fresh) == text
    assert cf.apply(text.replace('year: "not recorded"', 'year: ""', 1), reg, fresh) != text.replace('year: "not recorded"', 'year: ""', 1)   # a hand edit is rewritten
    with pytest.raises(SystemExit):
        cf.apply(text.replace("        # catalogue-facts:end\n", "", 1), reg, fresh)
    with pytest.raises(KeyError):
        cf.apply(text.replace("catalogue-facts:begin canonical.substation_pv", "catalogue-facts:begin canonical.nowhere", 1), reg, fresh)


FLOW_TABLE = "public_data.flow_estimation_input"
# Validator, 2026-10-21: what the catalogue must never name or carry. The answer-key table, the held-back devices, the masking column, the truth views
# and the whole validation schema but the name bridge (a name bridge with no measured values).
NEVER_NAMED = ("flow_measured", "flow_input_hold", "is_lt_truth", "flow_truth", "flow_lt_truth", "lt_truth_ts", "tepco_bank", "truth_completeness",
               "answer key")


def test_the_measured_flow_table_is_in_the_catalogue_with_one_published_flow_file_set_per_utility(reg_fresh):
    reg, fresh = reg_fresh
    t = _declared()[FLOW_TABLE]
    inputs = t["meta"]["inputs"]
    assert [f["publisher"] for f in inputs] == list(reg["utilities"].values())                 # the ten, in the register's order, nothing else
    assert {f["source"] for f in inputs} == {reg["utility_flow_source"]} and {f["consent"] for f in inputs} == {"Not requested"}
    for f, key in zip(inputs, reg["utilities"], strict=False):
        assert f["page"] == fresh["utilities"][key]["page"] and f["terms"] == fresh["utilities"][key]["terms"], key
    assert "built_from" not in t["meta"]                                                       # no lineage through other relations: the files are the source
    grants = yaml.safe_load(cf.GRANTS.read_text(encoding="utf-8"))
    assert FLOW_TABLE in grants["select_by_migration"]["040"] and FLOW_TABLE not in grants["select"]      # granted by migration 040, after 030


def test_no_catalogue_file_names_the_answer_key_the_held_back_devices_or_the_masking_column():
    """The view's body names the answer-key table and the masking column, so neither its body nor its description may appear here. Byte search, as the Validator will."""
    for path in (cf.REGISTER, cf.SOURCES, cf.DOCS, cf.HERE / "catalogue_facts.py", cf.HERE / "models" / "overview.md"):
        text = path.read_text(encoding="utf-8").lower()
        for word in NEVER_NAMED:
            assert word not in text, (path.name, word)
    t = _declared()[FLOW_TABLE]
    assert "device" not in str(t).lower() and "where" not in str(t.get("description", "")).lower()
    assert "validation." not in (cf.SOURCES.read_text(encoding="utf-8").lower().replace("validation.station_key_map", ""))      # the name bridge is the one exception


def test_the_audit_table_of_staged_flow_years_is_an_internal_input_never_a_catalogue_entry():
    """#1460: public_data.flow_measured_audit holds unpublished rows. It is declared in sources_inputs.yml for C43 and the audit's tests, carries no
    inventory row (the flow family's row stays on the served table), and no served catalogue file names it."""
    inputs = yaml.safe_load((cf.HERE / "models" / "sources_inputs.yml").read_text(encoding="utf-8"))["sources"]
    (src,) = [s for s in inputs if any(t["name"] == "flow_measured_audit" for t in s.get("tables") or [])]
    assert src["name"] == "public_data_audit" and src["schema"] == "public_data" and not cf.catalogue_only(src, src["tables"][0])
    assert "inventory" not in src["tables"][0]["config"]["meta"] and "public_data.flow_measured_audit" not in {r for r, _ in cf.inventory()}
    # the API's export file, a store of the retention schedule (#1974) and a sink of the log inventory (#2097), and the inventory's "audit trail"
    export = re.compile(r"audit_scorecard|audit file|audit trail|pgdt_audit_path|pgdt-prd-audit")
    for path in (cf.REGISTER, cf.SOURCES, cf.DOCS):
        assert "audit" not in export.sub("", path.read_text(encoding="utf-8").lower()), path.name


KEYS_COPY = REPO / "docs" / "product" / "copy" / "data-platform.md"


def test_every_column_of_every_catalogue_table_is_described_and_never_the_masking_column():
    for name, t in _declared().items():
        cols = t.get("columns") or []
        assert cols, f"{name} documents no columns"
        names = [c["name"] for c in cols]
        assert len(names) == len(set(names)), name
        for c in cols:
            assert isinstance(c.get("description"), str) and len(c["description"].split()) >= 4, (name, c["name"])
    assert "is_lt_truth" not in {c["name"] for c in _declared()[FLOW_TABLE]["columns"]}


def test_every_table_states_its_key_as_the_product_managers_line_and_the_key_columns_exist(reg_fresh):
    reg, _ = reg_fresh
    section = KEYS_COPY.read_text(encoding="utf-8")
    section = section[section.index("## 6. The catalogue's stated key per table"):]
    lines = {}
    for line in section.splitlines():
        if line.startswith("| Key, "):
            _, label, text, _ = (c.strip() for c in line.split("|"))
            lines[label[len("Key, "):]] = text
    assert set(lines) == set(_declared()) == set(reg["keys"])                     # fourteen lines, one per table, no other
    for name, t in _declared().items():
        assert t["meta"]["key"] == lines[name], name                              # exactly as written
        assert "stable" not in t["meta"]["key"].lower(), name                      # stability is the Validator's check, not a claim here
        cols = {c["name"] for c in t["columns"]}
        if t["meta"]["key"].startswith("Key: "):
            named = t["meta"]["key"][len("Key: "):].split(". ")[0].replace(" and ", ", ").split(", ")
            assert named and set(named) <= cols, (name, named)
        else:
            assert t["meta"]["key"].startswith("No declared key."), name
    assert "internal substation id, not the register code" in lines["canonical.substation_pv"]
    assert "station_key" in lines["grid.crosswalk_substation"] and "register counterpart" in lines["grid.crosswalk_substation"]

    assert "validation." not in cf.SOURCES.read_text(encoding="utf-8").lower()                                              # no served-bound file names the schema, the bridge included


# ---- the register-key bridge is kept in the register and never served (the Lead's ruling, 2026-10-22) -------------------------------------

BRIDGE = "validation.station_key_map"
LABEL = "register-key bridge (internal table, not served)"


def test_the_served_lineage_shows_the_label_and_the_register_still_names_the_real_table(reg_fresh):
    reg, fresh = reg_fresh
    meta = _declared()["grid.crosswalk_substation"]["meta"]
    assert LABEL in meta["built_from"] and not any("validation" in str(x) for x in meta["built_from"])
    assert reg["unserved"] == {BRIDGE: LABEL}                                                  # the internal note: the real name, not served
    assert BRIDGE in reg["tables"]["grid.crosswalk_substation"]["built_from"] and BRIDGE in reg["nodes"]


def test_an_unserved_relation_adds_no_input_and_the_rest_of_the_lineage_is_unchanged(reg_fresh):
    reg, fresh = reg_fresh
    bare = {**reg, "unserved": {}}
    assert cf.inputs_of(reg, fresh, "grid.crosswalk_substation") == cf.inputs_of(bare, fresh, "grid.crosswalk_substation")      # lab_files still arrives through the Voronoi nodes
    only = {"publishers": reg["publishers"], "utilities": reg["utilities"], "tables": {"t": {"built_from": [BRIDGE]}}, "nodes": {BRIDGE: {"publishers": ["lab_files"]}},
            "unserved": {BRIDGE: LABEL}, "keys": {}}
    assert cf.inputs_of(only, fresh, "t") == []
    assert [f["publisher"] for f in cf.inputs_of({**only, "unserved": {}}, fresh, "t")] == [reg["publishers"]["lab_files"]["name"]]      # the mutant: unserved forgotten


def test_the_check_bites_when_the_name_is_served_again(reg_fresh):
    reg, fresh = reg_fresh
    leaked = cf.apply(cf.SOURCES.read_text(encoding="utf-8"), {**reg, "unserved": {}}, fresh)
    assert BRIDGE in leaked and "validation." in leaked.lower()                                     # what the register would write without the label


# ---- the readable inputs (#252): each table's description ends with a doc block that shows the same facts as a table --------------------------------

def _doc_rows(docs, relation):
    block = docs.split("{% docs " + cf.doc_name(relation) + " %}")[1].split("{% enddocs %}")[0]
    return [l for l in block.splitlines() if l.startswith("| ")][1:]          # the first table line is the header


def test_the_inputs_doc_file_is_exactly_what_the_register_produces(reg_fresh):
    reg, fresh = reg_fresh
    assert cf.DOCS.read_text(encoding="utf-8") == cf.docs_text(reg, fresh), "run dbt/catalogue_facts.py --write"


def test_every_description_ends_with_the_call_to_its_doc_block(reg_fresh):
    reg, _ = reg_fresh
    text = cf.SOURCES.read_text(encoding="utf-8")
    assert [r for r in reg["tables"] if not cf.description_refers_to_doc(text, r)] == []


def test_each_table_has_one_row_per_input_with_the_same_facts_as_meta_and_no_json(reg_fresh):
    reg, fresh = reg_fresh
    docs = cf.DOCS.read_text(encoding="utf-8")
    assert '{"' not in docs and "[{" not in docs                                                    # the point of #252: no raw JSON
    declared = _declared()
    for relation in reg["tables"]:
        facts = cf.inputs_of(reg, fresh, relation)
        rows = _doc_rows(docs, relation)
        assert len(rows) == len(facts) == len(declared[relation]["meta"]["inputs"]), relation
        for row, f in zip(rows, facts, strict=False):
            cells = [c.strip() for c in row.strip("| ").split(" | ")]
            assert len(cells) == len(reg["inputs_table"]["columns"]), row
            for key in ("source", "publisher", "year", "terms_read", "consent"):
                assert f[key].replace("|", "\\|") in row, (relation, key)
            for key in ("page", "terms"):
                url = f[key].split(" ")[0]
                if url.startswith("http"):
                    assert f"]({url})" in row, (relation, key)                                     # a link to the very address meta carries
                else:
                    assert f[key] in row, (relation, key)


def test_the_labels_are_the_registers_wording_and_the_heading_leads_each_block(reg_fresh):
    reg, fresh = reg_fresh
    labels = reg["inputs_table"]
    block = cf.render_doc(reg, fresh, "grid.pv_capacity_cell")
    assert block[1] == f"**{labels['heading']}**"
    assert block[3] == "| " + " | ".join(labels["columns"].values()) + " |"
    renamed = {**reg, "inputs_table": {**labels, "columns": {**labels["columns"], "consent": "Where consent stands"}}}
    assert "Where consent stands" in cf.render_doc(renamed, fresh, "grid.pv_capacity_cell")[3]      # a change of wording is a change in the register only


def test_the_check_bites_a_stale_doc_file_and_a_description_without_its_call(reg_fresh, tmp_path, monkeypatch, capsys):
    reg, fresh = reg_fresh
    src = tmp_path / "sources.yml"
    docs = tmp_path / "catalogue_inputs.md"
    sources_text = cf.SOURCES.read_text(encoding="utf-8")
    monkeypatch.setattr(cf, "SOURCES", src)
    monkeypatch.setattr(cf, "DOCS", docs)

    def run(s, d):
        src.write_text(s, encoding="utf-8", newline="\n")
        docs.write_text(d, encoding="utf-8", newline="\n")
        return cf.main(["--check"])

    good = cf.docs_text(reg, fresh)
    assert run(sources_text, good) == 0
    assert run(sources_text, good.replace("not recorded", "2020", 1)) == 1                          # a stale doc file
    assert "catalogue_inputs.md is not what" in capsys.readouterr().err
    assert run(sources_text.replace("\\n\\n{{ doc('catalogue_inputs__grid__pv_capacity_cell') }}", "", 1), good) == 1      # a description that lost its call
    assert "does not end with" in capsys.readouterr().err


# ---- the year of each utility's flow files (#252) ----------------------------------------------------------------------------------------------

def test_the_flow_year_is_the_registers_own_words_and_a_year_is_never_typed_there(reg_fresh):
    reg, fresh = reg_fresh
    assert "FY2024" not in cf.REGISTER.read_text(encoding="utf-8") and "FY2025" not in cf.REGISTER.read_text(encoding="utf-8")
    assert all(cf.flow_year(reg, u) == reg["utility_flow_year"] for u in reg["utilities"])
    by_pub = {f["publisher"]: f for f in cf.inputs_of(reg, fresh, FLOW_TABLE)}
    assert by_pub[reg["utilities"]["TEPCO"]]["year"] == reg["utility_flow_year"]                       # and it reaches the facts the table shows


def test_the_page_and_terms_links_of_a_row_are_not_the_same_words(reg_fresh):
    reg, fresh = reg_fresh
    row = _doc_rows(cf.docs_text(reg, fresh), FLOW_TABLE)[0]
    assert "(source page)](" in row and "(terms)](" in row


# ---- the utilities' pages and terms (load_published): each fact written once -------------------------------------------------------------------

def _flow_meta():
    """config.meta of the flow source in dbt/models/sources.yml."""
    d = yaml.safe_load(cf.freshness_rows.CATALOGUE.read_text(encoding="utf-8"))
    [flow] = [t for s in d["sources"] if s["name"] == "public_data" for t in s["tables"] if t["name"] == "flow_estimation_input"]
    return flow["config"]["meta"]


def _catalogue(tmp_path, utilities, checked="2026-10-20", pages=None):
    """A sources.yml with the flow source alone, its `published_through` record and its `release.pages`, in the shape dbt/models/sources.yml carries them."""
    f = tmp_path / "sources.yml"
    pages = {u: f"https://{u.lower()}/" for u in utilities} if pages is None else pages
    meta = {"published_through": {"checked": checked, "utilities": utilities}, "release": {"pages": pages}}
    table = {"name": "flow_estimation_input", "config": {"meta": meta}}
    f.write_text(yaml.safe_dump({"version": 2, "sources": [{"name": "public_data", "tables": [table]}]}), encoding="utf-8")
    return f


def _collection(tmp_path, utilities):
    """A data/flow_sources.yaml with its `collection` block alone."""
    d = tmp_path / "flow_sources.yaml"
    d.write_text(yaml.safe_dump({"collection": utilities}), encoding="utf-8")
    return d


TEPCO_TERMS = {"TEPCO": {"terms": "https://x/terms", "terms_read": "2026-10-29T12:22:49+09:00"}}


def test_a_missing_or_malformed_checked_date_in_the_catalogue_record_is_refused(tmp_path):
    d = _collection(tmp_path, TEPCO_TERMS)
    for checked, tepco in ((None, {"fiscal_year": 2024}), ("2026-10-20", {"fiscal_year": 2024, "checked": "later"})):
        with pytest.raises(ValueError, match="checked"):
            cf.load_published(d, catalogue=_catalogue(tmp_path, {"TEPCO": tepco}, checked))


def test_every_utility_has_one_page_and_one_collection_entry_and_each_page_is_https(tmp_path):
    """Decision 0049: the page beside the year in the flow source's record, the terms in data/flow_sources.yaml's collection; nothing else carries them."""
    meta = _flow_meta()
    years, pages = meta["published_through"]["utilities"], meta["release"]["pages"]
    collection = yaml.safe_load(cf.FLOW_SOURCES.read_text(encoding="utf-8"))["collection"]
    assert set(pages) == set(years) == set(collection)
    assert all(isinstance(v, str) and v.startswith("https://") for v in pages.values())
    checked, shipped = cf.load_published()
    assert checked == meta["published_through"]["checked"]
    assert {u: i["page"] for u, i in shipped.items()} == pages
    assert {u: i["published_through"] for u, i in shipped.items()} == {u: v["fiscal_year"] for u, v in years.items()}
    one = {"TEPCO": {"fiscal_year": 2024}}
    d = _collection(tmp_path, TEPCO_TERMS)
    for bad_pages in ({}, {"TEPCO": "https://x/", "KYUSHU": "https://y/"}):                      # a utility missing from the pages, or one extra there
        with pytest.raises(ValueError, match="release.pages"):
            cf.load_published(d, catalogue=_catalogue(tmp_path, one, pages=bad_pages))
    with pytest.raises(ValueError, match=r"collection of data/flow_sources.yaml .*\['KYUSHU'\]"):          # a utility with no collection entry
        cf.load_published(d, catalogue=_catalogue(tmp_path, {**one, "KYUSHU": {"fiscal_year": 2024}}))
    for bad in ({"TEPCO": {}}, {"TEPCO": {"fiscal_year": "2024"}}, {"TEPCO": {"fiscal_year": True}}, {"TEPCO": 2024},
                {"TEPCO": {"fiscal_year": 2024, "page": "x"}}, {}):
        with pytest.raises(ValueError, match="flow_estimation_input"):
            cf.load_published(d, catalogue=_catalogue(tmp_path, bad))
    checked, got = cf.load_published(d, catalogue=_catalogue(tmp_path, {"TEPCO": {"fiscal_year": 2025, "checked": "2026-11-02"}}))
    assert checked == "2026-10-20" and got["TEPCO"] == {"page": "https://tepco/", "published_through": 2025, "checked": "2026-11-02",
                                                        "terms": "https://x/terms", "terms_read": "2026-10-29"}
    with pytest.raises(ValueError, match="collection.TEPCO needs both"):                                    # terms with no read date, not shown blank
        cf.load_published(_collection(tmp_path, {"TEPCO": {"terms": "https://x/terms"}}), catalogue=_catalogue(tmp_path, one))


def test_releases_gives_each_flow_row_the_page_release_pages_holds():
    pages = _flow_meta()["release"]["pages"]
    flow = [r for r in cf.releases() if r["inventory"] == "flow"]
    assert sorted(r["utility"] for r in flow) == sorted(pages)
    assert all(r["page"] == pages[r["utility"]] for r in flow)


def test_the_four_ruled_conditions_are_the_flow_source_release_conditions_and_a_stray_one_is_refused(tmp_path):
    _, published = cf.load_published()
    cond = {u: v["condition"] for u, v in published.items() if "condition" in v}
    assert cond == _flow_meta()["release"]["conditions"] == {
        "TEPCO": "prior written consent required",
        "KANSAI": "licence obtained beforehand; the utility's copyright notice must be shown unchanged",
        "CHUBU": "derived works named as needing permission",
        "KYUSHU": "mechanical collection requires prior approval"}
    one, d = {"TEPCO": {"fiscal_year": 2024}}, _collection(tmp_path, TEPCO_TERMS)
    for bad in ({"KYUSHU": "x"}, {"TEPCO": ""}):                                                  # a utility with no year, or an empty text
        f = _catalogue(tmp_path, one)
        text = yaml.safe_load(f.read_text(encoding="utf-8"))
        text["sources"][0]["tables"][0]["config"]["meta"]["release"]["conditions"] = bad
        f.write_text(yaml.safe_dump(text), encoding="utf-8")
        with pytest.raises(ValueError, match="release.conditions"):
            cf.load_published(d, catalogue=f)


def test_terms_and_terms_read_are_the_collection_record_and_its_date():
    _, published = cf.load_published()
    collection = yaml.safe_load(cf.FLOW_SOURCES.read_text(encoding="utf-8"))["collection"]
    for u, v in published.items():
        assert v["terms"] == collection[u]["terms"] and v["terms"].startswith("https://"), u
        assert v["terms_read"] == str(collection[u]["terms_read"])[:10] and re.fullmatch(r"\d{4}-\d{2}-\d{2}", v["terms_read"]), u


# ---- the source inventory (#1401): one row per public source, in config.meta of the source table its loader writes -----------------------------

sys.path.insert(0, str(REPO / "orchestration"))
import pgdt_loaders  # noqa: E402

NOT_PUBLIC = {"lab_files", "third_party_map"}                   # the register's two inputs that are not a public source
LOADED_BY_A_FAMILY = {"fit_facility": "fit_facilities"}           # a publisher of the register that a family's DAG loads: its row is the family's


def test_every_family_and_every_unloaded_publisher_has_exactly_one_inventory_row(reg_fresh):
    reg, _ = reg_fresh
    ids = [t["config"]["meta"]["inventory"] for _, t in cf.inventory()]
    publishers = set(reg["publishers"]) - NOT_PUBLIC - set(LOADED_BY_A_FAMILY)
    assert sorted(ids) == sorted(set(pgdt_loaders.FAMILIES) | publishers)         # a family added without a row fails here
    dags = {p.stem for p in (REPO / "orchestration" / "dags").glob("*.py")}
    for relation, t in cf.inventory():
        m = t["config"]["meta"]
        family = pgdt_loaders.FAMILIES.get(m["inventory"])
        by = m["ingested_by"]
        if family is None:
            # a publisher whose files a family's task lands and loads (the location reference, #2075) names that DAG and one module of it
            dag, _, module = by.partition(": ")
            if dag.startswith("pgdt_load_"):
                (owner,) = [f for f in pgdt_loaders.FAMILIES.values() if f.dag_id == dag]
                assert module in {loader.run.split(":")[0] for loader in owner.loaders if not loader.derived}, relation
                continue
            assert by == "not recorded" or by.startswith("by hand: "), relation
            if by.startswith("by hand: "):
                assert (REPO / by[len("by hand: "):]).is_file(), relation
            continue
        dag, _, loaders = by.partition(": ")
        assert dag == family.dag_id and dag in dags, relation                     # the DAG id names a file of orchestration/dags
        # a derived task ingests no publisher's files (#1522), and a reference task's publisher has its own row (#2075); a module two tasks
        # run (the area records' landing and load, #1764) is named once
        modules = list(dict.fromkeys(loader.run.split(":")[0] for loader in family.loaders if not (loader.derived or loader.reference)))
        if m["inventory"] == "flow":
            assert not any(mod in str(t) for mod in modules), relation             # the served file names no flow loader module (NEVER_NAMED)
        else:
            assert loaders.split(", ") == modules, relation


def test_no_published_year_without_its_checked_date_and_every_row_says_how_it_is_kept_fresh():
    for relation, t in cf.inventory():
        m = t["config"]["meta"]
        p = m["published_through"]
        if m["inventory"] == "flow":
            assert set(p) == {"checked", "utilities"}, relation                     # the shape dt/publish/freshness_rows.py reads, unchanged
        else:
            assert set(p) == {"fiscal_year", "checked", "page", "release"} and isinstance(p["page"], str) and p["page"].strip(), relation
            assert (p["fiscal_year"] is None) == (p["checked"] is None), relation      # a year is never written without the date it was read
        assert isinstance(m["held"], str) and m["held"].strip(), relation
        assert ("freshness" in t) != ("no_freshness" in m), relation               # a block, or the reason there is none
        if m["update_freq"] == "once":
            assert m["no_freshness"].startswith("once"), relation
    rows = dict(cf.inventory())
    for name in cf.api_exposures.SOURCE_FILES:
        for s in yaml.safe_load((cf.HERE / "models" / name).read_text(encoding="utf-8"))["sources"]:
            for t in s["tables"]:
                if f"{s['name']}.{t['name']}" in rows and cf.catalogue_only(s, t):
                    assert t["config"]["meta"]["no_freshness"] == "catalogue_only: needs a grant", (s["name"], t["name"])
    # #1397: a `completeness` pointer resolves to a block with a loaded_at_query; the area supply and the flow rows carry one
    blocks = cf.completeness_blocks()
    pointers = {t["config"]["meta"]["inventory"]: t["config"]["meta"]["completeness"] for _, t in cf.inventory() if "completeness" in t["config"]["meta"]}
    assert pointers == {"flow": "public_data_coverage.input_coverage", "area_supply": "canonical_engine_inputs.v_pv_curtailment"}
    assert set(pointers.values()) <= set(blocks) and cf.completeness_problems() == []
    assert all("loaded_at_field" not in t for t in blocks.values())


def test_a_completeness_pointer_without_its_block_is_refused(monkeypatch):
    rows = [(r, {**t, "config": {**t["config"], "meta": {**t["config"]["meta"]}}}) for r, t in cf.inventory()]
    rows[0][1]["config"]["meta"]["completeness"] = "public_data.fit_area_pv"            # a load-time block, not a loaded_at_query
    monkeypatch.setattr(cf, "inventory", lambda: rows)
    assert [p for p in cf.completeness_problems() if "'public_data.fit_area_pv'" in p]


def test_the_fit_area_tables_are_read_by_dbt_with_a_freshness_threshold_and_one_inventory_row_for_the_family_and_the_publisher(reg_fresh):
    """#1548: public_data.fit_area_pv left catalogue_only when dbt's role was granted it; its inventory row is the family's and the register's alike."""
    reg, _ = reg_fresh
    t = _declared()["public_data.fit_area_pv"]
    assert "public_data.fit_area_pv" not in _declared(catalogue_only=True) and reg["tables"]["public_data.fit_area_pv"] == {"publishers": ["fit_area"]}
    assert "fit_area" in pgdt_loaders.FAMILIES and reg["publishers"]["fit_area"]["year"] == "not recorded"     # the quarters held are rows, not a typed year
    assert [r for r, row in cf.inventory() if row["config"]["meta"]["inventory"] == "fit_area"] == ["public_data.fit_area_pv"]
    assert t["freshness"]["warn_after"]["count"] == 184 and "no_freshness" not in t["config"]["meta"]
    grants = yaml.safe_load(cf.GRANTS.read_text(encoding="utf-8"))
    assert [m for m, rels in grants["select_by_migration"].items() if "public_data.fit_area_pv" in rels] == ["202612222200"]


def test_every_inventory_row_has_a_release_rule_and_the_flow_source_one_per_utility():
    """#1408: a pattern with one group (the year) and its era, or `none` and why; never a typed year."""
    rows = cf.releases()
    assert [r["problem"] for r in rows if r["problem"]] == []
    assert {r["inventory"] for r in rows} == {t["config"]["meta"]["inventory"] for _, t in cf.inventory()}
    flow = [r for r in rows if r["inventory"] == "flow"]
    published = next(t for _, t in cf.inventory() if t["config"]["meta"]["inventory"] == "flow")["config"]["meta"]["published_through"]
    assert sorted(r["utility"] for r in flow) == sorted(published["utilities"])                   # one rule per utility's page
    assert all(r["page"].startswith("https://") for r in flow)                                    # its page, from the flow source's release.pages
    assert all(type(r["held"]) is int for r in flow)                                              # the year held, from docs/key_numbers.json
    for r in rows:
        rule = r["release"]
        if "pattern" in rule:
            assert not re.search(r"(19|20)\d\d", rule["pattern"]), r                              # a pattern only: no year is typed
        assert r["utility"] is None or r["inventory"] == "flow" or r["utility"] in rule.get("utilities", ()), r
    assert any("pattern" in r["release"] and r["family"] for r in rows)                           # at least one loader family is watched
    # #1764: a `held` rule with utilities, one row per utility on the record's one page; the flow rows' shape is unchanged
    area = [r for r in rows if r["inventory"] == "area_supply"]
    assert [r["utility"] for r in area] == list(pgdt_loaders.FAMILIES["area_supply"].utilities)
    assert all(r["page"] == "data/_area_jukyu" and r["release"]["held"] == "dt.ingest.ingest_area_jukyu:held_years" for r in area)
    assert all(r["held"] == 2024 and r["family"] == "area_supply" for r in area)
    assert all("utilities" not in r["release"] for r in flow if r["release"])                     # the flow rows keep a rule per utility's page
    assert cf._release_problem({"held": "dt.ingest.ingest_area_jukyu:held_years", "utilities": ["KYUSHU", "TEPCO"]}) is None
    for bad in ([], ["kyushu"], ["KYUSHU", "KYUSHU"], "KYUSHU", [3]):
        assert cf._release_problem({"held": "dt.ingest.ingest_area_jukyu:held_years", "utilities": bad}), bad


def test_a_release_rule_that_is_not_one_is_named():
    good = cf._release_problem({"pattern": r"(\d{4})x", "era": "western"})
    assert good is None and cf._release_problem({"none": "a portal home page"}) is None
    for bad in (None, {"none": " "}, {"pattern": r"\d{4}", "era": "western"}, {"pattern": r"(\d)(\d)", "era": "reiwa"},
                {"pattern": "(", "era": "western"}, {"pattern": r"(\d{4})", "era": "showa"}, {"pattern": r"(\d{4})"}):
        assert cf._release_problem(bad), bad
    assert cf._release_problem({"held": "dt.ingest.etl_msm_gpv:held_years"}) is None                  # #1581: the loader's own test
    for bad in ({"held": "os:listdir"}, {"held": "dt.publish.freshness_rows:published_through"}, {"held": "dt.ingest.etl_msm_gpv"},
                {"held": "dt.ingest.etl_msm_gpv:no_such_function"}, {"held": "dt.ingest.no_such_module:held_years"}, {"held": 3},
                {"held": "dt.ingest.etl_msm_gpv:held_years", "era": "western"}):
        assert cf._release_problem(bad), bad
    assert cf.held_year("FY2024 (as its notes record)") == 2024 and cf.held_year("not recorded") is None
    assert cf.held_year("file saved 9 June 2026, downloaded 10 July 2026") is None                     # the FIT list's file date names no year
    fit = [r for r in cf.releases() if r["inventory"] == "fit_facilities"]                             # #1684: held, no longer `none`
    assert [r["release"] for r in fit] == [{"held": "dt.ingest.ingest_fit_setsubi_national:held_years"}] and fit[0]["problem"] is None


def test_the_inventory_doc_has_one_line_per_row_with_its_page_and_freshness(reg_fresh):
    reg, fresh = reg_fresh
    docs = cf.docs_text(reg, fresh)
    block = docs.split("{% docs source_inventory %}")[1].split("{% enddocs %}")[0]
    lines = [line for line in block.splitlines() if line.startswith("| ")][1:]
    assert len(lines) == len(cf.inventory())
    for line, (relation, t) in zip(lines, cf.inventory(), strict=True):
        assert f"({relation})" in line, relation
        page = t["config"]["meta"]["published_through"].get("page", "")
        assert not page.startswith("http") or f"]({page})" in line, relation
        if "freshness" in t:
            assert f"warn after {t['freshness']['warn_after']['count']} days" in line, relation
        target = t["config"]["meta"].get("completeness")
        if target:
            c = cf.completeness_blocks()[target]["freshness"]
            assert (f"completeness on {target}: warn after {c['warn_after']['count']} days, error after {c['error_after']['count']}" in line), relation


def test_the_personal_data_inventory_has_one_line_per_classified_column_with_the_api_writes_read_from_the_store(reg_fresh):
    """The doc block personal_data_inventory (#1780): one line per declared column of a class other than `none`, and the SQL constants of
    dt/api/store.py that write it, read from their text rather than typed."""
    reg, fresh = reg_fresh
    block = cf.docs_text(reg, fresh).split("{% docs personal_data_inventory %}")[1].split("{% enddocs %}")[0]
    lines = [line for line in block.splitlines() if line.startswith("| pgdt_pub |")]
    rows = cf.personal_data()
    assert len(lines) == len(rows) and {r[2] for r in rows} == {"pseudonymous_id", "member_text"}
    assert ("scenario.scenario_run", "subject", "pseudonymous_id") in rows and ("metadata.access_log", "subject", "pseudonymous_id") in rows
    writes = cf.api_writes()
    assert writes[("scenario.scenario_run", "subject")] == ["SCENARIO_INSERT"] and writes[("metadata.access_log", "subject")] == ["INSERT_LOG"]
    assert writes[("scenario.scenario_run", "display_name")] == ["SCENARIO_RENAME"]
    assert "| pgdt_pub | scenario.scenario_run | display_name | member_text | none configured | dt/api/store.py SCENARIO_RENAME |" in lines
    assert "| pgdt_pub | metadata.access_log | subject | pseudonymous_id | 365 days (dt/publish/retention.py) | dt/api/store.py INSERT_LOG |" in lines   # #1974


# ---- the retention schedule (#1974): docs/security/retention_schedule.md, one row per store that holds a member's data -------------------------

def test_every_table_with_a_personal_field_has_a_schedule_row_and_every_row_with_a_period_has_a_basis(reg_fresh):
    reg, _ = reg_fresh
    rows = cf.retention_schedule(reg)
    assert {rel for rel, _, _ in cf.personal_data()} <= {r[1] for r in rows if r[0] == "pgdt_pub"}
    for row in rows:
        assert len(row) == 6 and all(isinstance(c, str) and c.strip() for c in row), row
        assert row[2].strip() and row[4].strip(), row                                                  # a period, and the basis it rests on
    kept = cf.table_retention()
    log = kept["metadata.access_log"]
    assert log["period_days"] == 365 and log["enforced_by"] == "dt/publish/retention.py" and log["rule"] == "age"
    # a member's saved runs: kept until members exist (the ruling of 2026-12-24 on #1988), so no code anonymises them and the register names the follow-up
    assert kept["scenario.scenario_run"] == {"period_days": None, "enforced_by": None}
    (runs,) = [r for r in rows if r[1] == "scenario.scenario_run"]
    assert runs[0] == "pgdt_pub" and runs[5].startswith("none yet: (f)") and runs[2] == "kept; event-based erasure when members exist (ruling 2026-12-24)"
    (users,) = [r for r in rows if r[1].startswith("users ")]
    assert users[2] == runs[2]


def test_the_schedule_lists_every_store_of_the_census_with_its_follow_up_and_the_realm_periods_read_from_the_realm(reg_fresh):
    reg, _ = reg_fresh
    rows = cf.retention_schedule(reg)
    records = {r[1]: r for r in rows}
    for record in ("scenario.scenario_run", "users (username, email, first and last name) and their Organization memberships", "login events", "admin events",
                   "one line per export", "every row of the backed-up schemas, as it was when the copy was taken"):
        assert records[record][5].startswith("none yet: ("), record                                     # enforced by nothing yet, and its follow-up named
    realm = cf.identity_provider(reg)
    assert records["login events"][2].endswith(f"(the realm: {realm['login']})") and realm["login"] == f"{_realm()['eventsExpiration'] / 86400:g} days"
    assert records["admin events"][2].endswith("(the realm: none configured)")
    assert "90 days" not in cf.REGISTER.read_text(encoding="utf-8").split("retention_schedule:")[1].replace("the latest 90 days", "")   # never typed
    assert {f["follow_up"][:3] for f in reg["retention_schedule"]} == {"(a)", "(b)", "(c)", "(e)", "(f)"}


def test_the_schedule_file_is_what_the_register_produces_and_the_check_bites_a_stale_or_unmarked_file(reg_fresh, tmp_path, monkeypatch, capsys):
    reg, _ = reg_fresh
    text = cf.SCHEDULE.read_text(encoding="utf-8")
    assert cf.schedule_text(text, reg) == text, "run dbt/catalogue_facts.py --write"
    planted = tmp_path / "retention_schedule.md"
    monkeypatch.setattr(cf, "SCHEDULE", planted)
    planted.write_text(text.replace("365 days", "730 days", 1), encoding="utf-8")
    assert cf.main(["--check"]) == 1 and "retention_schedule.md is not what" in capsys.readouterr().err
    with pytest.raises(SystemExit, match="needs one"):
        cf.schedule_text(text.replace(cf.SCHEDULE_END, ""), reg)
    no_basis = {"metadata.access_log": {"period_days": 365, "enforced_by": "dt/publish/retention.py", "rule": "age"}}
    monkeypatch.setattr(cf, "table_retention", lambda: no_basis)
    with pytest.raises(ValueError, match="needs a rule"):
        cf.retention_schedule(reg)


def _inventory_lines(reg, fresh):
    block = cf.docs_text(reg, fresh).split("{% docs personal_data_inventory %}")[1].split("{% enddocs %}")[0]
    return block, [line.strip("| ").split(" | ") for line in block.splitlines() if line.startswith("| identity provider")]


def _realm():
    return json.loads((REPO / "conf" / "gateway" / "realm-pgdt.json").read_text(encoding="utf-8"))


def test_the_inventory_has_one_line_per_realm_attribute_and_the_events_retention_read_from_the_realm(reg_fresh):
    """The identity provider (#1802): one line per user-profile attribute the members' realm declares, then its login and admin events, whose
    retention is computed from eventsExpiration and the absence of an admin-events expiry; the block ends with the fixed scope sentence."""
    reg, fresh = reg_fresh
    block, lines = _inventory_lines(reg, fresh)
    realm = _realm()
    profile = json.loads(realm["components"]["org.keycloak.userprofile.UserProfileProvider"][0]["config"]["kc.user.profile.config"][0])
    attrs = [a["name"] for a in profile["attributes"]]
    assert [ln[2] for ln in lines if ln[1] == "user profile"] == attrs == ["username", "email", "firstName", "lastName"]
    assert {ln[2]: ln[3] for ln in lines if ln[1] == "user profile"} == reg["identity_provider"]["attributes"]
    login = {ln[4] for ln in lines if ln[1] == "login events"}
    assert login == {f"{realm['eventsExpiration'] / 86400:g} days"} == {"90 days"}
    assert "adminEventsExpiration" not in realm and "adminEventsExpiration" not in realm.get("attributes", {})
    assert {ln[4] for ln in lines if ln[1] == "admin events"} == {"none configured"}
    assert {ln[2] for ln in lines if ln[1] == "admin events"} == set(reg["identity_provider"]["admin_events"])
    assert block.rstrip().endswith("The gateway's logs and every backup copy are outside this inventory.")
    assert "staging" not in block and cf.realm_problems(reg) == []


def test_the_classes_of_the_inventory_are_the_vocabularys():
    """Every class the register gives a realm attribute or event field is one of var personal_data_classes, and the two the realm adds are used."""
    reg = cf.load()[0]["identity_provider"]
    vocabulary = set(yaml.safe_load((REPO / "dbt" / "dbt_project.yml").read_text(encoding="utf-8"))["vars"]["personal_data_classes"])
    used = {*reg["attributes"].values(), *reg["events"].values(), *reg["admin_events"].values()}
    assert used <= vocabulary and {"direct_identifier", "network_identifier"} <= used


@pytest.mark.parametrize("plant", ["attribute", "expiration", "unknown"])
def test_the_check_bites_a_planted_realm_with_a_new_attribute_a_changed_expiry_or_an_attribute_it_lacks(reg_fresh, tmp_path, monkeypatch, capsys, plant):
    reg, fresh = reg_fresh
    realm = _realm()
    ip = dict(reg["identity_provider"])
    if plant == "attribute":
        cfg = realm["components"]["org.keycloak.userprofile.UserProfileProvider"][0]["config"]["kc.user.profile.config"]
        profile = json.loads(cfg[0])
        profile["attributes"].append({"name": "phoneNumber"})
        cfg[0] = json.dumps(profile)
    elif plant == "expiration":
        realm["eventsExpiration"] = 86400 * 30
    else:
        ip["attributes"] = {**ip["attributes"], "nickname": "direct_identifier"}
    planted = tmp_path / "realm-pgdt.json"
    planted.write_text(json.dumps(realm), encoding="utf-8")
    monkeypatch.setattr(cf, "load", lambda: ({**reg, "identity_provider": {**ip, "realm": str(planted)}}, fresh))
    assert cf.main(["--check"]) == 1
    err = capsys.readouterr().err
    assert {"attribute": "phoneNumber", "expiration": "catalogue_inputs.md is not what", "unknown": "nickname"}[plant] in err


def test_a_pipe_in_a_fact_is_escaped_so_it_cannot_add_a_column(reg_fresh):
    """The planted case: a publisher name that holds the table separator must stay one cell. Without the escape the row has an extra column."""
    reg, fresh = reg_fresh
    assert cf._cell("a | b") == "a \\| b"
    planted = {**reg, "publishers": {**reg["publishers"], "osm": {**reg["publishers"]["osm"], "name": "OpenStreetMap | contributors"}}}
    rows = [r for r in cf.render_doc(planted, fresh, "canonical.mesh_substation_allocation") if r.startswith("| ")]
    header, body = rows[0], rows[2:]
    n = len(planted["inputs_table"]["columns"])
    assert header.count(" | ") == n - 1
    planted_row = next(r for r in body if "OpenStreetMap \\| contributors" in r)
    assert planted_row.replace("\\|", "").count(" | ") == n - 1


LOG_CODE = ("dt/api", "dt/disclosure")
APPEND_MODE = re.compile(r"^[rwxbt+]*a[rwxbt+]*$")
METADATA_INSERT = re.compile(r"\bINSERT\s+INTO\s+metadata\.", re.I)


def _writes_a_log(tree):
    """What in a module's syntax tree writes a log record (#2097, V16.2.3): a file opened to append, an `INSERT INTO metadata.*` statement, a logging
    handler built, or a uvicorn run whose `log_config` is not None (uvicorn's default config adds its own handlers)."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and METADATA_INSERT.search(node.value):
            found.add("INSERT INTO metadata")
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id if isinstance(node.func, ast.Name) else ""
        modes = [*node.args, *(k.value for k in node.keywords if k.arg == "mode")]
        if name == "open" and any(isinstance(m, ast.Constant) and isinstance(m.value, str) and APPEND_MODE.match(m.value) for m in modes):
            found.add("file append")
        if name.endswith("Handler") and name != "HTTPRedirectHandler" or name == "addHandler":
            found.add("logging handler")
        if name == "run" and isinstance(node.func, ast.Attribute) and isinstance(node.func.value, ast.Name) and node.func.value.id == "uvicorn":
            config = [k.value for k in node.keywords if k.arg == "log_config"]
            if not (config and isinstance(config[0], ast.Constant) and config[0].value is None):
                found.add("uvicorn log_config")
    return found


def _log_writers():
    """{repo path: what it writes} of every module of dt/api and dt/disclosure that writes a log record, read with ast, never imported."""
    out = {}
    for top in LOG_CODE:
        for path in sorted((REPO / top).rglob("*.py")):
            found = _writes_a_log(ast.parse(path.read_text(encoding="utf-8")))
            if found:
                out[path.relative_to(REPO).as_posix()] = found
    return out


def _log_gaps(entries, writers, switches):
    """What the log inventory misses or keeps stale: a module that writes a log no entry names, a switch that is on with no entry, and an entry
    of the code that writes nothing."""
    named = {e["written_by"] for e in entries}
    gaps = [f"{p} writes a log ({', '.join(sorted(w))}) no log_inventory entry names" for p, w in writers.items() if p not in named]
    gaps += [f"{s} is on and no log_inventory entry is present_while it" for s, on in switches.items()
             if on and s not in {e.get("present_while") for e in entries}]
    gaps += [f"{p} is a log_inventory entry and writes no log" for p in sorted(named) if p.startswith(LOG_CODE) and p not in writers]
    return gaps


def test_every_log_sink_the_code_and_configuration_write_is_an_entry_of_the_log_inventory(reg_fresh):
    """V16.2.3 (#2097): each module of dt/api and dt/disclosure that writes a log, and each realm or Caddyfile switch that turns one on, is listed."""
    reg, _ = reg_fresh
    writers = _log_writers()
    assert writers == {"dt/api/logjson.py": {"logging handler"}, "dt/api/store.py": {"INSERT INTO metadata"},
                       "dt/disclosure/__init__.py": {"file append"}}, "a new log sink: add its entry to log_inventory in dbt/catalogue_facts.yml"
    assert _log_gaps(reg["log_inventory"], writers, cf.log_switches(reg)) == []
    text = cf.LOG_INVENTORY.read_text(encoding="utf-8")
    assert cf.log_text(text, reg) == text, "run dbt/catalogue_facts.py --write"


@pytest.mark.parametrize("plant", ["sink", "caddy", "dropped", "uvicorn"])
def test_the_log_inventory_check_bites_an_unnamed_sink_a_caddy_log_directive_and_a_dropped_entry(reg_fresh, tmp_path, plant):
    reg, _ = reg_fresh
    entries, writers, switches = list(reg["log_inventory"]), _log_writers(), cf.log_switches(reg)
    if plant == "sink":
        writers["dt/api/sessions.py"] = _writes_a_log(ast.parse('open("trail.log", mode="a")'))
    elif plant == "caddy":
        caddy = tmp_path / "Caddyfile"
        caddy.write_text(cf.CADDYFILE.read_text(encoding="utf-8").replace("\tadmin off\n", "\tadmin off\n\tlog {\n\t\toutput stderr\n\t}\n", 1), encoding="utf-8")
        switches = cf.log_switches(reg, caddyfile=caddy)
    elif plant == "dropped":
        entries = [e for e in entries if e["written_by"] != "dt/api/store.py"]
    else:
        writers["dt/api/main.py"] = _writes_a_log(ast.parse('uvicorn.run("dt.api.main:app", log_config="logging.yaml")'))
    gaps = _log_gaps(entries, writers, switches)
    assert len(gaps) == 1 and {"sink": "dt/api/sessions.py", "caddy": "log is on", "dropped": "dt/api/store.py", "uvicorn": "dt/api/main.py"}[plant] in gaps[0]


def test_every_contract_operation_open_path_and_the_logout_route_falls_in_exactly_one_authorisation_family(reg_fresh):
    """V8.1.1 (#2111): each (method, path) of dt/api/openapi.yaml, each OPEN_PATHS GET and the back-channel logout POST matches one family."""
    reg, _ = reg_fresh
    ops = cf.operations()
    assert {("GET", "/docs"), ("POST", "/v1/session/backchannel-logout"), ("PATCH", "/v1/scenarios/runs/{run_id}")} <= ops
    assert cf.matrix_problems(reg["authorisation_matrix"], ops) == []
    text = cf.AUTH_MATRIX.read_text(encoding="utf-8")
    assert cf.matrix_text(text, reg) == text, "run dbt/catalogue_facts.py --write"
    assert "complian" not in text.lower()


def test_every_refusal_word_of_the_matrix_is_a_key_of_refusals_and_every_anchor_is_found_in_its_file(reg_fresh):
    reg, _ = reg_fresh
    words = cf.constant_keys("dt/api/app.py:REFUSALS")
    for f in reg["authorisation_matrix"]:
        for w in f["refusals"]:
            assert (w in words) if not w.endswith("*") else any(k.startswith(w[:-1]) for k in words), f"{f['family']}: {w} is no key of REFUSALS"
        for a in f.get("anchors", []):
            path, symbol = a.split(":")
            assert (REPO / path).is_file() and re.search(rf"\b{re.escape(symbol)}\b", (REPO / path).read_text(encoding="utf-8")), a


def test_the_patterns_match_one_segment_or_a_trailing_subtree_and_a_planted_route_needs_no_edit():
    assert cf.path_matches("/v1/scenarios/runs/{run_id}/**", "/v1/scenarios/runs/{run_id}")
    assert cf.path_matches("/v1/scenarios/runs/{run_id}/**", "/v1/scenarios/runs/{run_id}/stations/{key}/hourly")
    assert not cf.path_matches("/v1/stations/**", "/v1/station-statistics")
    assert cf.path_matches("/v1/lens/*", "/v1/lens/{lens}") and not cf.path_matches("/v1/lens/*", "/v1/lens/{lens}/frame")


@pytest.mark.parametrize("plant", ["unmatched", "dropped", "new-under-a-family"])
def test_the_authorisation_matrix_check_bites_an_unmatched_operation_and_a_dropped_family(reg_fresh, plant):
    reg, _ = reg_fresh
    families, ops = list(reg["authorisation_matrix"]), cf.operations()
    if plant == "unmatched":
        ops.add(("GET", "/v1/admin/users"))
    elif plant == "dropped":
        families = [f for f in families if f["family"] != "rename a scenario run"]
    else:
        ops.add(("GET", "/v1/scenarios/runs/{run_id}/summary"))
    problems = cf.matrix_problems(families, ops)
    want = {"unmatched": "GET /v1/admin/users matches 0", "dropped": "PATCH /v1/scenarios/runs/{run_id} matches 0"}.get(plant)
    assert problems == [] if want is None else len(problems) == 1 and want in problems[0]
    twice = cf.matrix_problems(families + [{"family": "copy", "paths": ["/v1/copy"], "methods": ["GET"]}], cf.operations())
    assert any(p.startswith("GET /v1/copy matches 2") for p in twice)


def test_the_check_names_a_stale_authorisation_matrix(tmp_path, monkeypatch, capsys):
    planted = tmp_path / "authorisation_matrix.md"
    planted.write_text(cf.AUTH_MATRIX.read_text(encoding="utf-8").replace("run-not-owned, ", "", 1), encoding="utf-8")
    monkeypatch.setattr(cf, "AUTH_MATRIX", planted)
    assert cf.main(["--check"]) == 1 and "authorisation_matrix.md is not what" in capsys.readouterr().err


def _session_rows(reg):
    return [line.strip("| ").split(" | ") for line in cf.session_block(reg) if line.startswith("| ") and not line.startswith("| Layer")]


def test_the_session_inventory_is_what_the_register_and_the_realm_produce_and_every_created_by_path_exists(reg_fresh):
    """V7.1.1 to V7.1.3 (#2134): four holders, the realm's periods read from the realm, no limiter today, and the page is current."""
    reg, _ = reg_fresh
    text = cf.SESSIONS.read_text(encoding="utf-8")
    assert cf.session_text(text, reg) == text, "run dbt/catalogue_facts.py --write"
    rows, realm = _session_rows(reg), _realm()
    assert len(rows) == len(reg["session_inventory"]) == 4
    assert rows[0][3] == f"{cf._period(realm['ssoSessionIdleTimeout'])} (the realm's ssoSessionIdleTimeout)"
    assert rows[0][4] == f"{cf._period(realm['ssoSessionMaxLifespan'])} (the realm's ssoSessionMaxLifespan)"
    assert rows[0][5] == cf.NO_SESSION_LIMIT and "authenticationFlows" not in realm
    for e in reg["session_inventory"]:
        assert (REPO / e["created_by"]).is_file(), e["created_by"]
    outside = text.split(cf.SESSIONS_BEGIN)[0] + text.split(cf.SESSIONS_END)[1]
    assert not re.search(r"\d{3,}", outside) and cf.NIST_LINE in text
    assert "86400" not in cf.REGISTER.read_text(encoding="utf-8").split("session_inventory:")[1]
    assert (cf._period(300), cf._period(3600), cf._period(45)) == ("5 minutes", "1 hour", "45 seconds")


@pytest.mark.parametrize("plant", ["idle", "limiter", "disabled"])
def test_a_planted_realm_changes_the_session_inventory_and_the_check_names_it(reg_fresh, tmp_path, monkeypatch, capsys, plant):
    reg, fresh = reg_fresh
    realm = _realm()
    if plant == "idle":
        realm["ssoSessionIdleTimeout"] = 1800
    else:
        realm["authenticatorConfig"] = [{"alias": "limit", "config": {"userRealmLimit": "3", "userClientLimit": "0", "behavior": "deny_new_session"}}]
        realm["authenticationFlows"] = [{"alias": "browser-limited", "authenticationExecutions": [
            {"authenticator": cf.SESSION_LIMITER, "authenticatorConfig": "limit", "requirement": "DISABLED" if plant == "disabled" else "REQUIRED"}]}]
    planted = tmp_path / "realm-pgdt.json"
    planted.write_text(json.dumps(realm), encoding="utf-8")
    preg = {**reg, "identity_provider": {**reg["identity_provider"], "realm": str(planted)}}
    row = _session_rows(preg)[0]
    if plant == "idle":
        assert row[3] == "30 minutes (the realm's ssoSessionIdleTimeout)"
    elif plant == "limiter":
        assert row[5].startswith("at most 3 per account in the realm") and "deny_new_session" in row[5]
    else:
        assert row[5] == cf.NO_SESSION_LIMIT
    monkeypatch.setattr(cf, "load", lambda: (preg, fresh))
    if plant != "disabled":
        assert cf.main(["--check"]) == 1 and "session_inventory.md is not what" in capsys.readouterr().err


def _crypto_rows(reg):
    return [line.strip("| ").split(" | ") for line in cf.crypto_block(reg) if line.startswith("| ") and not line.startswith("| Asset type")]


def _crypto_row(reg, use_starts):
    [row] = [r for r in _crypto_rows(reg) if r[1].startswith(use_starts)]
    return row


def test_the_crypto_inventory_is_what_the_register_the_realm_and_the_code_produce_and_every_used_in_path_exists(reg_fresh):
    """V11.1.2 (#2144): the page is current, each asset type is a CBOM one, each value is read, and the algorithms appear only in the block."""
    reg, _ = reg_fresh
    text = cf.CRYPTO.read_text(encoding="utf-8")
    assert cf.crypto_text(text, reg) == text, "run dbt/catalogue_facts.py --write"
    rows, realm = _crypto_rows(reg), _realm()
    assert len(rows) == len(reg["crypto_inventory"]) and {r[0] for r in rows} <= set(cf.CBOM_TYPES)
    tokens = ", ".join(cf._module_constant("dt/api/tokens.py:ALGORITHMS"))
    assert _crypto_row(reg, "the signature of a member's access token")[2] == f"{tokens} (dt/api/tokens.py ALGORITHMS)"
    [web] = [c for c in realm["clients"] if c["clientId"] == "pgdt-web"]
    assert _crypto_row(reg, "the sign-in")[2].startswith(f"pkce.code.challenge.method: {web['attributes']['pkce.code.challenge.method']} ")
    assert _crypto_row(reg, "the realm's demand for TLS")[2] == f"sslRequired: {realm['sslRequired']} (the realm)"
    assert _crypto_row(reg, "the realm's token signing key")[2] == cf.not_configured("Keycloak") and "org.keycloak.keys.KeyProvider" not in json.dumps(realm)
    for e in reg["crypto_inventory"]:
        for p in e["used_in"]:
            assert (REPO / p).is_file(), p
    outside = text.split(cf.CRYPTO_BEGIN)[0] + text.split(cf.CRYPTO_END)[1]
    assert not re.search(r"RS256|S256|sha256", outside, re.I)
    assert not re.search(r"RS256|S256\b", cf.REGISTER.read_text(encoding="utf-8").split("crypto_inventory:")[1])


@pytest.mark.parametrize("plant", ["algorithm", "pkce"])
def test_a_planted_algorithm_or_realm_changes_the_crypto_inventory_and_the_check_names_it(reg_fresh, tmp_path, monkeypatch, capsys, plant):
    reg, fresh = reg_fresh
    if plant == "algorithm":
        planted = tmp_path / "tokens.py"
        planted.write_text(re.sub(r"^ALGORITHMS = .*$", 'ALGORITHMS = ["ES256"]', (REPO / "dt/api/tokens.py").read_text(encoding="utf-8"), flags=re.M), encoding="utf-8")
        entries = [{**e, "setting": {"constant": f"{planted}:ALGORITHMS"}} if e["setting"] == {"constant": "dt/api/tokens.py:ALGORITHMS"} else e
                   for e in reg["crypto_inventory"]]
        preg = {**reg, "crypto_inventory": entries}
        assert _crypto_row(preg, "the signature of a member's access token")[2].startswith("ES256 (")
    else:
        realm = _realm()
        for c in realm["clients"]:
            c.get("attributes", {}).pop("pkce.code.challenge.method", None)
        planted = tmp_path / "realm-pgdt.json"
        planted.write_text(json.dumps(realm), encoding="utf-8")
        preg = {**reg, "identity_provider": {**reg["identity_provider"], "realm": str(planted)}}
        assert _crypto_row(preg, "the sign-in")[2] == cf.not_configured("Keycloak")
    monkeypatch.setattr(cf, "load", lambda: (preg, fresh))
    assert cf.main(["--check"]) == 1 and "crypto_inventory.md is not what" in capsys.readouterr().err


CRYPTO_CALL = re.compile(r"\b(hashlib|secrets|hmac|jwt)\.|\buuid\.uuid4\b|\bcrypto\.(getRandomValues|subtle)\b")


def test_every_file_of_the_api_and_the_web_page_that_uses_cryptography_is_in_the_crypto_inventory(reg_fresh):
    """Discovery (#2144): a call of hashlib, secrets, hmac, jwt, uuid.uuid4 or Web Crypto in a non-test file of dt/api or web/src is named in a row's used_in."""
    reg, _ = reg_fresh
    listed = {p for e in reg["crypto_inventory"] for p in e["used_in"]}
    found = {p.relative_to(REPO).as_posix() for root in ("dt/api", "web/src") for p in (REPO / root).rglob("*")
             if p.suffix in (".py", ".ts", ".tsx") and not (p.name.startswith("test_") or ".test." in p.name or {"__tests__", "tests", "test"} & set(p.parts))
             and CRYPTO_CALL.search(p.read_text(encoding="utf-8"))}
    assert found and sorted(found - listed) == []
    with pytest.raises(ValueError, match="is not called in"):
        cf._crypto_fact({"calls": "hmac.new"}, {}, ["dt/api/app.py"])


def test_the_limits_inventory_is_what_the_register_the_constants_and_the_caddyfile_produce(reg_fresh):
    """V2.1.3 and V15.1.3 (#2193): the page is current, every row and function is sound, and the page's prose holds no number."""
    reg, _ = reg_fresh
    text = cf.LIMITS.read_text(encoding="utf-8")
    assert cf.limit_text(text, reg) == text, "run dbt/catalogue_facts.py --write"
    assert cf.limit_problems(reg) == []
    limits, functions = cf.limit_inventory(reg)
    assert len(limits) == len(reg["limit_inventory"]) and len(functions) == len(reg["resource_demanding"]) >= 5
    assert {e["scope"] for e in reg["limit_inventory"]} <= set(cf.LIMIT_SCOPES)
    asvs = {r["req_id"] for r in csv.DictReader(cf.ASVS.read_text(encoding="utf-8").splitlines())}
    ids = {e["id"] for e in reg["limit_inventory"]}
    for e in reg["limit_inventory"]:
        assert all((REPO / p).exists() for p in e["enforced_by"]) and set(e["asvs"]) <= asvs, e["id"]
    for f in reg["resource_demanding"]:
        assert f["defences"] and set(f["defences"]) <= ids and set(f["asvs"]) <= asvs, f["function"]
    outside = text.split(cf.LIMITS_BEGIN)[0] + text.split(cf.LIMITS_END)[1]
    assert not re.search(r"\d", outside)
    zones = cf.caddy_zones()
    [public] = [r for r in limits if "zone api_public" in r[3]]
    assert public[3].startswith(f"{zones['api_public']['events'].split(':')[1].rstrip('}')} requests per ")


def test_every_limit_of_the_engine_the_api_and_the_gateway_has_exactly_one_row(reg_fresh):
    """Coverage (#2193): each module-level `_MAX` name of limits.py and dt/api (a tuple assignment's too), READ_STATEMENT_TIMEOUT_MS and each zone."""
    reg, _ = reg_fresh
    found = set()
    for path in [cf.ENGINE_LIMITS, *cf.API_ROOT.rglob("*.py")]:
        for m in re.finditer(r"^([A-Z][A-Z0-9_]*(?:, *[A-Z][A-Z0-9_]*)*)(?:: *[^=\n]+)? *=", path.read_text(encoding="utf-8"), re.M):
            found |= {f"{path.relative_to(REPO).as_posix()}:{n.strip()}" for n in m[1].split(",")
                      if re.search(r"_MAX$|_MAX_", n.strip()) or n.strip() == "READ_STATEMENT_TIMEOUT_MS"}
    assert found == cf.code_limits() and "dt/api/routes/scenarios.py:RUNS_PAGE_MAX" in found
    rows = [e["value"] for e in reg["limit_inventory"] if isinstance(e["value"], dict)]
    for ref in found:
        assert rows.count({"constant": ref}) == 1, ref
    for zone in cf.caddy_zones():
        assert rows.count({"caddy_zone": zone}) == 1, zone
    assert set(cf.caddy_zones()) >= {"api_public", "api_write", "api_read"}


def test_each_engine_row_reads_the_value_the_engine_imports(reg_fresh):
    reg, _ = reg_fresh
    import pddt_scenarios.limits as limits
    engine = cf.ENGINE_LIMITS.relative_to(REPO).as_posix()
    refs = [e["value"]["constant"] for e in reg["limit_inventory"] if isinstance(e["value"], dict) and e["value"].get("constant", "").startswith(engine + ":")]
    assert refs
    for ref in refs:
        assert cf._module_constant(ref) == getattr(limits, ref.split(":")[1]), ref


@pytest.mark.parametrize("plant", ["constant", "zone"])
def test_a_planted_limit_the_inventory_does_not_list_fails_the_check(reg_fresh, tmp_path, monkeypatch, capsys, plant):
    if plant == "constant":
        planted = tmp_path / "limits.py"
        planted.write_text(cf.ENGINE_LIMITS.read_text(encoding="utf-8") + "\nPLANTED_MAX = 1\n", encoding="utf-8")
        monkeypatch.setattr(cf, "ENGINE_LIMITS", planted)
        want = "pddt_scenarios/limits.py:PLANTED_MAX is in 0 limit_inventory rows"
    else:
        planted = tmp_path / "Caddyfile"
        zone = "\t\t\t\tzone planted {\n\t\t\t\t\tkey {client_ip}\n\t\t\t\t\twindow 1m\n\t\t\t\t\tevents 1\n\t\t\t\t}\n"
        planted.write_text(cf.CADDYFILE.read_text(encoding="utf-8").replace("rate_limit {\n", "rate_limit {\n" + zone, 1), encoding="utf-8")
        monkeypatch.setattr(cf, "CADDYFILE", planted)
        assert cf.caddy_zones()["planted"] == {"key": "{client_ip}", "window": "1m", "events": "1"}
        want = "planted is in 0 limit_inventory rows"
    assert cf.main(["--check"]) == 1 and want in capsys.readouterr().err


def test_the_limit_check_names_a_wrong_scope_path_asvs_id_or_defence(reg_fresh):
    reg, _ = reg_fresh
    first = {**reg["limit_inventory"][0], "scope": "tenant", "enforced_by": ["dt/api/nowhere.py"], "asvs": ["V99.1.1"]}
    preg = {**reg, "limit_inventory": [first, *reg["limit_inventory"][1:]],
            "resource_demanding": [{"function": "a read", "defences": ["LIM-99"], "asvs": ["V15.1.3"]}]}
    problems = " | ".join(cf.limit_problems(preg))
    for want in ("scope 'tenant'", "dt/api/nowhere.py does not exist", "V99.1.1 is not an ASVS", "the defence LIM-99 is not a limit id"):
        assert want in problems


def test_the_constant_reader_evaluates_integer_arithmetic_and_tuple_assignments_and_reads_no_call(tmp_path):
    module = tmp_path / "m.py"
    module.write_text('BASE = 10\nA, B = 20, "x"\nC = BASE ** 2 - 2 * A // 4\nD = len("ab")\nE = (D + 1)\nF = "a" + "b"\n', encoding="utf-8")
    assert (cf._module_constant(f"{module}:A"), cf._module_constant(f"{module}:B"), cf._module_constant(f"{module}:C")) == (20, "x", 90)
    for name in ("D", "E", "F", "G"):
        with pytest.raises(ValueError):
            cf._module_constant(f"{module}:{name}")
    assert cf._module_constant("dt/api/tokens.py:ALGORITHMS") == ast.literal_eval(cf._constant_node("dt/api/tokens.py", "ALGORITHMS"))

