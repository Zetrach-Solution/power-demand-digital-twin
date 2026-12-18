"""The files on the `english-only` hook's exclude list (.pre-commit-config.yaml) are held to the language rule exactly, as the old ratchet held them.

pygrep cannot read a marker, so a listed file is not read by the hook; this test reads it instead, with the grammar of governance/lint_ratchet.py
(deleted by #878; its classify_lines and ja_copy_fence_lines, copied here). In a listed file every Japanese or Chinese character (kana, CJK
ideographs, halfwidth katakana) sits on an allowed line, and the number of marked characters does not rise above MARKED, the old baseline's
`markers` section. An allowed line is:
  * a line carrying `cjk-ok: <class>`, the class one of CLASSES (an unknown class allows nothing);
  * a line between a `cjk-ok-begin: <class>` line and a later `cjk-ok-end` line (a begin that shares its line with an end, or has no later end,
    allows nothing: the marker fails closed);
  * in docs/product/copy/ and docs/product/claims/ only, a line of a fenced block whose nearest preceding non-blank line begins `JA UI copy`,
    the fences included; only a bare closing fence closes it. Those lines are allowed by rule and not counted.
The rule is absolute (the project lead's ruling before publication): no unmarked character in any file, and marking makes allowed characters
visible, it never hides new ones. MARKED names every listed file, so a change to one selects this test (governance/contract_scope.py). A file
leaves MARKED with its line in the exclude list (a listed file that is gone is skipped until then: agents cannot edit that list, #962); a count is lowered when its characters go, and raised only by a reviewed change to this file
(governance/policies/roles.yaml: tier full). The test is written without a CJK character: samples are built from code points.
"""
import re

import pytest
from test_precommit_hooks import CJK, ENGLISH, RETIRED_WORD, ROOT, listed

CLASSES = ("ja-ui", "source-term", "data", "professor")
MARK = re.compile(r"cjk-ok:\s*(?:" + "|".join(CLASSES) + r")(?![\w-])")
BEGIN = re.compile(r"cjk-ok-begin:\s*(?:" + "|".join(CLASSES) + r")(?![\w-])")
END = "cjk-ok-end"
JA_COPY_DIRS = ("docs/product/copy/", "docs/product/claims/")
JA_COPY_INTRO = re.compile(r"^\s*(?:#+\s*)?JA UI copy(?![\w-])")


def ja_copy_fence_lines(lines):
    """Indexes of the lines inside a fenced block whose nearest preceding non-blank line begins with `JA UI copy` (the fence lines included)."""
    out, i = set(), 0
    while i < len(lines):
        if JA_COPY_INTRO.match(lines[i]):
            j = i + 1
            while j < len(lines) and not lines[j].strip():
                j += 1
            if j < len(lines) and lines[j].lstrip().startswith("```"):
                end = None
                for k in range(j + 1, len(lines)):
                    if lines[k].lstrip().startswith("```"):
                        end = k if lines[k].strip() == "```" else None      # an opening fence (```bash) means unclosed
                        break
                if end is not None:
                    out.update(range(j, end + 1))
                    i = end + 1
                    continue
        i += 1
    return out


def classify(text, path):
    """([1-based numbers of the lines with an unmarked CJK character], marked CJK characters) of a text at `path`."""
    lines = text.splitlines()
    allowed = ja_copy_fence_lines(lines) if path.startswith(JA_COPY_DIRS) else set()
    block, i = set(), 0
    while i < len(lines):
        if BEGIN.search(lines[i]) and END not in lines[i]:
            end = next((j for j in range(i + 1, len(lines)) if END in lines[j]), None)
            if end is not None:
                block.update(range(i, end + 1))
                i = end + 1
                continue
        i += 1
    bad, marked = [], 0
    for idx, line in enumerate(lines):
        if idx in allowed or not CJK.search(line):
            continue
        if idx in block or MARK.search(line):
            marked += len(CJK.findall(line))
        else:
            bad.append(idx + 1)
    return bad, marked


# Marked CJK characters per listed file: governance/lint_baseline.json's `markers` at the merge base of #878, and 0 for the copy documents whose
# Japanese is all in `JA UI copy` blocks (#878 moved them to the hook's list, whose files pygrep cannot read). A count may fall; it may not rise.
MARKED = {
    ".claude/skills/japanese-doc-style/SKILL.md": 275,
    "db/init/02_schemas.sql": 150,
    "db/init/03_roles.sql": 79,
    "db/init/04_metadata_catalog.sql": 97,
    "db/init/05_tables_public_data.sql": 221,
    "/".join(("db", "init", f"06_tables_{RETIRED_WORD}_data.sql")): 232,        # the retired name built from parts, as the hooks read this file
    "db/init/08_tables_digital_twin.sql": 53,
    "db/migrate_000_schema_migrations.sql": 155,
    "db/migrate_001_tepco_etl.sql": 88,
    "db/migrate_002_flow_measured.sql": 71,
    "db/migrate_003_estimated_demand_fy2024.sql": 118,
    "db/migrate_004_kyushu_datefix.sql": 52,
    "db/migrate_005_tepco_fy2023_rescue.sql": 105,
    "db/migrate_006_station_features.sql": 95,
    "db/migrate_008_year_agnostic_demand.sql": 73,
    "db/migrate_009_msm_site.sql": 91,
    "db/migrate_010_smartmeter_proprietary.sql": 304,
    "db/migrate_013_archive_legacy_estimates.sql": 28,
    "db/migrate_014_revert_013_ssot_partitions.sql": 42,
    "db/migrate_020_metric_full_year_window.sql": 160,
    "db/migrate_026_grid_registry.sql": 10,
    "db/migrate_028_usage_and_truth_membership.sql": 230,
    "db/migrate_029_flow_input_hold.sql": 96,
    "docs/ACCURACY.md": 8,
    "docs/BACKLOG.md": 8,
    "docs/charter/PROJECT_CHARTER.md": 4,
    "docs/charter/roles/estimation-scientist.md": 4,
    "docs/charter/roles/lead-assistant.md": 8,
    "docs/charter/roles/platform-engineer.md": 4,
    "docs/decisions/0016-scores-on-the-validation-side-and-a-standing-validator.md": 4,
    "docs/decisions/0020-sensitivity-and-role-are-separate.md": 25,
    "docs/knowledge/project_dt_backlog.md": 2,
    "docs/knowledge/project_macro_constraint.md": 4,
    "docs/knowledge/project_methodology.md": 8,
    "docs/knowledge/project_national_unification.md": 39,
    "docs/knowledge/project_stage2_accuracy.md": 18,
    "docs/method_v65/haihen_demand_pipeline_v65.md": 8,
    "docs/product/claims/validation-account.md": 0,
    "docs/product/claims/validation-account.tpl.md": 0,
    "docs/product/copy/account.md": 0,
    "docs/product/copy/area-lines.md": 0,
    "docs/product/copy/claims.md": 0,
    "docs/product/copy/data-platform.md": 0,
    "docs/product/copy/development-preview.md": 0,
    "docs/product/copy/freshness.md": 0,
    "docs/product/copy/grid-page.md": 0,
    "docs/product/copy/grid-web.md": 0,
    "docs/product/copy/headroom.md": 0,
    "docs/product/copy/hourly-lead-view.md": 0,
    "docs/product/copy/register-sources.md": 0,
    "docs/product/copy/register.md": 0,
    "docs/product/copy/shell.md": 6,
    "docs/product/copy/station-card.md": 0,
    "docs/product/copy/workbench-controls.md": 0,
    "docs/product/copy/workbench.md": 0,
    "docs/product/proposals/grid-0.2.0.md": 66,
    "dt/calib/p0_phantom_lf.py": 31,            # moved to dt/training/ (#1255); the key moves with its exclude line in .pre-commit-config.yaml
    "dt/calib/p5_station_lf.py": 8,
    "dt/calib/p7_hourshape_tepco.py": 3,
    "dt/core/naming.py": 95,
    "dt/core/purify.py": 8,
    "dt/engine/estimate/v6_5/engine.py": 58,
    "dt/foundation/build_canonical_roster.py": 829,
    "dt/foundation/build_capacity_crosswalk.py": 187,
    "dt/foundation/build_fit_regional.py": 263,
    "dt/foundation/build_isj_chomoku.py": 18,
    "dt/foundation/build_mesh_grid_national.py": 79,
    "dt/foundation/build_pv_com_mesh.py": 82,
    "dt/foundation/build_v5r_reconciled.py": 162,
    "dt/foundation/compute_pv_regional_fy2024.py": 43,
    "dt/foundation/fetch_fit_national.py": 295,
    "dt/foundation/hc_engine.py": 31,
    "dt/foundation/keitozu_far_solve.py": 35,
    "dt/foundation/keitozu_integrate.py": 6,
    "dt/foundation/p4_hokuriku_repair.py": 6,
    "dt/foundation/pv1_haihen_alloc.py": 14,
    "dt/foundation/reaggregate_fit_dc.py": 151,
    "dt/foundation/tepco_amatrix_build.py": 30,
    "dt/foundation/tepco_amatrix_kcl.py": 30,
    "dt/foundation/tepco_far_resolve_v2.py": 9,
    "dt/grid/features.py": 48,
    "dt/grid/jis_mesh.py": 20,
    "dt/grid/rebuild_mesh_1km.py": 24,
    "dt/ingest/ingest_area_jukyu.py": 44,
    "dt/ingest/ingest_census_mesh_national.py": 20,
    "dt/ingest/ingest_chugoku_capacity.py": 34,
    "dt/ingest/ingest_chugoku_syscapa.py": 51,
    "dt/ingest/ingest_climate_mesh_national.py": 13,
    "dt/ingest/ingest_dwelling_mesh.py": 46,
    "dt/ingest/ingest_econ_mesh_national.py": 24,
    "dt/ingest/ingest_egc_voltage.py": 33,
    "dt/ingest/ingest_fit_setsubi_national.py": 16,
    "dt/ingest/ingest_flow_measured_fy2024.py": 67,
    "dt/ingest/ingest_flow_measured_rest.py": 94,
    "dt/ingest/ingest_flow_measured_tepco.py": 28,
    "dt/ingest/ingest_kansai_official_roster.py": 33,
    "dt/ingest/ingest_landuse_mesh_national.py": 16,
    "dt/ingest/ingest_matsuo_capacity.py": 21,
    "dt/ingest/ingest_meti_fy2024.py": 145,
    "dt/ingest/ingest_official_syscapa.py": 89,
    "dt/ingest/ingest_tepco_yosochoryu.py": 14,
    "dt/publish/grid_platform.py": 55,
    "dt/publish/register_page.py": 90,
    "dt/publish/station_card.py": 50,
    "dt/validate/coverage_reconcile.py": 144,
    "dt/validate/gen_val_daily_fy2024.py": 8,
    "dt/validate/stage2_monthly_blend.py": 45,
    "dt/validate/station_scores.py": 18,
    "dt/validate/t2_capture.py": 110,
    "dt/validate/tepco_tier1_fullyear_validate.py": 41,
    "dt/validate/tier_notes.py": 235,
    "dt/validate/truth_completeness.py": 9,
    "dt/validate/uncertainty_band.py": 6,
    "governance/empty_key_ledger.txt": 27,
    "orchestration/freshness.py": 96,
    "pipelines/sync_canonical.py": 83,
    "tests/unit/test_compute_pv_regional.py": 45,
    "tests/unit/test_db_client.py": 2,
    "tests/unit/test_empty_keys.py": 30,
    "tests/unit/test_engine_row_order.py": 144,
    "tests/unit/test_freshness.py": 57,
    "tests/unit/test_grid_features.py": 49,
    "tests/unit/test_grid_platform.py": 159,
    "tests/unit/test_hourly_export.py": 24,
    "tests/unit/test_ingest_official_syscapa.py": 107,
    "tests/unit/test_migrate_029.py": 8,
    "tests/unit/test_naming.py": 176,
    "tests/unit/test_persist_registry.py": 10,
    "tests/unit/test_purify.py": 34,
    "tests/unit/test_register_municipality_sources.py": 58,
    "tests/unit/test_register_page.py": 42,
    "tests/unit/test_retired_daily_labels.py": 47,
    "tests/unit/test_roster_build_guard.py": 33,
    "tests/unit/test_stage2_blend_rows.py": 47,
    "tests/unit/test_station_card.py": 38,
    "tests/unit/test_station_scores.py": 49,
    "tests/unit/test_tier_notes.py": 37,
    "tests/unit/test_truth_completeness.py": 24,
    "web/e2e/accuracyPanel.spec.ts": 9,
    "web/e2e/header-signin.spec.ts": 11,
    "web/e2e/headroom.spec.ts": 36,
    "web/e2e/headroomStrip.spec.ts": 10,
    "web/e2e/inspectorProfile.spec.ts": 14,
    "web/e2e/integrity.spec.ts": 9,
    "web/e2e/mapCredit.spec.ts": 5,
    "web/e2e/method.spec.ts": 8,
    "web/e2e/nationalLabels.spec.ts": 4,
    "web/e2e/placeNames.spec.ts": 12,
    "web/e2e/sources.spec.ts": 12,
    "web/e2e/stationGrid.spec.ts": 22,
    "web/e2e/strings-only.spec.ts": 41,
    "web/e2e/timeMode.spec.ts": 24,
    "web/src/data/fixture.ts": 109,
    "web/src/i18n/plural.test.ts": 26,
    "web/src/lib/credit.test.ts": 18,
    "web/src/lib/datasets.test.ts": 10,
    "web/src/lib/time.test.ts": 28,
    "web/src/lib/time.ts": 10,
    "web/src/regions/headroom/NoValueCount.test.tsx": 15,
    "web/src/regions/headroom/NoValueDemand.test.tsx": 14,
}

LISTED = listed(ENGLISH, 5)


def test_the_table_names_exactly_the_listed_files():
    assert set(MARKED) == set(LISTED), {"listed, not in MARKED": sorted(set(LISTED) - set(MARKED)),
                                        "in MARKED, not listed": sorted(set(MARKED) - set(LISTED))}


@pytest.mark.parametrize("path", LISTED)
def test_a_listed_file_has_no_unmarked_cjk_and_no_more_marked_cjk_than_its_count(path):
    if not (ROOT / path).is_file():         # gone: its exclude line is stale, test_precommit_hooks warns, and the Lead prunes it with its count
        pytest.skip(f"{path} is gone: its exclude line is stale")
    bad, marked = classify((ROOT / path).read_text(encoding="utf-8", errors="replace"), path)
    assert not bad, f"{path}: unmarked Japanese or Chinese on lines {bad[:20]}: compose it in English, or mark an allowed line (`cjk-ok: <class>`)"
    assert marked <= MARKED.get(path, 0), f"{path}: {marked} marked CJK characters, {MARKED.get(path, 0)} allowed: marking never makes room for new ones"


W = "".join(chr(c) for c in (0x65E5, 0x672C, 0x8A9E))          # three ideographs
K = "".join(chr(c) for c in (0xFF8A, 0xFF9D))                  # two halfwidth katakana


@pytest.mark.parametrize("text, path, want", [
    (f"x = 1\n# {W}\n", "dt/x.py", ([2], 0)),
    (f"# {W}  cjk-ok: ja-ui\n", "dt/x.py", ([], 3)),
    (f"-- {W} {K} cjk-ok: source-term\n", "db/x.sql", ([], 5)),
    (f"# {W}  cjk-ok: japanese\n", "dt/x.py", ([1], 0)),                                     # an unknown class allows nothing
    (f"# {W}  cjk-ok: ja-ui-extra\n", "dt/x.py", ([1], 0)),
    (f"-- cjk-ok-begin: data\n'{W}',\n'{K}',\n-- cjk-ok-end\n{W}\n", "db/x.sql", ([5], 5)),
    (f"-- cjk-ok-begin: data cjk-ok-end\n'{W}',\n", "db/x.sql", ([2], 0)),                   # begin and end on one line: nothing
    (f"-- cjk-ok-begin: data\n'{W}',\n", "db/x.sql", ([2], 0)),                              # no end: nothing
    (f"JA UI copy:\n\n```\n{W}\n```\n{K}\n", "docs/product/copy/a.md", ([6], 0)),
    (f"## JA UI copy\n```\n{W}\n```\n", "docs/product/claims/a.md", ([], 0)),
    (f"JA UI copy:\n```\n{W}\n```\n", "docs/product/a.md", ([3], 0)),                        # only the two copy folders
    (f"JA UI copy:\n```\n{W}\n```bash\n", "docs/product/copy/a.md", ([3], 0)),               # an opening fence does not close it
    (f"JA UI copy:\ntext\n```\n{W}\n```\n", "docs/product/copy/a.md", ([4], 0)),             # the fence must follow the intro line
    (f"JA UI copyright\n```\n{W}\n```\n", "docs/product/copy/a.md", ([3], 0)),
])
def test_the_marker_grammar_is_the_old_ratchet_s(text, path, want):
    assert classify(text, path) == want
