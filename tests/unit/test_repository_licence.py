"""The repository's own licence: LICENSE is the PolyForm Shield License 1.0.0 text as published, with its required notices, NOTICE names the
licensor, the licensing contact, the ten-year fallback and the vendored code, and both package manifests point at the Shield licence (decision 0057).

The dependencies' licences are judged by GitHub's dependency review on every pull request (.github/workflows/supply_chain.yml).
"""

import hashlib
import json
import pathlib
import re
import subprocess
import tomllib

ROOT = pathlib.Path(__file__).resolve().parents[2]


def test_license_is_the_polyform_shield_text_unchanged_with_its_required_notices():
    # Git stores the file with LF endings; a Windows checkout may write CRLF, so the text is compared with LF endings
    raw = (ROOT / "LICENSE").read_bytes().replace(b"\r\n", b"\n")
    text = raw.decode("utf-8")
    head, sep, _ = text.partition("# PolyForm Shield License 1.0.0")
    assert sep, "the licence text is missing"
    # exactly two lines above the licence, nothing that could change its terms: the required notice and the line of business
    # (without that line, a product the licensor has stopped providing could be competed with: Discontinued Products)
    lines = head.split("\n")
    assert len(lines) == 5 and lines[1] == lines[3] == lines[4] == "", lines  # notice, blank, line of business, two blanks
    assert re.fullmatch(r"Required Notice: Copyright 2026 \S.* \(https://github\.com/Zetrach-Solution\)", lines[0]), lines[0]
    assert lines[2].startswith("Licensor Line of Business: Distribution-grid digital twins"), lines[2]
    # compared whole with NOTICE's copy, so nothing can be appended to it unseen
    assert lines[2] in (ROOT / "NOTICE").read_text(encoding="utf-8").replace("\r\n", "\n").split("\n"), "NOTICE repeats the line"
    # the licence itself, byte for byte as published by polyformproject/polyform-licenses, branch 1.0.0 at commit
    # a2316cfa35d3 (decision 0057)
    body = raw[raw.index(b"# PolyForm Shield License 1.0.0"):]
    assert hashlib.sha256(body).hexdigest() == "56328093d57c87dcf2811ddcc824caf2723a07ffc332e6fbe4f9f108a2893a91"


def test_notice_names_the_project_the_licensor_the_contact_the_fallback_and_the_vendored_code():
    text = (ROOT / "NOTICE").read_text(encoding="utf-8")
    holder = re.match(r"Required Notice: Copyright 2026 (.+) \(https://", (ROOT / "LICENSE").read_text(encoding="utf-8")).group(1)
    assert text.startswith(f"Power Demand Digital Twin (PDDT)\nCopyright 2026 {holder}\n"), "NOTICE names the licensor LICENSE names"
    assert "In short; LICENSE governs" in text
    assert "PolyForm Shield License 1.0.0" in text and "Licensor Line of Business:" in text
    assert "ten consecutive years" in text and "Apache License, Version 2.0" in text
    for vendored in (
        "MapLibre GL JS 3.6.2, BSD-3-Clause",
        "deck.gl 8.9.35, MIT",
        "contracts/odcs/standard/odcs-json-schema-v3.0.2.json",
        "Open Data Contract Standard JSON Schema v3.0.2, Apache-2.0",
    ):
        assert vendored in text
    # each vendored library's licence is reproduced whole, with its copyright line, as both licences require of a redistribution
    assert "LICENSE.txt of github.com/maplibre/maplibre-gl-js at tag v3.6.2, verbatim:" in text
    assert "Copyright (c) 2023, MapLibre contributors" in text and "Copyright (c) 2020, Mapbox" in text
    assert "LICENSE of github.com/visgl/deck.gl at tag v8.9.35, verbatim:" in text and "Copyright Vis.gl contributors." in text
    assert "The above copyright notice and this permission notice shall be included in" in text
    # NOTICE names exactly the vendored files that are tracked: a library that leaves takes its entry with it
    listed = subprocess.run(["git", "ls-files", "output/vendor"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    vendor = {line.rsplit("/", 1)[-1] for line in listed.split()}
    assert vendor == {"maplibre.js", "maplibre.css", "deckgl.min.js"}, vendor
    assert all(f"output/vendor/{name}" in text for name in vendor) and "Leaflet" not in text
    # one address only: the licensing contact the project lead chose (decision 0057), written in NOTICE and nowhere else here
    assert len(re.findall(r"[\w.+-]+@[\w.-]+\.\w+", text)) == 1


def test_both_manifests_point_at_the_shield_licence():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert project["license"] == "LicenseRef-PolyForm-Shield-1.0.0"
    assert json.loads((ROOT / "web" / "package.json").read_text(encoding="utf-8"))["license"] == "SEE LICENSE IN ../LICENSE"
