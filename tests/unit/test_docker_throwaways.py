"""No container this repository's jobs start leaves an anonymous volume behind (issue 815): the images of the databases declare VOLUME
/var/lib/postgresql/data, so every container of one gets an anonymous volume of the database's size unless `docker run --rm` or `docker rm -v`
removes it with the container. Read from the code: every `docker run` under the folders below has `--rm`, but for the labelled throwaways of
EXEMPT, whose file removes them with their volumes; and every `docker rm` of a throwaway written as a literal argument list has `-v`."""
import ast
import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[2]
FOLDERS = ("conf/deploy", "orchestration", "governance", "db")
# A file whose `docker run` has no --rm (a container that must outlive its stop to be read, or a drill that keeps its copy for inspection) and the
# text by which it removes that container with its anonymous volumes.
EXEMPT = {
    "db/pub/restore_drill.py": '"docker", "rm", "-f", "-v"',
    "governance/safe_start_docker_selftest.ps1": "& $docker rm -f -v",
}
SHELL_RUN = re.compile(r"""(?:docker(?:\.exe)?|\$docker)["']?\s+run\b""")


def files(*suffixes):
    for folder in FOLDERS:
        for path in sorted((ROOT / folder).rglob("*")):
            if path.suffix in suffixes and "archive" not in path.parts and ".venv" not in path.parts:
                yield path.relative_to(ROOT).as_posix(), path.read_text(encoding="utf-8", errors="replace")


def word(node):
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Name):
        return node.id
    if isinstance(node, ast.Attribute):
        return node.attr
    return None


def python_calls(text):
    """(verb, [words], literal) for each docker call of `run` or `rm` in a Python file: `[docker, "run", ...]`, `docker("run", ...)`, `host.docker("rm", ...)`,
    and the scaler's own `["run", "--...", ...]`; `literal` when the list begins with the string "docker" (a throwaway's own subprocess call)."""
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, (ast.List, ast.Tuple)):
            nodes = [*node.elts]
        elif isinstance(node, ast.Call):
            nodes = [node.func, *node.args]
        else:
            continue
        seq = [word(e) for e in nodes]
        if len(seq) > 1 and isinstance(nodes[1], ast.Constant) and seq[1] in ("run", "rm") and "docker" in str(seq[0]).lower():
            yield seq[1], seq, isinstance(nodes[0], ast.Constant)
        elif isinstance(node, ast.List) and len(seq) > 1 and seq[0] == "run" and str(seq[1]).startswith("--"):
            yield "run", seq, False


def test_every_docker_run_removes_its_container_with_its_volumes():
    found, missing = 0, []
    for rel, text in files(".py"):
        for verb, seq, _ in python_calls(text):
            if verb == "run":
                found += 1
                if "--rm" not in seq and rel not in EXEMPT:
                    missing.append(f"{rel}: {' '.join(str(w) for w in seq[:8])}")
    for rel, text in files(".sh", ".ps1", ".yaml", ".yml"):
        for line in text.splitlines():
            code = line.strip()
            if code.startswith("#") or (rel.endswith((".yaml", ".yml")) and not code.startswith("Exec")) or not SHELL_RUN.search(code):
                continue
            found += 1
            if not re.search(r"\s--rm\b", code) and rel not in EXEMPT:
                missing.append(f"{rel}: {code[:120]}")
    assert found >= 15, found                                                 # the scan sees the runs it is meant to see
    assert not missing, "docker run without --rm (an anonymous volume outlives the container):\n" + "\n".join(missing)


def test_a_throwaway_removed_by_name_goes_with_its_anonymous_volumes():
    missing = [f"{rel}: {' '.join(str(w) for w in seq)}" for rel, text in files(".py") for verb, seq, literal in python_calls(text)
               if verb == "rm" and literal and not {"-v", "--volumes"} & set(seq)]
    assert not missing, "docker rm without -v keeps the image's anonymous volume, even of a --rm container:\n" + "\n".join(missing)


def test_each_exempt_file_removes_its_throwaways_with_their_volumes():
    for rel, removal in EXEMPT.items():
        assert removal in (ROOT / rel).read_text(encoding="utf-8"), rel
