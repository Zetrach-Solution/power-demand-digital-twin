"""Forbidden names and addresses: what the tree holds only as a digest, so no pattern of .pre-commit-config.yaml can carry it (#878).

A person's name (the project lead's ruling of 2026-12-03) and an address of our own hosts' networks (the public repository, 2026-12-03) appear
nowhere in a tracked file or path, not even here. A pygrep hook would have to spell what it refuses, so these two rules stay a test over
`git ls-files`: the names are the pairs of the registry (`names.forbidden` of docs/architecture/model.yaml: length in characters, sha256 of
the lowercase UTF-8 text), and the networks are FORBIDDEN_NETWORKS below (prefix length, sha256 of the CIDR text). Every file is read, whatever
its type, with no exemption. Each scan proves it detects stand-in values before the repository is held to zero. A host's own copy of a name or
an address lives in its host settings (conf/deploy/host.env.template).
"""
import hashlib
import pathlib
import re
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
FORBIDDEN_NETWORKS = ((16, "4cf385f22157bb66c373ee6634ae5895221a276d6458bf1ffcf0c1c249371118"),)
WORD = re.compile("[A-Za-z]+|[" + "".join(chr(a) + "-" + chr(b) for a, b in ((0x3040, 0x30FF), (0x3400, 0x4DBF), (0x4E00, 0x9FFF), (0xF900, 0xFAFF))) + "]+")   # a run of Latin letters, or of kana and ideographs
IPV4 = re.compile(r"(?<![0-9.])(\d{1,3})\.(\d{1,3})\.(\d{1,3})\.(\d{1,3})(?![0-9])")


def forbidden_names():
    return tuple((e["length"], e["sha256"]) for e in yaml.safe_load((ROOT / "docs/architecture/model.yaml").read_text(encoding="utf-8"))["names"]["forbidden"])


def name_count(text, names, memo=None):
    """Windows of a word whose length and lowercase sha256 are a pair of `names`: the name is found inside a longer identifier too."""
    digests, memo, total = {}, {} if memo is None else memo, 0
    for n, d in names:
        digests.setdefault(n, set()).add(d)
    for word in WORD.findall(text):
        w = word.lower()
        if w not in memo:
            memo[w] = sum(1 for n, ds in digests.items() for i in range(len(w) - n + 1) if hashlib.sha256(w[i:i + n].encode("utf-8")).hexdigest() in ds)
        total += memo[w]
    return total


def address_count(text, networks):
    """IPv4 literals of `text` whose network at a pair's prefix length hashes to that pair's digest."""
    count = 0
    for m in IPV4.finditer(text):
        octets = [int(g) for g in m.groups()]
        if any(o > 255 for o in octets):
            continue
        value = (octets[0] << 24) | (octets[1] << 16) | (octets[2] << 8) | octets[3]
        for prefix, digest in networks:
            net = value & ((0xFFFFFFFF << (32 - prefix)) & 0xFFFFFFFF)
            if hashlib.sha256((".".join(str((net >> s) & 255) for s in (24, 16, 8, 0)) + f"/{prefix}").encode("ascii")).hexdigest() == digest:
                count += 1
                break
    return count


def tracked(root):
    p = subprocess.run(["git", "-C", str(root), "ls-files", "-z"], capture_output=True, check=True)
    return sorted(x for x in p.stdout.decode("utf-8").split("\0") if x)


def scan(root, count):
    """{path: hits in its path and its text} for every tracked file, any type, read as UTF-8 with errors replaced."""
    out = {}
    for path in tracked(root):
        try:
            text = (pathlib.Path(root) / path).read_bytes().decode("utf-8", errors="replace")
        except OSError:
            text = ""
        n = count(path) + count(text)
        if n:
            out[path] = n
    return out


def probe(*words):
    """Registry-shaped pairs for stand-in words: the real values are written nowhere, not even here."""
    return tuple((len(w), hashlib.sha256(w.encode("utf-8")).hexdigest()) for w in words)


KANJI = chr(0x6C34) + chr(0x6728)                       # a stand-in two-character name, built with chr(): this file holds no CJK character
DOC_NET = ((24, probe("192.0.2.0/24")[0][1]),)          # a documentation network (RFC 5737) standing in for the real one


def test_the_forbidden_names_are_the_registry_s_digests_only():
    names = forbidden_names()
    assert len(names) >= 2
    for n, d in names + FORBIDDEN_NETWORKS:
        assert isinstance(n, int) and n > 1 and re.fullmatch(r"[0-9a-f]{64}", d)


@pytest.mark.parametrize("src, want", [
    ("DT_DB_CONTAINER=qzxwv_db", 1), ("QZXWV_DB_FROZEN", 1), ("QzxwvLabDatabase_Backup", 1), ("qzxwv-pg-unit-2 and qzxwv_pg_data", 2),
    ("the " + KANJI + chr(0x7814), 1), ("q z x w v", 0), ("qzxw", 0), ("aqzxwvqzxwv", 2), ("pgdt-db", 0)])
def test_a_forbidden_name_is_found_in_any_case_inside_identifiers_and_in_either_script(src, want):
    assert name_count(src, probe("qzxwv", KANJI)) == want


@pytest.mark.parametrize("src, want", [
    ("https://192.0.2.53:8443/api/v1/copy", 1), ("allow from 192.0.2.0/24 only", 1), ("binds: [\"192.0.2.53:8443\"]", 1), ("192.0.2.1, 192.0.2.254", 2),
    ("192.0.3.1", 0), ("192.0.2.256", 0), ("1.192.0.2.53", 0), ("192.0.2", 0), ("v192.0.2", 0), ("10.0.0.1 127.0.0.1", 0)])
def test_an_address_of_a_forbidden_network_is_found_in_urls_ranges_and_lists(src, want):
    assert address_count(src, DOC_NET) == want


def test_the_scan_reads_every_file_and_path_and_exempts_none(tmp_path):
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    planted = {"docs/decisions/0001-x.md": "qzxwv_db\n", "data/x.csv": "a,qzxwv\n", "img/qzxwv-logo.png": "", "db/migrate_001_x.sql": "-- on qzxwv_db\n",
               "RUNBOOK.md": "curl https://192.0.2.53:8443/x\n", "img/192.0.2.9.png": "", "data/x.bin": "\x00192.0.2.7\x00", "ok.py": "v = '1.2.3.4'\n"}
    for name, text in planted.items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text(text, encoding="utf-8")
    subprocess.run(["git", "-C", str(tmp_path), "add", "-A"], check=True)
    assert scan(tmp_path, lambda t: name_count(t, probe("qzxwv"))) == {"docs/decisions/0001-x.md": 1, "data/x.csv": 1, "img/qzxwv-logo.png": 1,
                                                                       "db/migrate_001_x.sql": 1}
    assert scan(tmp_path, lambda t: address_count(t, DOC_NET)) == {"RUNBOOK.md": 1, "img/192.0.2.9.png": 1, "data/x.bin": 1}


def test_the_repository_carries_no_forbidden_name():
    names, memo = forbidden_names(), {}
    assert scan(ROOT, lambda t: name_count(t, names, memo)) == {}, "a person's name does not enter the tree: name the thing by its role"


def test_the_repository_carries_no_address_of_a_forbidden_network():
    assert scan(ROOT, lambda t: address_count(t, FORBIDDEN_NETWORKS)) == {}, "an address of our own hosts is a host setting, never a literal"
