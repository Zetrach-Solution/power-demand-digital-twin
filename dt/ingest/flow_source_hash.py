"""The full sha256 of a raw flow file, from the bytes on disk, checked against data/MANIFEST.yaml.

Every flow loader records `source_sha256` for each row. Six of ten utilities recorded nothing and the
others a 12-hex prefix copied from a ledger (the FY2024 loader even read that ledger from a path that
no longer exists in this repository). The value must come from the file as it is read, and it must be
the file the repository says it expects: data/MANIFEST.yaml is the committed fingerprint of data/.
So a loader hashes the bytes it is about to parse, then refuses the file if the manifest has no entry
for it or a different hash. Refusing is deliberate: a hash nobody can check is a provenance field that
looks complete and is not. After adding a raw file, run `python governance/data_manifest.py --write`.

The hash reaches the database only when a loader next runs; nothing here writes to a database.
"""

import hashlib
import pathlib

import yaml

_CHUNK = 1 << 20


def file_sha256(path):
    """Full 64-hex sha256 of the file's bytes."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(_CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def load_manifest(root):
    """{path relative to data/: (size, sha256)} from data/MANIFEST.yaml."""
    d = yaml.safe_load(pathlib.Path(root, "data", "MANIFEST.yaml").read_text(encoding="utf-8"))
    return {k: (v[0], v[1]) for k, v in (d.get("files") or {}).items()}


def verified_sha256(path, root, manifest):
    """The file's full sha256, after checking it against `manifest` (from load_manifest). Raises
    ValueError if the file is not under <root>/data, has no manifest entry, or differs from it."""
    p = pathlib.Path(path).resolve()
    try:
        rel = p.relative_to(pathlib.Path(root, "data").resolve()).as_posix()
    except ValueError as err:
        raise ValueError(
            f"{p} is not under {root}/data, so data/MANIFEST.yaml cannot vouch for it"
        ) from err
    entry = manifest.get(rel)
    if entry is None:
        raise ValueError(
            f"{rel} is not in data/MANIFEST.yaml; run `python governance/data_manifest.py --write` "
            f"after adding a raw file, and review the change"
        )
    sha = file_sha256(p)
    if sha != entry[1]:
        raise ValueError(
            f"{rel}: sha256 on disk {sha[:12]}... differs from data/MANIFEST.yaml {entry[1][:12]}...; "
            f"the file is not the one the repository recorded"
        )
    return sha
