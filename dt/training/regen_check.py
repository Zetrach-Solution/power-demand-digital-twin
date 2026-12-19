"""Check mode for a generator: rebuild into a scratch directory, compare, write nothing.

The foundation ledger (IWA-119) asks every generator in this repository to prove that
it still reproduces the object of record. The proof is the same each time:
- name every output by its full committed path;
- rebuild each one into a scratch directory built from the temp directory, never from
  the repository. It is removed when the process exits, normally or through an
  exception; a hard kill leaves it behind in the temp directory;
- compare with the files committed at HEAD, not with the working tree, so an edited but
  uncommitted file cannot pass. CSVs are compared byte for byte, as checked out on this
  host (see `head_bytes`). A file that left Git for the private data root is compared with
  its pin in the golden reference as committed at HEAD (`compare_pinned`). Derived
  constants are compared field by field, and every constant the generator derives must be
  there;
- report every difference, write nothing to the repository, and exit non-zero if there
  is one.

Some objects of record are database tables, not committed files. For those,
`compare_rows` compares the rebuilt rows with the stored ones, key by key, as text.

`dt/training/p0_phantom_lf.py --check` is the first user (IWA-110, Zetrach-Solution/power-grid-dt-history#58; hardened in IWA-132).
`dt/training/lf_adj_v5.py` uses its HEAD reader (IWA-119 row 2).
`dt/foundation/pv1_national.py --check` uses `compare_rows` (IWA-119 row 7).
"""

import atexit
import hashlib
import json
import os
import pathlib
import shutil
import subprocess
import tempfile


def scratch_dir(prefix):
    """A fresh directory under the temp directory, outside the repository."""
    return pathlib.Path(tempfile.mkdtemp(prefix=prefix))


def output_paths(check, prefix, committed_paths):
    """{committed path: the path this run writes it to}.

    Otherwise each output is written to its committed path. In check mode each one goes
    to <scratch>/<file name> instead. The scratch directory comes from `scratch_dir`. It
    is removed when the process exits, normally or through an exception; a hard kill
    leaves it behind in the temp directory."""
    paths = [pathlib.Path(p) for p in committed_paths]
    if not check:
        return {p: p for p in paths}
    d = scratch_dir(prefix)
    atexit.register(shutil.rmtree, d, True)
    return {p: d / p.name for p in paths}


class Recorder:
    """Routes a generator's derived constants.

    Normally each one goes to `record(version, name, value, how=..., inputs=...)`, which
    is `dt.registry.derived.record`. In check mode nothing is recorded: the values are
    kept in `rebuilt` for the comparison, and `record` is never called."""

    def __init__(self, check, version, record):
        self.check, self.version, self._record, self.rebuilt = check, version, record, {}

    def __call__(self, name, value, how, inputs):
        if self.check:
            self.rebuilt[name] = {"value": value, "how": how, "inputs": inputs}
        else:
            self._record(self.version, name, value, how=how, inputs=inputs)
        return value


def head_bytes(root, path):
    """The bytes of `path` as committed at HEAD in the repository at `root`, in the form a
    checkout would write them, or None if HEAD has no such file. `path` may be absolute or
    relative to `root`.

    `git cat-file --filters` applies the same conversions as a checkout: line endings
    under core.autocrlf and .gitattributes. A generator writes the form a checkout has.
    On Windows, pandas writes CRLF and the repository stores LF. The raw blob from
    `git show` would then never match a correct rebuild. Uncommitted edits are still
    ignored: only HEAD is read."""
    root = pathlib.Path(root)
    rel = pathlib.Path(path)
    if rel.is_absolute():
        rel = rel.resolve().relative_to(root.resolve())
    p = subprocess.run(
        ["git", "-C", str(root), "cat-file", "--filters", f"HEAD:{rel.as_posix()}"],
        capture_output=True,
    )
    return p.stdout if p.returncode == 0 else None


def head_json(root, path):
    """A JSON file as committed at HEAD, or {} if HEAD has none."""
    b = head_bytes(root, path)
    return json.loads(b.decode("utf-8")) if b is not None else {}


def at_head(root):
    """A `committed` function for compare_files: a file's bytes as committed at HEAD."""
    return lambda path: head_bytes(root, path)


def _sha(b):
    return hashlib.sha256(b).hexdigest()[:12]


def compare_files(outputs, committed):
    """[(file name, what differs)] for each output that was written over its committed
    file, was not rebuilt, has no committed version, or whose bytes differ. An empty list
    means every output is identical.

    `outputs` is {committed path: rebuilt path}, as `output_paths` returns it in check
    mode. `committed(path)` returns that file's committed bytes, or None; see `at_head`."""
    problems = []
    for old_path, new_path in outputs.items():
        old_path, new_path = pathlib.Path(old_path), pathlib.Path(new_path)
        name = old_path.name
        if new_path.resolve() == old_path.resolve():
            problems.append((name, "written over the committed file, not into scratch"))
            continue
        old = committed(old_path)
        if not new_path.exists():
            problems.append((name, "not rebuilt"))
        elif old is None:
            problems.append((name, "no committed file to compare with"))
        else:
            a = new_path.read_bytes()
            if a != old:
                problems.append(
                    (name, f"bytes differ: rebuilt sha256 {_sha(a)}…, committed {_sha(old)}…")
                )
    return problems


GOLDEN = "artifacts/golden/fy2024.json"  # the golden reference: inputs_sha256 pins the files that left Git


def golden_pins(root, golden=GOLDEN):
    """{path relative to `root`: sha256} of the golden reference as committed at HEAD. Its pins are taken under
    the "lf" rule (dt/publish/build_record.py); a reference under another rule raises."""
    ref = head_json(root, golden)
    if ref.get("_meta", {}).get("inputs_hash_rule") != "lf":
        raise ValueError(f"{golden} at HEAD does not pin its inputs under the 'lf' rule")
    return dict(ref.get("inputs_sha256", {}))


def compare_pinned(outputs, pins, root):
    """[(file name, what differs)] for outputs that git does not track: each rebuilt file is compared with its pin
    (sha256 under the "lf" rule), the form the private data root holds it in (governance/data_files.py, PRIVATE).
    Like compare_files, a rebuild written over the file of record, a missing rebuild and a missing pin are
    reported. `outputs` is {path of record: rebuilt path}; `pins` maps a path relative to `root` to its sha256."""
    from dt.publish.build_record import file_sha256

    problems = []
    for old_path, new_path in outputs.items():
        old_path, new_path = pathlib.Path(old_path), pathlib.Path(new_path)
        name = old_path.name
        if new_path.resolve() == old_path.resolve():
            problems.append((name, "written over the file of record, not into scratch"))
            continue
        # the key is the path as named, never resolved: the private data root may be reached through a link out of `root`
        rel = pathlib.Path(os.path.relpath(old_path, root)).as_posix()
        pin = pins.get(rel)
        got = file_sha256(new_path, "lf")
        if got is None:
            problems.append((name, "not rebuilt"))
        elif pin is None:
            problems.append((name, "no pin to compare with"))
        elif got != pin:
            problems.append((name, f"sha256 differs: rebuilt {got[:16]}…, pinned {pin[:16]}…"))
    return problems


def compare_derived(rebuilt, committed, expected):
    """[(name or name.field, what differs)] for the derived constants of one generator.

    `expected` names the constants the generator derives. Each must be in `rebuilt`, so
    a run that rebuilt nothing fails instead of passing. `rebuilt` maps a name to
    {"value", "how", "inputs"}, as dt.registry.derived stores them. Constants that other
    generators write are not compared, and neither is `_meta`, which only says when the
    record was last written."""
    problems = []
    for name in sorted(set(expected) | (set(rebuilt) - {"_meta"})):
        if name not in rebuilt:
            problems.append((name, "not rebuilt"))
        elif name not in committed:
            problems.append((name, "not in the committed record"))
        else:
            for field in ("value", "how", "inputs"):
                a, b = rebuilt[name].get(field), committed[name].get(field)
                if a != b:
                    problems.append((f"{name}.{field}", f"rebuilt {a!r}, committed {b!r}"))
    return problems


def compare_rows(table, rebuilt, stored, keys, exact=(), rel_tol=None):
    """[(table or table.column, what differs)] between rebuilt rows and the rows a table
    holds. An empty list means they agree.

    Each row is a dict of column name to text, as the table would print it (for
    PostgreSQL, `column::text`). Rows are matched on `keys`. Columns in `exact` must be
    equal as text. Columns in `rel_tol` are compared as numbers:
    |a - b| <= tol * max(|a|, |b|). That is only for values whose last digits depend on
    the order of a floating-point sum. Keep the tolerance near 1e-12, far below any change
    a reader could see; a tolerance wide enough to hide a real change defeats the check.

    Fails an empty rebuild, a key that appears twice on either side, and a key present on
    one side only. Each problem gives a count and the first example."""
    rel_tol = rel_tol or {}
    problems = []
    if not rebuilt:
        return [(table, "nothing rebuilt")]

    def by_key(rows, side):
        out, dup = {}, []
        for r in rows:
            k = tuple(r[c] for c in keys)
            if k in out:
                dup.append(k)
            out[k] = r
        if dup:
            problems.append(
                (table, f"{len(dup)} duplicate key(s) in the {side} rows, first {dup[0]!r}")
            )
        return out

    a, b = by_key(rebuilt, "rebuilt"), by_key(stored, "stored")
    only_a, only_b = sorted(set(a) - set(b)), sorted(set(b) - set(a))
    if only_a:
        problems.append(
            (table, f"{len(only_a)} row(s) rebuilt but not stored, first {only_a[0]!r}")
        )
    if only_b:
        problems.append(
            (table, f"{len(only_b)} row(s) stored but not rebuilt, first {only_b[0]!r}")
        )
    both = sorted(set(a) & set(b))
    for col in exact:
        bad = [k for k in both if a[k][col] != b[k][col]]
        if bad:
            k = bad[0]
            problems.append(
                (
                    f"{table}.{col}",
                    f"{len(bad)} of {len(both)} rows differ as text, "
                    f"first {k!r}: rebuilt {a[k][col]!r}, stored {b[k][col]!r}",
                )
            )
    for col, tol in rel_tol.items():

        def off(k, col=col, tol=tol):
            x, y = float(a[k][col]), float(b[k][col])
            return abs(x - y) > tol * max(abs(x), abs(y))

        bad = [k for k in both if off(k)]
        if bad:
            k = bad[0]
            problems.append(
                (
                    f"{table}.{col}",
                    f"{len(bad)} of {len(both)} rows differ by more than "
                    f"{tol:g} relative, first {k!r}: rebuilt {a[k][col]!r}, "
                    f"stored {b[k][col]!r}",
                )
            )
    return problems


def report(problems, what, against="the files committed at HEAD, as checked out on this host"):
    """Print the outcome and return the exit status: 0 when nothing differs. `against`
    names the baseline, for a check whose object of record is not a committed file."""
    if not problems:
        print(f"[check] {what}: identical to {against}; nothing written")
        return 0
    print(f"[check] {what}: {len(problems)} difference(s); nothing written")
    for where, message in problems:
        print(f"  {where}: {message}")
    return 1
