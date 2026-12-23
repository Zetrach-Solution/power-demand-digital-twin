"""The full sha256 of a raw flow file, from the bytes on disk, checked against data/MANIFEST.yaml.

Every flow loader records `source_sha256` for each row. Six of ten utilities recorded nothing and the
others a 12-hex prefix copied from a ledger (the FY2024 loader even read that ledger from a path that
no longer exists in this repository). The value must come from the file as it is read, and it must be
the file the repository says it expects: data/MANIFEST.yaml is the committed fingerprint of data/.
So a loader hashes the bytes it is about to parse, then refuses the file if the manifest has no entry
for it or a different hash. Refusing is deliberate: a hash nobody can check is a provenance field that
looks complete and is not. After adding a raw file, run `python governance/data_manifest.py --write`.

One exception, `vouched_sha256`: a file a scheduled fetcher landed itself is vouched for by the retrieval record it
wrote beside the file (the checksum recorded at landing) until the manifest's next `--write` pins it.

The hash reaches the database only when a loader next runs; nothing here writes to a database.
"""

import hashlib
import json
import pathlib

import yaml

_CHUNK = 1 << 20
# The `method` of a retrieval record written by a fetcher that lands files with no person (#1734).
FETCHERS = ("fit_area_tables --fetch",)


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


def _under_data(path, root):
    p = pathlib.Path(path).resolve()
    try:
        return p, p.relative_to(pathlib.Path(root, "data").resolve()).as_posix()
    except ValueError as err:
        raise ValueError(
            f"{p} is not under {root}/data, so data/MANIFEST.yaml cannot vouch for it"
        ) from err


def verified_sha256(path, root, manifest):
    """The file's full sha256, after checking it against `manifest` (from load_manifest). Raises
    ValueError if the file is not under <root>/data, has no manifest entry, or differs from it."""
    p, rel = _under_data(path, root)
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


def vouched_sha256(path, root, manifest):
    """(sha256, "manifest" | "retrieval record"). A manifest entry wins and must match (verified_sha256). A file the
    manifest does not list yet is vouched for only by the retrieval record beside it (<name>.json) that one of
    FETCHERS wrote when it landed the file, and whose sha256 is the file's bytes; anything else raises ValueError.
    The next `governance/data_manifest.py --write` pins the file, and from then on the manifest vouches for it."""
    p, rel = _under_data(path, root)
    if rel in manifest:
        return verified_sha256(p, root, manifest), "manifest"
    try:
        rec = json.loads(p.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rec = None
    if not isinstance(rec, dict) or rec.get("method") not in FETCHERS:
        raise ValueError(
            f"{rel} is not in data/MANIFEST.yaml and no fetcher's retrieval record vouches for it; run "
            f"`python governance/data_manifest.py --write` after adding a raw file, and review the change"
        )
    sha = file_sha256(p)
    if rec.get("sha256") != sha:
        raise ValueError(
            f"{rel}: sha256 on disk {sha[:12]}... differs from its retrieval record "
            f"{str(rec.get('sha256'))[:12]}...; the file is not the one that was fetched"
        )
    return sha, "retrieval record"
