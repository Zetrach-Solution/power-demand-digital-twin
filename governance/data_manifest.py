#!/usr/bin/env python3
"""Fingerprint the raw public data under data/ so lineage can be verified.

Why this exists
---------------
The run registry records an "input fingerprint" for every estimate. That claim is
worthless unless the inputs themselves can be checked: data/ holds 6.1 GB of
public source data that is deliberately outside version control, so nothing today
can tell whether the bytes on this host are the bytes the numbers were built from.
A manifest of digests closes that gap, and makes the copy step in PORTABILITY
verifiable instead of hopeful.

The manifest is committed; the data is not. That is the point — a small, readable
file stands in for 6.1 GB when checking that two hosts agree.

Usage
-----
  python governance/data_manifest.py --write    build data/MANIFEST.yaml
  python governance/data_manifest.py --check    verify the tree against it
  python governance/data_manifest.py --restore-private
                                                put the private data root back in this checkout
                                                (restore() in governance/data_files.py; RUNBOOK.md)

Digests are sha256. Directories are summarised as well as files, so a missing or
extra file in a source directory is caught even before per-file comparison.

One order on every host. Every path is keyed, sorted and folded into its directory
digest by its path below data/ with '/' separators, compared as a plain string
(case-sensitive, code point order). Sorting pathlib objects would not do: a Windows
path compares case-insensitively, so a Windows and a Linux run would fold the same
files into a directory digest in different orders and disagree on its sha256.
"""
import argparse
import hashlib
import pathlib
import sys
import time

sys.stdout.reconfigure(encoding="utf-8")

ROOT = pathlib.Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
MANIFEST = DATA / "MANIFEST.yaml"
CHUNK = 1 << 20


def digest(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            b = fh.read(CHUNK)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def rel_key(path, root):
    """The manifest key of a path: its part below root, '/'-separated, case kept."""
    return path.relative_to(root).as_posix()


def scan(root=DATA):
    """Walk root and return {relative posix path: (size, sha256)}, in key order."""
    out = {}
    for p in root.rglob("*"):
        if not p.is_file() or p.name == "MANIFEST.yaml":
            continue
        out[rel_key(p, root)] = (p.stat().st_size, digest(p))
    return {rel: out[rel] for rel in sorted(out)}


def sources(files):
    """Group by top-level directory — that is the unit a person actually copies."""
    agg = {}
    for rel in sorted(files):          # the key order, whatever order the dict was built in
        size, sha = files[rel]
        top = rel.split("/", 1)[0] if "/" in rel else "(root)"
        a = agg.setdefault(top, {"files": 0, "bytes": 0, "h": hashlib.sha256()})
        a["files"] += 1
        a["bytes"] += size
        a["h"].update(f"{rel}:{sha}\n".encode())
    return {k: {"files": v["files"], "bytes": v["bytes"], "sha256": v["h"].hexdigest()}
            for k, v in sorted(agg.items())}


def render(files, as_of):
    """The manifest text: the same bytes for the same files on every host."""
    src = sources(files)
    total = sum(v[0] for v in files.values())
    lines = [
        "# Fingerprint of the raw public data under data/.",
        "# data/ itself is not version controlled; this manifest is.",
        "# Regenerate with: python governance/data_manifest.py --write",
        f"as_of: '{as_of}'",
        f"file_count: {len(files)}",
        f"total_bytes: {total}",
        "sources:",
    ]
    for name, v in src.items():
        lines += [f"  {name}:",
                  f"    files: {v['files']}",
                  f"    bytes: {v['bytes']}",
                  f"    sha256: {v['sha256']}"]
    lines.append("files:")
    for rel in sorted(files):
        size, sha = files[rel]
        lines.append(f"  {rel}: [{size}, {sha}]")
    return "\n".join(lines) + "\n"


def write(files, manifest=MANIFEST):
    src = sources(files)
    total = sum(v[0] for v in files.values())
    # LF on every host: a Windows text-mode write would make it CRLF (.gitattributes keeps it LF too).
    with open(manifest, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(render(files, time.strftime("%Y-%m-%d %H:%M:%S")))
    print(f"[written] {manifest.as_posix()}")
    print(f"  {len(files)} files / {total/1e9:.2f} GB / {len(src)} sources")
    for name, v in src.items():
        print(f"    {name:28} {v['files']:>5} files  {v['bytes']/1e6:>9.1f} MB")


def load(manifest=MANIFEST):
    """Minimal reader for the flat subset of YAML this file uses."""
    files, in_files = {}, False
    for line in manifest.read_text(encoding="utf-8").splitlines():
        if line.startswith("files:"):
            in_files = True
            continue
        if in_files and line.startswith("  ") and ": [" in line:
            rel, rest = line.strip().split(": [", 1)
            size, sha = rest.rstrip("]").split(", ")
            files[rel] = (int(size), sha)
    return files


def check(files, manifest=MANIFEST):
    if not manifest.exists():
        sys.exit("[data] no manifest. Run --write first.")
    ref = load(manifest)
    missing = sorted(set(ref) - set(files))
    extra = sorted(set(files) - set(ref))
    changed = [r for r in sorted(set(ref) & set(files)) if ref[r][1] != files[r][1]]
    if missing or extra or changed:
        print(f"FAIL: missing {len(missing)} / extra {len(extra)} / changed {len(changed)}")
        for label, items in (("missing", missing), ("extra", extra), ("changed", changed)):
            for r in items[:10]:
                print(f"  {label}: {r}")
        return 1
    print(f"PASS: {len(ref)} files match the manifest")
    return 0


def restore_private():
    """The private data root back in this checkout, from the private store or this repository's history; exit 1 unless it is whole."""
    sys.path.insert(0, str(ROOT / "governance"))     # its own folder, named: `python -I` puts no script folder on sys.path
    import data_files
    store = data_files.store_setting()
    counts, problems = data_files.restore(store=store)
    source = (f"the private store ({data_files.STORE_SETTING})" if store
              else f"this repository's history ({data_files.STORE_SETTING} is not set)")
    for line in data_files.restore_report(counts, problems, source):
        print(line)
    return 1 if problems else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--write", action="store_true")
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--restore-private", action="store_true")
    a = ap.parse_args()
    if a.restore_private:
        return restore_private()
    if not (a.write or a.check):
        ap.error("choose --write, --check or --restore-private")
    if not DATA.exists():
        sys.exit(f"[data] {DATA} does not exist. Raw data is carried separately "
                 "(see PORTABILITY); a git worktree will not have it.")
    files = scan()
    return write(files) or 0 if a.write else check(files)


if __name__ == "__main__":
    sys.exit(main())
