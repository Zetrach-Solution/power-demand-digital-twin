"""The web image's Dockerfile (Zetrach-Solution/power-grid-dt-history#1649): what must hold for one image to serve every origin and to build without reaching anywhere but the pinned registries.
Nothing here runs docker: the glyph preparation script runs against a stub of it. The build itself was run and its result is in the pull request that added the file."""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO / "governance"))
import contract_scope  # noqa: E402

DOCKERFILE = (REPO / "conf" / "gateway" / "Dockerfile.web").read_text(encoding="utf-8")
PREPARE = (REPO / "conf" / "gateway" / "prepare_glyphs.sh").read_text(encoding="utf-8")
IGNORE = (REPO / "conf" / "gateway" / "Dockerfile.web.dockerignore").read_text(encoding="utf-8").splitlines()


TAG_AND_DIGEST = re.compile(r"\S+:[\w.-]+@sha256:[0-9a-f]{64}")      # name:tag@sha256:<digest>: the form Dependabot reads and raises (#799)


def froms():
    """Each FROM line's image and its stage name ('' for the final stage)."""
    return re.findall(r"^FROM (\S+)(?: AS (\w+))?$", DOCKERFILE, flags=re.M)


def test_every_base_image_is_written_literally_with_tag_and_digest():
    images = dict((stage, image) for image, stage in froms())
    assert set(images) == {"node", "build", "caddy", ""}
    assert not re.search(r"^ARG \w*IMAGE=", DOCKERFILE, re.M) and "${" not in "".join(images.values())
    for stage, ref in images.items():
        assert re.fullmatch(r"mirror\.gcr\.io/library/[a-z]+:[\w.-]+@sha256:[0-9a-f]{64}", ref), (stage, ref)
        assert TAG_AND_DIGEST.fullmatch(ref), (stage, ref)


def test_the_build_names_no_origin_and_never_downloads_the_glyphs():
    env = DOCKERFILE.split("ENV ", 1)[1].split("RUN ", 1)[0]
    assert "PGDT_GLYPHS=offline" in env
    for name in ("VITE_API_URL", "VITE_OIDC_AUTHORITY", "VITE_BASEMAP_PMTILES_URL"):
        value = re.search(name + r"=(\S+)", env).group(1)
        assert value.startswith("/"), (name, value)          # a path, resolved against the page's origin when it runs
    assert "https://localhost" not in DOCKERFILE and not re.search(r"https?://\d", DOCKERFILE)     # no origin by name or by address


def test_the_python_layer_is_installed_with_hashes_and_stays_in_the_builder():
    assert "--require-hashes -r requirements_lock.txt" in DOCKERFILE
    final = DOCKERFILE.rsplit("\nFROM mirror.gcr.io/library/caddy:", 1)[1]
    assert "COPY --from=build /src/web/dist /srv/web" in final and "/opt/venv" not in final


def test_the_shipped_caddy_is_built_by_xcaddy_with_the_caddyfile_modules_each_pinned():
    """#1131: the Caddyfile's `rate_limit` and `jwtauth` exist only in a Caddy built with their modules. The builder is the official image of the same Caddy minor as the final
    stage, the Caddy version is named, and each module carries an exact version (a release tag or a Go pseudo-version, never a branch or `latest`)."""
    images = dict((stage, image) for image, stage in froms())
    assert images["caddy"].startswith("mirror.gcr.io/library/caddy:2.11-builder-alpine@") and images[""].startswith("mirror.gcr.io/library/caddy:2.11-alpine@")
    build = re.search(r"^RUN xcaddy build (v2\.11\.\d+) \\\n(.*?)(?=\n\n)", DOCKERFILE, re.M | re.S)
    assert build and "--output /usr/bin/caddy" in build.group(2), "the caddy stage does not build a named Caddy version into /usr/bin/caddy"
    mods = dict(re.findall(r"--with (\S+)@(\S+)", build.group(2)))
    assert set(mods) == {"github.com/mholt/caddy-ratelimit", "github.com/ggicci/caddy-jwt"}, mods
    for mod, version in mods.items():
        assert re.fullmatch(r"v\d+\.\d+\.\d+(-0\.\d{14}-[0-9a-f]{12})?", version), (mod, version)
    final = DOCKERFILE.rsplit("\nFROM mirror.gcr.io/library/caddy:", 1)[1]
    assert "COPY --from=caddy /usr/bin/caddy /usr/bin/caddy" in final


def test_the_glyphs_come_in_as_a_named_build_context_kept_out_of_the_main_one():
    assert "COPY --from=glyphs . web/public/glyphs/NotoSansJP-Regular/" in DOCKERFILE
    assert "web/public/glyphs" in IGNORE


def test_the_glyph_preparation_uses_the_same_node_image_and_the_manifest():
    assert "AS node" in PREPARE and "Dockerfile.web" in PREPARE
    assert "fetch-glyphs.mjs" in PREPARE and "glyphs.manifest.json" in PREPARE


SH = shutil.which("sh") or next((p for p in ("C:/Program Files/Git/usr/bin/sh.exe", "/bin/sh") if os.path.exists(p)), None)
STUBS = {
    # docker: `info` prints the security options the test names; `run` keeps its arguments and writes one glyph file into the bind mount, as the node image would.
    "docker": '#!/bin/sh\nhere="$(dirname "$0")"\ncase "$1" in\n  info) printf "%s\\n" "$FAKE_SECURITY" ;;\n'
              '  run) printf "%s\\n" "$@" > "$here/run.argv"\n'
              '       while [ $# -gt 0 ]; do [ "$1" = -v ] && mount="${2%:/w}"; shift; done\n'
              '       mkdir -p "$mount/public/glyphs/NotoSansJP-Regular" && printf x > "$mount/public/glyphs/NotoSansJP-Regular/0-255.pbf" ;;\n'
              '  *) exit 9 ;;\nesac\n',
    "uname": '#!/bin/sh\nprintf "%s\\n" "$FAKE_UNAME"\n',
    "id": '#!/bin/sh\ncase "$1" in -u) echo 1001 ;; -g) echo 118 ;; *) exit 9 ;; esac\n',
}


def run_prepare(tmp_path, uname, security):
    """prepare_glyphs.sh, copied into a scratch repository with web/scripts, run with docker, uname and id stubbed ahead of the real ones on PATH."""
    repo, stubs, out = tmp_path / "repo", tmp_path / "stubs", tmp_path / "glyphs"
    (repo / "conf" / "gateway").mkdir(parents=True)
    (repo / "web" / "scripts").mkdir(parents=True)
    (repo / "web" / "scripts" / "fetch-glyphs.mjs").write_text("// stand-in\n", encoding="utf-8")
    shutil.copy(REPO / "conf" / "gateway" / "prepare_glyphs.sh", repo / "conf" / "gateway" / "prepare_glyphs.sh")
    node = dict((stage, image) for image, stage in froms())["node"]
    (repo / "conf" / "gateway" / "Dockerfile.web").write_text(f"# node\nFROM {node} AS node\n\nFROM python AS build\n", encoding="utf-8", newline="\n")
    stubs.mkdir()
    for name, body in STUBS.items():
        (stubs / name).write_text(body, encoding="utf-8", newline="\n")
        (stubs / name).chmod(0o755)
    env = dict(os.environ, PATH=str(stubs) + os.pathsep + os.environ["PATH"], FAKE_UNAME=uname, FAKE_SECURITY=security)
    done = subprocess.run([SH, (repo / "conf" / "gateway" / "prepare_glyphs.sh").as_posix(), out.as_posix()], capture_output=True, text=True, env=env)
    assert done.returncode == 0, done.stderr
    assert [p.name for p in out.iterdir()] == ["0-255.pbf"] and "glyph folder ready: 1 files" in done.stdout
    argv = (stubs / "run.argv").read_text(encoding="utf-8").splitlines()
    assert argv[-3:] == [node, "node", "scripts/fetch-glyphs.mjs"]           # the node image is the one the Dockerfile's node stage names
    return argv


@pytest.mark.skipif(SH is None, reason="no POSIX sh")
def test_on_rootful_linux_docker_the_glyph_container_runs_as_the_invoking_user(tmp_path):
    # #823: on a GitHub-hosted runner the node image ran as root, its files came out owned by root and the runner user's cleanup could not remove them.
    argv = run_prepare(tmp_path, "Linux", "[name=apparmor name=seccomp,profile=builtin name=cgroupns]")
    assert argv[:6] == ["run", "--rm", "--user", "1001:118", "-e", "HOME=/tmp"]


@pytest.mark.skipif(SH is None, reason="no POSIX sh")
@pytest.mark.parametrize("uname, security", [("Linux", "[name=seccomp,profile=builtin name=rootless name=cgroupns]"),   # rootless: root in the container is this user
                                             ("MINGW64_NT-10.0-26200", "")])                                          # Docker Desktop under Git Bash
def test_where_the_daemon_already_maps_ownership_to_the_user_the_glyph_container_takes_no_user(tmp_path, uname, security):
    argv = run_prepare(tmp_path, uname, security)
    assert argv[:3] == ["run", "--rm", "-v"] and "--user" not in argv


# The build's inputs (#2074). `npm run build` type-checks every file its tsconfig includes and every file those reach, excluded or not; on 2026-12-24 three What-if tests
# importing tests/fixtures/ broke the image build after every pull request check had passed (#1970). The unit job installs no web/node_modules, so the compiler's own
# list (`tsc --listFilesOnly`) is not there to ask: the subset of TypeScript's rules web/ uses (`extends` of a file, `include`, `exclude`, `paths`) and of BuildKit's
# .dockerignore matching is read statically, and a tsconfig key outside that subset fails the test rather than being skipped. Vite's `?raw`/`?url` imports, which tsc
# does not list, are followed too.
COMPILED = (".ts", ".tsx", ".mts", ".cts")                                  # what `include` picks up without allowJs
RESOLVED = (".ts", ".tsx", ".d.ts", ".mts", ".js", ".mjs", ".json")         # the extensions a specifier without one is tried with, then /index.*
SPECIFIER = re.compile(r"""\b(?:import|export)\s[^'";]*?\bfrom\s*['"]([^'"]+)['"]|\b(?:import|require)\s*\(?\s*['"]([^'"]+)['"]""")
REFERENCE = re.compile(r"""^\s*///\s*<reference\s+path\s*=\s*['"]([^'"]+)['"]""", re.M)
CODE = re.compile(r"""("(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*'|`(?:\\.|[^`\\\n])*`)|//[^\n]*|/\*.*?\*/""", re.S)   # a string kept, a comment dropped; one line each, so a misread stays on it
UNREAD = ("files", "references")                                            # tsconfig keys that add build inputs the reader below does not follow


def specifiers(text):
    """The module specifiers a file names: triple-slash path references, then import, export … from, import() and require() outside comments."""
    return REFERENCE.findall(text) + [m.group(1) or m.group(2) for m in SPECIFIER.finditer(CODE.sub(lambda m: m.group(1) or " ", text))]


def matches(rel, pat):
    """True when a glob (`**` any folders, `*` and `?` within one name), or a folder it names, matches the slash-separated path `rel`: TypeScript's include and
    exclude and BuildKit's .dockerignore read a pattern the same way."""
    rx = re.escape(pat.strip("/").removeprefix("./")).replace(r"\*\*/", "(?:.*/)?").replace(r"\*\*", ".*").replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
    parts = rel.split("/")
    return any(re.fullmatch(rx, "/".join(parts[:i])) for i in range(1, len(parts) + 1))


def tsconfig(path):
    """include and exclude (each with the folder it is relative to), the `paths` base and `paths` of a tsconfig, `extends` followed; a key of the child replaces the parent's."""
    cfg = json.loads(path.read_text(encoding="utf-8"))
    unread = [k for k in UNREAD if k in cfg] + (["compilerOptions.allowJs"] if cfg.get("compilerOptions", {}).get("allowJs") else [])
    assert not unread, f"{path.name} sets {unread}: the build-input reader does not follow them, so it cannot vouch for the image's build context"
    if "extends" in cfg:
        assert isinstance(cfg["extends"], str) and cfg["extends"].startswith("."), f"{path.name} extends {cfg['extends']!r}: only a relative tsconfig file is followed"
    out = tsconfig((path.parent / cfg["extends"]).resolve()) if "extends" in cfg else {"include": (path.parent, ["**/*"]), "base": path.parent}
    out.update({key: (path.parent, cfg[key]) for key in ("include", "exclude") if key in cfg})
    opts = cfg.get("compilerOptions", {})
    if "baseUrl" in opts or "paths" in opts:
        out["base"] = (path.parent / opts.get("baseUrl", ".")).resolve()
    out["paths"] = opts.get("paths", out.get("paths", {}))
    return out


def resolve(spec, importer, cfg):
    """The file a module specifier names, or None for one the image's `npm ci` provides (a package, a `virtual:` id). A relative one that names no file comes back as is."""
    spec = spec.split("?", 1)[0]
    if spec.startswith(("./", "../")):
        cands = [importer.parent / spec]
    else:
        cands = [cfg["base"] / t.replace("*", spec[len(k) - 1:], 1) for k, ts in cfg["paths"].items() if k.endswith("*") and spec.startswith(k[:-1]) for t in ts]
    for c in cands:
        js = [c.with_suffix(e) for e in (".ts", ".tsx", ".mts")] if c.suffix in (".js", ".mjs") else []
        for f in [c, *(c.with_name(c.name + e) for e in RESOLVED), *(c / ("index" + e) for e in RESOLVED), *js]:
            if f.is_file():
                return f.resolve()
    return cands[0] if cands else None


def build_inputs(root, entry=None):
    """({repository-relative path: (importer, specifier), or None for a file the tsconfig includes}, [specifiers that resolve to no file]): what `tsc -p <entry>` in
    `scripts.build` of web/package.json reads. `entry`, a tsconfig relative to web/, replaces the one the script names."""
    web = root / "web"
    if entry is None:
        m = re.search(r"\btsc\b[^&|;]*?\s-p\s+(\S+)", json.loads((web / "package.json").read_text(encoding="utf-8"))["scripts"]["build"])
        assert m, "scripts.build of web/package.json runs no `tsc -p <tsconfig>`: the build's type-checked files cannot be read"
        entry = m.group(1)
    cfg = tsconfig((web / entry).resolve())
    (inc_dir, include), (exc_dir, exclude) = cfg["include"], cfg.get("exclude", (web, []))

    def excluded(f):
        return f.is_relative_to(exc_dir) and any(matches(f.relative_to(exc_dir).as_posix(), p) for p in exclude)

    found = set()
    for d, dirs, names in os.walk(inc_dir):
        dirs[:] = [x for x in dirs if x != "node_modules"]                  # what TypeScript leaves out of `include` by default
        for n in names:
            rel = (pathlib.Path(d) / n).relative_to(inc_dir).as_posix()
            if n.endswith(COMPILED) and any(matches(rel, p) for p in include):
                found.add((pathlib.Path(d) / n).resolve())
    reached = {f: None for f in sorted(found) if not excluded(f)}
    work, missing = list(reached), []
    while work:
        f = work.pop()
        if not f.name.endswith(COMPILED + (".js", ".mjs")):
            continue
        for spec in specifiers(f.read_text(encoding="utf-8")):
            target = None if spec.startswith("virtual:") else resolve(spec, f, cfg)
            if target is None:
                continue
            if not target.is_file():
                missing.append(f"{f.relative_to(root).as_posix()} imports {spec!r}, which resolves to no file")
            elif target not in reached:
                reached[target] = (f, spec)
                work.append(target)
    return {f.relative_to(root).as_posix() if f.is_relative_to(root) else f.as_posix(): why for f, why in reached.items()}, missing


def ignored(rel, patterns):
    """True when a .dockerignore pattern (`matches`; the last pattern that matches decides, and `!` re-includes) leaves `rel` out."""
    hit = False
    for pat in (p.strip() for p in patterns):
        if pat and not pat.startswith("#") and matches(rel, pat.lstrip("!")):
            hit = not pat.startswith("!")
    return hit


def outside_the_image(root, entry=None, extra=()):
    """The build inputs (build_inputs, and `extra`: the Python the build runs) that the build stage of conf/gateway/Dockerfile.web does not copy, one message each."""
    dockerfile = (root / "conf" / "gateway" / "Dockerfile.web").read_text(encoding="utf-8")
    ignore = (root / "conf" / "gateway" / "Dockerfile.web.dockerignore").read_text(encoding="utf-8").splitlines()
    stage = re.search(r"^FROM \S+ AS build\n(.*?)(?=^FROM |\Z)", dockerfile, re.M | re.S).group(1)
    sources = [s.rstrip("/") for line in re.findall(r"^COPY (?!--from)(.+)$", stage, re.M) for s in line.split()[:-1] if not s.startswith("--")]
    files, problems = build_inputs(root, entry)
    files.update({f: None for f in extra if f not in files})
    for f, why in sorted(files.items()):
        if ignored(f, ignore) or not any(f == s or f.startswith(s + "/") for s in sources):
            problems.append((f"{why[0].relative_to(root).as_posix()} imports {why[1]!r}: " if why else "") + f"{f} is a build input that Dockerfile.web does not copy")
    return problems


def test_every_file_npm_run_build_compiles_or_imports_is_copied_into_the_build_stage():
    python = contract_scope.front_end_inputs(REPO)
    assert "*unreadable*" not in python
    assert outside_the_image(REPO, extra=python) == []


def test_the_full_tsconfig_would_have_caught_the_fixture_imports_of_1970():
    problems = outside_the_image(REPO, entry="tsconfig.json")
    assert len(problems) == 3 and all(re.search(r"imports '\.\./\.\./\.\./\.\./tests/fixtures/scenario_\w+\.json': tests/fixtures/", p) for p in problems), problems


def _web(tmp_path, files):
    """A repository with a web/ the image copies whole, web/tsconfig.build.json as the repository's, and `files`."""
    tree = {"conf/gateway/Dockerfile.web": "FROM node AS build\nCOPY web/ web/\n", "conf/gateway/Dockerfile.web.dockerignore": "**/node_modules\n",
            "web/package.json": '{"scripts": {"build": "tsc -p tsconfig.build.json --noEmit && vite build"}}',
            "web/tsconfig.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["src/*"]}}, "include": ["src"]}',
            "web/tsconfig.build.json": '{"extends": "./tsconfig.json", "include": ["src"], "exclude": ["**/*.test.ts"]}', "tests/fixtures/x.json": "{}", **files}
    for f, text in tree.items():
        (tmp_path / f).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / f).write_text(text, encoding="utf-8")
    return tmp_path


def test_an_app_file_importing_a_fixture_outside_the_context_fails_and_names_the_path(tmp_path):
    problems = outside_the_image(_web(tmp_path, {"web/src/regions/a.ts": 'import x from "../../../tests/fixtures/x.json";\n'}))
    assert problems == ["web/src/regions/a.ts imports '../../../tests/fixtures/x.json': tests/fixtures/x.json is a build input that Dockerfile.web does not copy"]


def test_an_excluded_test_importing_the_fixture_passes_but_an_app_file_reaching_it_through_one_fails(tmp_path):
    root = _web(tmp_path, {"web/src/a.test.ts": 'import x from "../../tests/fixtures/x.json";\n', "web/src/a.ts": "export const a = 1;\n"})
    assert outside_the_image(root) == []
    (root / "web" / "src" / "a.ts").write_text('export { x } from "./a.test";\n', encoding="utf-8")
    assert [p.split(":")[1].strip() for p in outside_the_image(root)] == ["tests/fixtures/x.json is a build input that Dockerfile.web does not copy"]


def test_the_alias_and_a_raw_query_resolve_and_a_relative_specifier_that_names_no_file_fails(tmp_path):
    root = _web(tmp_path, {"web/src/a.ts": 'import t from "@/b.txt?raw";\nimport { c } from "@/c";\nimport "react";\n', "web/src/b.txt": "x",
                           "web/src/c/index.ts": 'export * from "./gone";\n', "web/package.json": '{"scripts": {"build": "vite build"}}'})
    with pytest.raises(AssertionError, match="no `tsc -p"):
        build_inputs(root)
    files, missing = build_inputs(root, "tsconfig.build.json")
    assert {"web/src/b.txt", "web/src/c/index.ts"} <= set(files) and missing == ["web/src/c/index.ts imports './gone', which resolves to no file"]


def test_a_require_and_a_triple_slash_reference_are_followed_and_an_import_inside_a_comment_is_not(tmp_path):
    # the targets lie outside `include: ["src"]`, so only following the specifier brings them in; a commented-out import would name a missing file
    root = _web(tmp_path, {"web/src/a.ts": '/// <reference path="../types/r.d.ts" />\nconst q = require("../lib/q");\n// import x from "./gone1";\n'
                                          '/* import("./gone2") */\nconst u = "https://x/*"; import "../lib/after";\n',
                           "web/types/r.d.ts": "", "web/lib/q.ts": "", "web/lib/after.ts": ""})
    files, missing = build_inputs(root)
    assert set(files) == {"web/src/a.ts", "web/types/r.d.ts", "web/lib/q.ts", "web/lib/after.ts"} and missing == []


def test_a_star_stays_within_one_folder_as_in_typescript_and_a_doubled_star_crosses_folders(tmp_path):
    root = _web(tmp_path, {"web/src/a.test.ts": "", "web/src/deep/b.test.ts": "",
                           "web/tsconfig.build.json": '{"extends": "./tsconfig.json", "include": ["src/**/*"], "exclude": ["src/*.test.ts"]}'})
    assert set(build_inputs(root)[0]) == {"web/src/deep/b.test.ts"}


@pytest.mark.parametrize("cfg", ['{"extends": "./tsconfig.json", "files": ["src/a.ts"]}', '{"extends": "./tsconfig.json", "references": [{"path": "./x"}]}',
                                 '{"extends": "@tsconfig/strictest/tsconfig.json"}', '{"compilerOptions": {"allowJs": true}}'])
def test_a_tsconfig_key_the_reader_does_not_follow_fails_rather_than_being_skipped(tmp_path, cfg):
    with pytest.raises(AssertionError, match="does not follow|only a relative"):
        build_inputs(_web(tmp_path, {"web/tsconfig.build.json": cfg}))
