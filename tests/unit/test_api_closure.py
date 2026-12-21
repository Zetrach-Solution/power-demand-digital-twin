"""conf/deploy/api_closure.py (the API image's derivation of what it holds, Zetrach-Solution/power-grid-dt-history#1649): what needs no network and no Docker.

The image build itself is the proof that the packages download against the lock's hashes; these tests hold the derivation and the Dockerfile to what the repository says today,
so a new import the lock lacks, a host path in the Dockerfile or a base image that floats is caught here and not on the host that builds the release.
"""

import pathlib
import re
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "conf" / "deploy"))
import api_closure as ac  # noqa: E402

LOCK = ac.parse_lock((REPO / "requirements_lock.txt").read_text(encoding="utf-8"))
DOCKERFILE = (REPO / "conf" / "deploy" / "api.Dockerfile").read_text(encoding="utf-8")
DOCKERIGNORE = (REPO / "conf" / "deploy" / "api.Dockerfile.dockerignore").read_text(encoding="utf-8")
AC_SOURCE = (REPO / "conf" / "deploy" / "api_closure.py").read_text(encoding="utf-8")


def test_the_lock_is_read_with_its_own_lines_and_hashes():
    pin = LOCK["fastapi"]
    assert re.fullmatch(r"\d+(\.\d+)*", pin["version"]) and pin["lines"][0].startswith("fastapi==")
    assert all(line.strip().startswith("--hash=sha256:") for line in pin["lines"][1:]) and len(pin["lines"]) >= 2
    assert LOCK["pyyaml"] and "pyyaml" in LOCK and ac.norm("PyYAML") == "pyyaml" and ac.norm("typing_extensions") == "typing-extensions"


def test_a_sample_lock_gives_one_pin_per_distribution():
    bs, nl = chr(92), chr(10)
    lines = ["# header", "alpha==1.0 " + bs, "    --hash=sha256:aa " + bs, "    --hash=sha256:bb", "Beta_Two==2.0 ; sys_platform == 'win32' " + bs, "    --hash=sha256:cc"]
    pins = ac.parse_lock(nl.join(lines) + nl)
    assert sorted(pins) == ["alpha", "beta-two"] and pins["alpha"]["version"] == "1.0" and len(pins["alpha"]["lines"]) == 3


def test_the_apis_imports_reach_the_repository_files_it_needs_and_nothing_of_the_engine():
    files, third = ac.import_closure(REPO, ac.ENTRY)
    assert {"dt/api/main.py", "dt/api/app.py", "dt/api/store.py", "dt/core/seal.py", "dt/disclosure/__init__.py"} <= set(files)
    assert not [f for f in files if f.startswith(("dt/engine/", "dt/foundation/", "dt/validate/", "dt/training/", "governance/", "pipelines/"))]
    assert {"fastapi", "psycopg", "jwt", "yaml"} <= set(third)


def test_the_closure_carries_the_scenario_spec_and_its_modification_types_and_no_model_code():
    """The write route validates its body with pddt_scenarios.spec.ScenarioSpec; the modification types are entries through the root pyproject's entry-point
    group. The engine, the lake, the job, the tracking and the published base case never enter the API image (decision 0081 point 5.2)."""
    files, third = ac.import_closure(REPO, ac.ENTRY)
    src = "packages/scenario-engine/src/pddt_scenarios/"
    wanted = ("spec", "limits", "contract", "base_case", "d1_added_pv", "d2_added_load", "d3_added_storage")
    assert {f"{src}{m}.py" for m in wanted} <= set(files)
    assert not [f for f in files if f.startswith(src) and f.removeprefix(src) in ("engine.py", "lake.py", "job.py", "tracking.py", "pub_source.py")]
    assert {"pydantic", "numpy", "rfc8785"} <= set(third) and not {"mlflow", "pyiceberg"} & set(third)
    assert all(LOCK[n]["lines"] for n in ("pydantic", "numpy", "rfc8785", "setuptools"))


def test_the_scenario_modules_are_written_at_their_import_path(tmp_path):
    ac.copy_files(REPO, tmp_path, ["packages/scenario-engine/src/pddt_scenarios/spec.py", "dt/api/app.py"])
    assert (tmp_path / "pddt_scenarios" / "spec.py").is_file() and (tmp_path / "dt" / "api" / "app.py").is_file()
    assert not (tmp_path / "packages").exists()


def test_the_builder_registers_the_entry_points_from_the_repositorys_own_wheel():
    code = "\n".join(line for line in DOCKERFILE.splitlines() if not line.lstrip().startswith("#"))
    builder = code.split("AS runtime", 1)[0]
    assert "-r /out/build-requirements.txt" in builder and "--require-hashes" in builder and '"build-requirements.txt", ["setuptools"]' in AC_SOURCE
    assert "pip wheel --no-deps --no-build-isolation --no-index" in builder and ".dist-info /out/site/" in builder
    assert "import pddt_scenarios.spec" in builder.split("pip wheel", 1)[1]
    assert not re.search(r"(?m)^(RUN|COPY)[^\n]*(METADATA|entry_points\.txt)", code), "no hand-written .dist-info"


def test_every_third_party_import_of_the_api_has_a_line_in_the_lock():
    """The drift guard: a new import in dt/api without a lock entry fails here with the name, as it would fail the image build."""
    _, third = ac.import_closure(REPO, ac.ENTRY)
    roots = ac.distributions_for(third, LOCK)
    assert {"fastapi", "uvicorn", "psycopg", "psycopg-binary", "pyjwt", "pyyaml"} <= roots


def test_an_import_with_no_lock_entry_stops_and_names_it(tmp_path):
    (tmp_path / "dt" / "api").mkdir(parents=True)
    (tmp_path / "dt" / "__init__.py").write_text("")
    (tmp_path / "dt" / "api" / "__init__.py").write_text("")
    (tmp_path / "dt" / "api" / "main.py").write_text("import zzz_not_locked\n")
    _, third = ac.import_closure(tmp_path, ["dt.api.main"])
    assert third == ["zzz_not_locked"]
    with pytest.raises(SystemExit, match="zzz_not_locked"):
        ac.distributions_for(third, LOCK)


def test_a_lazy_import_inside_a_function_is_followed(tmp_path):
    (tmp_path / "dt").mkdir()
    (tmp_path / "dt" / "__init__.py").write_text("")
    (tmp_path / "dt" / "a.py").write_text("def f():\n    from dt import b\n    import yaml\n")
    (tmp_path / "dt" / "b.py").write_text("X = 1\n")
    files, third = ac.import_closure(tmp_path, ["dt.a"])
    assert files == ["dt/__init__.py", "dt/a.py", "dt/b.py"] and third == ["yaml"]


def test_the_requirements_of_a_wheel_follow_their_markers_and_leave_extras_out():
    meta = "Name: x\nRequires-Dist: starlette>=0.40\nRequires-Dist: pydantic>=2 ; python_version >= '3.8'\nRequires-Dist: colorama ; sys_platform == 'nonexistent'\nRequires-Dist: orjson ; extra == 'all'\nRequires-Python: >=3.9\n"
    assert ac.requires_of(meta) == ["starlette", "pydantic"]


def test_the_closure_follows_requirements_through_the_metadata_and_stops_on_one_the_lock_lacks():
    pins = {"a": {}, "b": {}, "c": {}}
    meta = {"a": "Requires-Dist: b\n", "b": "Requires-Dist: c\nRequires-Dist: a\n", "c": ""}
    assert ac.closure({"a"}, pins, meta.__getitem__) == ["a", "b", "c"]
    meta["c"] = "Requires-Dist: ghost\n"
    with pytest.raises(SystemExit, match="c needs ghost"):
        ac.closure({"a"}, pins, meta.__getitem__)


def test_the_closure_holds_what_pyjwt_needs_to_verify_rs256_and_what_that_needs():
    """PyJWT lists cryptography as an optional extra, so no import and no required dependency reaches it; without it every valid token is refused inside the image (MissingCryptographyError).
    The names are read from the installed PyJWT's own metadata, so a change in what its crypto extra asks for is seen here."""
    from importlib import metadata

    pins = LOCK
    wanted = {ac.norm(re.split(r"[ ;<>=!~(\[]", line.strip(), maxsplit=1)[0]) for line in (metadata.requires("pyjwt") or []) if "extra == " in line and "crypto" in line}
    assert wanted, "PyJWT has no crypto extra to read"
    _files, third = ac.import_closure(REPO, ac.ENTRY)
    roots = ac.distributions_for(third, pins)
    held = ac.closure(roots, pins, lambda name: metadata.distribution(name).read_text("METADATA"))
    assert wanted <= set(held), wanted - set(held)
    assert {"cryptography", "cffi", "pycparser"} <= set(held)
    assert all(n in pins and pins[n]["lines"] for n in ("cryptography", "cffi", "pycparser")), "each is locked with its hashes"


def test_the_dockerfile_signs_and_verifies_an_rs256_token_with_what_the_builder_installed():
    code = "\n".join(line for line in DOCKERFILE.splitlines() if not line.lstrip().startswith("#"))
    builder = code.split("AS runtime", 1)[0]
    assert builder.index("pip install") < builder.index("algorithm='RS256'") and "PYTHONPATH=/out/site" in builder and "jwt.decode" in builder


def test_the_data_files_the_api_reads_by_path_are_in_the_repository():
    found = ac.data_files(REPO)
    assert {"governance/policies/disclosure.yaml", "docs/key_numbers.json", "dt/api/openapi.yaml", "dt/api/register_sources.json"} <= set(found)


def test_the_checks_catalogue_starts_from_the_images_files_alone(tmp_path):
    """/v1/checks reads its catalogue at the API's start (check_result.expected()), and a module loaded by its file path is invisible to the
    import closure. Run it from a copy of the image's /app: the closure's files and data files only, the repository off sys.path. On
    2026-12-10 check_result.py began to load governance/host_tasks.py by path and staging's API stopped at its start (FileNotFoundError)."""
    import subprocess
    import sys

    files, _ = ac.import_closure(REPO, ac.ENTRY)
    app = tmp_path / "app"
    ac.copy_files(REPO, app, list(files) + list(ac.data_files(REPO)))
    code = f"import sys; sys.path.insert(0, {str(app)!r}); import dt.publish.check_result as c; assert c.expected()"
    r = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=tmp_path, timeout=120)
    assert r.returncode == 0, r.stderr[-1500:]
    assert not (app / "governance" / "as_app.py").exists(), "the image carries no GitHub tool"


def test_the_dockerfile_pins_the_base_by_digest_installs_with_hashes_and_holds_no_host_path():
    refs = re.findall(r"^FROM (\S+) AS \w+$", DOCKERFILE, re.M)
    assert len(refs) == 2 and len(set(refs)) == 1, refs                                      # both stages name the same reference
    assert all(re.fullmatch(r"\S+:[\w.-]+@sha256:[0-9a-f]{64}", r) for r in refs), refs       # name:tag@sha256:<digest>, the form Dependabot raises (#799)
    assert refs[0].startswith("mirror.gcr.io/library/python:3.12-slim@sha256:"), refs
    assert "--require-hashes" in DOCKERFILE and "--no-index" in DOCKERFILE and "api_closure.py --out" in DOCKERFILE
    code = "\n".join(line for line in DOCKERFILE.splitlines() if not line.lstrip().startswith("#"))
    bs = chr(92)
    assert not re.search("(?<![A-Za-z])[A-Za-z]:[/" + bs + bs + "]|/Users/|/home/|" + bs + ".venv", code)
    assert "USER 10001" in code and '"--host", "0.0.0.0", "--port", "8000"' in code and "dt.api.main:app" in code
    assert re.search(r"^PYTHONPATH|ENV PYTHONPATH", code, re.M) and "EXPOSE 8000" in code
    assert "COPY requirements_lock.txt" in code                                             # the lock is the only dependency file the image reads


def test_the_audit_folder_is_made_for_the_server_user_before_the_user_is_set():
    """A named volume mounted at /audit takes the owner and mode of the image's folder the first time: without the folder the volume is root-owned, the access record
    is not writable (dt.disclosure.audit_problem) and the member series export answers 503 while the stack looks healthy (the Validator's run of the image, Zetrach-Solution/power-grid-dt-history#1656)."""
    code = "\n".join(line for line in DOCKERFILE.splitlines() if not line.lstrip().startswith("#"))
    runtime = code.split("AS runtime", 1)[1]
    uid = re.search(r"useradd [^\n]*--uid (\d+)", runtime).group(1)
    make = re.search(r"^RUN mkdir /audit && chown (\d+):(\d+) /audit && chmod (\d+) /audit$", runtime, re.M)
    assert make and make.group(1) == uid == make.group(2), "the folder belongs to the user the server runs as"
    assert int(make.group(3), 8) & 0o700 == 0o700 and not int(make.group(3), 8) & 0o007, "the user can write it and others cannot read it"
    assert runtime.index("mkdir /audit") < runtime.index("USER " + uid), "made while still root, before USER"


def test_the_build_context_is_an_allowlist():
    lines = [ln.strip() for ln in DOCKERIGNORE.splitlines() if ln.strip() and not ln.startswith("#")]
    assert lines[0] == "*" and "!dt/" in lines and "!requirements_lock.txt" in lines
    assert not [ln for ln in lines if ln.startswith("!") and any(w in ln for w in ("secret", ".env", "data/", "web/"))]


def test_every_path_the_builder_copies_is_let_into_the_build_context():
    # the context starts from `*`: a COPY whose source no `!` line lets back in stops the build with "not found" (slice 1 of 0079)
    allowed = [ln.strip()[1:].rstrip("/") for ln in DOCKERIGNORE.splitlines() if ln.strip().startswith("!")]
    sources = [ln.split()[1] for ln in DOCKERFILE.splitlines() if ln.startswith("COPY ") and "--from=" not in ln]
    missing = [s for s in sources if not any(s == a or s.startswith(a + "/") or a.startswith(s + "/") for a in allowed)]
    assert sources and not missing, missing
