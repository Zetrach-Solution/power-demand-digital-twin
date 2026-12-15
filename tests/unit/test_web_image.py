"""The web image's Dockerfile (Zetrach-Solution/power-grid-dt-history#1649): what must hold for one image to serve every origin and to build without reaching anywhere but the pinned registries.
Nothing here runs docker: the glyph preparation script runs against a stub of it. The build itself was run and its result is in the pull request that added the file."""
import os
import pathlib
import re
import shutil
import subprocess

import pytest

REPO = pathlib.Path(__file__).resolve().parents[2]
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
