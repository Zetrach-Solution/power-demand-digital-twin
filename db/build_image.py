"""Build db/Dockerfile for one PostgreSQL major, its base image and digest taken from db/base_images.json (#786). A module, not a program: the entry
point that needs the images builds them through it (the entry-point hook (`no-new-entry-point` in .pre-commit-config.yaml) admits no new runnable script).

The major upgrade rehearsal builds the three images it runs, then rehearses (RUNBOOK, "Major upgrade rehearsal"):

    python db/pub/restore_drill.py --pgbackrest <stanza> --container <container> --upgrade-to 18 --build \
      --upgrade-image pgdt-pg-upgrade:16-to-18 --new-image pgdt-postgis-h3:18-3.7-h3.4.2.3-pgbackrest<v>

rehearsal_commands names them, in order: the 18 server image (db/Dockerfile's last stage, tagged as the new image without its `-pgbackrest<v>`
suffix: pgdt-postgis-h3:18-3.7-h3.4.2.3), the `upgrade` target with both majors' binaries (--upgrade-image), and db/pgbackrest/Dockerfile on the 18
server image (--new-image). A plain `docker build -f db/Dockerfile db/` is the 18 image (pgdt-pubdb's): the Dockerfile's defaults are the table's
"18" entry; the 16 image of the warehouse of record is built here with PG_MAJOR=16 (dev_database.py, `command("16", tag)`). Every
build here is --no-cache, so a cached layer never stands in for a package source that has gone away."""
import json
import pathlib
import re
import shlex
import subprocess

DB = pathlib.Path(__file__).resolve().parent
TABLE = DB / "base_images.json"
PGBACKREST = DB / "pgbackrest"
DIGEST = re.compile(r"sha256:[0-9a-f]{64}")
NEW_IMAGE = re.compile(r"(?P<server>[^\s@:]+:[^\s@:]+?)-pgbackrest[0-9A-Za-z_.-]*")   # <server image>-pgbackrest<v>, db/pgbackrest/Dockerfile's tag
BUILD_TIMEOUT = 2 * 3600                         # seconds for one `docker build --no-cache`


def base_image(major: str, table: pathlib.Path = TABLE) -> str:
    """`<image>@sha256:<64 hex>` of `major` in the table. A missing major, or a digest that is not 64 hex or is all zeros, is refused."""
    entries = json.loads(table.read_text(encoding="utf-8"))
    if major not in entries:
        raise SystemExit(f"{table.name} has no entry for PostgreSQL {major} (it has {', '.join(sorted(entries))})")
    image, digest = entries[major]["image"], entries[major]["digest"]
    if not DIGEST.fullmatch(digest) or set(digest.removeprefix("sha256:")) == {"0"}:
        raise SystemExit(f"{table.name}: the digest of PostgreSQL {major} is not a real sha256 digest: {digest}")
    if "@" in image or ":" not in image:
        raise SystemExit(f"{table.name}: the image of PostgreSQL {major} is not <name>:<tag> with no digest: {image}")
    return f"{image}@{digest}"


def build_args(major: str, table: pathlib.Path = TABLE) -> list[str]:
    """The --build-arg pairs of `major`: PG_MAJOR and BASE_IMAGE."""
    return ["--build-arg", f"PG_MAJOR={major}", "--build-arg", f"BASE_IMAGE={base_image(major, table)}"]


def command(major: str, tag: str, target: str | None = None) -> list[str]:
    """`docker build` of db/Dockerfile for `major`, tagged `tag`, at `target` (the last stage when None)."""
    return ["docker", "build", "--no-cache", *build_args(major), *(["--target", target] if target else []),
            "-t", tag, "-f", str(DB / "Dockerfile"), str(DB)]


def pgbackrest_command(base: str, tag: str) -> list[str]:
    """`docker build` of db/pgbackrest/Dockerfile on the server image `base`, tagged `tag`."""
    return ["docker", "build", "--no-cache", "--build-arg", f"BASE={base}", "-t", tag, "-f", str(PGBACKREST / "Dockerfile"), str(PGBACKREST)]


def server_tag(major: str, new_image: str) -> str:
    """The server image under the pgBackRest image `new_image`: its tag without the `-pgbackrest<v>` suffix, which must start with the major
    (pgdt-postgis-h3:18-3.7-h3.4.2.3-pgbackrest<v> gives pgdt-postgis-h3:18-3.7-h3.4.2.3). Any other name is refused."""
    m = NEW_IMAGE.fullmatch(new_image)
    if not m or not m["server"].split(":", 1)[1].startswith(f"{major}-"):
        raise SystemExit(f"the new image {new_image} is not <name>:{major}-<versions>-pgbackrest<v>, so the {major} server image under it has no tag to build")
    return m["server"]


def rehearsal_commands(major: str, upgrade_image: str, new_image: str) -> list[list[str]]:
    """The builds of the major upgrade rehearsal, in order: the `major` server image, the `upgrade` target tagged `upgrade_image`, and the pgBackRest
    layer on the server image tagged `new_image`."""
    server = server_tag(major, new_image)
    return [command(major, server), command(major, upgrade_image, "upgrade"), pgbackrest_command(server, new_image)]


def build(commands: list[list[str]], timeout: int = BUILD_TIMEOUT) -> None:
    """Run each `docker build` in order, its command line printed first and its output on the console (each build prints the versions it
    installed). The first that fails stops the rest, naming it."""
    for cmd in commands:
        print("$ " + shlex.join(cmd), flush=True)
        r = subprocess.run(cmd, timeout=timeout)
        if r.returncode != 0:
            raise SystemExit(f"docker build of {cmd[cmd.index('-t') + 1]} failed (exit {r.returncode})")
