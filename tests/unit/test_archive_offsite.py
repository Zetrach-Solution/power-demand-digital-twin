"""The off-site copy of the backups (db/archive_offsite.py, run as `db/archive_warehouse.py offsite`; gap S4, the ruling of 2026-12-01)
and its encryption proof (governance/check_backup_fresh.py header_encrypted), with planted backup folders and a stand-in rclone.

No test reaches a network or the real rclone: PATH holds only a stand-in that records each call's arguments and keeps a pretend remote in a
JSON file beside it. The pretend remote is a OneDrive personal one: it offers QuickXorHash alone (no MD5), as rclone's OneDrive page says;
the stand-in's hash of each type is a digest of the type's name and the bytes, so two types never compare equal. The archives are 7z files built here byte for byte: the signature header with its CRCs, and a next header that is
encoded with AES (what -mhe=on writes), encoded with LZMA alone (a plain archive) or stored plainly.
"""
import json
import os
import pathlib
import struct
import sys
import zlib

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[2]
for _p in (ROOT, ROOT / "db", ROOT / "governance"):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))
import archive_offsite as oc  # noqa: E402
import archive_warehouse as w  # noqa: E402  (the entry point, and the pinger archive_offsite pings through)
import check_backup_fresh as fresh  # noqa: E402

AES = (bytes.fromhex("06f10701"), bytes(18))           # 7zAES with its properties (cycles, salt and IV sizes), zeroes here
LZMA = (bytes.fromhex("030101"), bytes.fromhex("5d00001000"))
SECRET_ACCESS = "Ew" + "B" + "planted-access." + "0123456789abcdef" * 2       # each built at run time, so the secret scan sees no literal
SECRET_REFRESH = "M." + "C5" + "planted-refresh." + "0123456789abcdef" * 2
SECRET_CLIENT = "planted" + "-client-value"
DRIVE_ID = "planted" + "0drive0id"
SETTINGS = ("DT_BACKUP_DIR", "DT_PUB_BACKUP_DIR", "DT_KEYCLOAK_BACKUP_DIR", oc.REMOTE_SETTING, oc.FOLDER_SETTING, oc.CONFIG_SETTING,
            oc.KEEP_SETTING, oc.KINDS_SETTING, oc.RETENTION_SETTING)


def seven_zip(coders=(AES, LZMA), plain_header=False, payload=b"\x00" * 64):
    """A 7z file: the 32-byte signature header, `payload` as the packed streams, then the next header. With coders, the next header is an
    encoded header (kEncodedHeader) whose one folder chains them; with plain_header, a stored header (kHeader), as -mhc=off writes."""
    if plain_header:
        nxt = bytes([0x01, 0x00])
    else:
        nxt = bytes([0x17, 0x06, 0x00, 0x01, 0x09, len(payload), 0x00, 0x07, 0x0B, 0x01, 0x00, len(coders)])
        for cid, props in coders:
            nxt += bytes([0x20 | len(cid)]) + cid + bytes([len(props)]) + props
        nxt += bytes([0x01, 0x00]) * (len(coders) - 1)                         # the bind pairs
        nxt += bytes([0x0C]) + bytes([0x40]) * len(coders) + bytes([0x00, 0x00])
    start = struct.pack("<QQI", len(payload), len(nxt), zlib.crc32(nxt))
    return b"7z\xbc\xaf\x27\x1c\x00\x04" + struct.pack("<I", zlib.crc32(start)) + start + payload + nxt


# ---- the encryption proof, read without the key --------------------------------------------------------------------------------------
def test_an_archive_whose_header_is_encrypted_with_aes_passes(tmp_path):
    for coders in ((AES, LZMA), (AES,)):
        p = tmp_path / "enc.7z"
        p.write_bytes(seven_zip(coders))
        assert fresh.header_encrypted(p) == (True, "")


@pytest.mark.parametrize("data, why", [
    (seven_zip((LZMA,)), "packed without AES"),                                     # 7z's default: a header packed, not encrypted
    (seven_zip(plain_header=True), "file names inside are readable"),               # -mhc=off: a stored header
    (seven_zip()[:-3], "fails its CRC"),                                            # cut short
    (seven_zip()[:20] + b"\xff" + seven_zip()[21:], "start header fails its CRC"),  # a corrupted start header
    (b"PGDMP" + bytes(64), "not a 7z archive"),                                     # a pg_dump custom-format file named .7z
    (b"", "not a 7z archive"),
])
def test_a_plain_cut_or_foreign_file_is_refused_with_the_reason(tmp_path, data, why):
    p = tmp_path / "x.7z"
    p.write_bytes(data)
    ok, reason = fresh.header_encrypted(p)
    assert not ok and why in reason


def test_every_backup_writes_the_form_the_proof_accepts():
    """The proof accepts only an encrypted header, the form of -mhe=on; each backup's 7-Zip call writes it."""
    assert '"-mhe=on", "-p", seven_arg(partial, cwd)' in (ROOT / "db" / "archive_warehouse.py").read_text(encoding="utf-8")
    assert "encrypt(seven, password, staging," in (ROOT / "db" / "pub" / "archive_pub.py").read_text(encoding="utf-8")
    assert "archive_warehouse.encrypt" in (ROOT / "db" / "archive_keycloak.py").read_text(encoding="utf-8")


def test_each_kind_of_backup_has_its_folder_on_the_remote():
    assert set(oc.KIND_FOLDERS) == {entry for entry, _, _ in fresh.TWINS}
    assert len(set(oc.KIND_FOLDERS.values())) == len(oc.KIND_FOLDERS)


def test_the_backups_entry_point_hands_offsite_and_the_rest_to_the_off_site_copy(monkeypatch):
    """No runnable script of its own (the entry-point hook): `db/archive_warehouse.py offsite ...` runs it, and nothing else does."""
    seen = []
    monkeypatch.setattr(oc, "main", lambda argv: seen.append(argv) or 7)
    assert w.main(["offsite", "--dry-run", "--log", "x.log"]) == 7 and seen == [["--dry-run", "--log", "x.log"]]
    assert "__main__" not in (ROOT / "db" / "archive_offsite.py").read_text(encoding="utf-8")


# ---- a stand-in rclone and planted folders --------------------------------------------------------------------------------------------
STUB = r'''
import hashlib, json, pathlib, sys
HERE = pathlib.Path(__file__).resolve().parent
args = sys.argv[1:]
with open(HERE / "calls.jsonl", "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\n")
scenario = json.loads((HERE / "scenario.json").read_text(encoding="utf-8"))
store_file = HERE / "remote.json"
store = json.loads(store_file.read_text(encoding="utf-8")) if store_file.exists() else {}
assert args[0] == "--config"
cmd, rest = args[2], args[3:]
def digest(kind, data):
    return hashlib.sha1(kind.lower().encode() + b":" + data).hexdigest()
if cmd == "version":
    print(scenario.get("version", "rclone v1.75.2") + "\n- os/version: ubuntu 24.04 (64 bit)")
    sys.exit(0)
if cmd == "listremotes":
    print("\n".join(f"{name + ':':<12} {kind}" for name, kind in scenario.get("remotes", {"onedrive": "onedrive"}).items()))
    sys.exit(0)
if cmd == "backend" and rest[0] == "features":
    print(json.dumps({"Name": rest[1].rstrip(":"), "Root": "", "Hashes": scenario.get("hashes", ["quickxor"]), "Features": {"About": True}}))
    sys.exit(0)
if cmd == "hashsum":
    local = pathlib.Path(rest[1])
    print(f"{digest(rest[0], local.read_bytes())}  {local.name}")
    sys.exit(0)
if cmd == "about":
    print(json.dumps(scenario["about"]))
    sys.exit(0)
if cmd == "lsjson":
    where, kind = rest[-1], rest[rest.index("--hash-type") + 1]
    if where not in store:
        sys.exit(3)
    rows = []
    for n, v in store[where].items():
        hashes = {} if scenario.get("hashless_listing") or kind not in v["hashes"] else {kind: v["hashes"][kind]}
        rows.append({"Path": n, "Name": n, "Size": v["size"], "IsDir": False, "Hashes": hashes})
    print(json.dumps(rows))
    sys.exit(0)
if cmd == "copyto":
    if scenario.get("copy_exit"):
        sys.stderr.write(scenario.get("copy_err", ""))
        sys.exit(scenario["copy_exit"])
    data = pathlib.Path(rest[0]).read_bytes()
    if scenario.get("corrupt"):
        data = data[:-1] + b"X"                  # the same size, another content: only the hash can tell
    where, _, name = rest[1].rpartition("/")
    store.setdefault(where, {})[name] = {"size": len(data), "hashes": {h: digest(h, data) for h in scenario.get("hashes", ["quickxor"])}}
elif cmd == "deletefile":
    where, _, name = [a for a in rest if not a.startswith("--")][0].rpartition("/")
    store.get(where, {}).pop(name, None)
else:
    sys.exit(9)
store_file.write_text(json.dumps(store), encoding="utf-8")
'''
WAREHOUSE_NEW, WAREHOUSE_OLD = "lab_database_20261201_020000.7z", "lab_database_20261130_020000.7z"
AIRFLOW, PUB, KEYCLOAK = "airflow_20261201_031500.7z", "pgdt_pub_20261201_025000.7z", "lan-20261201T164500Z.7z"
DAY = 86400
NOW = 1_796_000_000


def warehouse_names(*days):
    """Warehouse archive names of those days of November 2026, named as the newest one is."""
    return [WAREHOUSE_NEW.replace("20261201", f"202611{d:02d}") for d in days]


class World:
    """Planted backup folders, an rclone configuration, a stand-in rclone and a recorder of pings; run() runs main() against them."""

    def __init__(self, tmp_path, monkeypatch):
        self.root = tmp_path
        self.stub = tmp_path / "bin"
        self.stub.mkdir()
        (self.stub / "rclone_stub.py").write_text(STUB, encoding="utf-8")
        if os.name == "nt":
            (self.stub / "rclone.cmd").write_text(f'@echo off\r\n"{sys.executable}" "%~dp0rclone_stub.py" %*\r\nexit /b %errorlevel%\r\n',
                                                  encoding="ascii")
        else:
            exe = self.stub / "rclone"
            exe.write_text(f"#!{sys.executable}\nimport runpy, sys\nsys.argv[0] = {str(self.stub / 'rclone_stub.py')!r}\n"
                           f"runpy.run_path(sys.argv[0], run_name='__main__')\n", encoding="utf-8")
            exe.chmod(0o755)
        self.scenario({"about": {"total": 15 << 30, "used": 1 << 30, "free": 14 << 30}})
        self.folders = {"DT_BACKUP_DIR": tmp_path / "lab_database_wsl", "DT_PUB_BACKUP_DIR": tmp_path / "pgdt_pub_wsl",
                        "DT_KEYCLOAK_BACKUP_DIR": tmp_path / "keycloak_wsl"}
        for f in self.folders.values():
            f.mkdir()
        self.plant("DT_BACKUP_DIR", WAREHOUSE_OLD, seven_zip(payload=b"old" * 30), age=DAY)
        self.plant("DT_BACKUP_DIR", WAREHOUSE_NEW, seven_zip(payload=b"new" * 40), age=7200)
        self.plant("DT_BACKUP_DIR", "lab_database_20261201_030000.dump", b"PGDMP" + bytes(300), age=60)   # newer, plain: never chosen
        self.plant("DT_BACKUP_DIR", "lab_database_20261201_030000.globals.sql", b"CREATE ROLE x;\n", age=60)
        self.plant("DT_BACKUP_DIR", "lab_database_20261201_031000.7z.partial", seven_zip(), age=30)
        self.plant("DT_BACKUP_DIR", AIRFLOW, seven_zip(payload=b"af" * 20), age=2700)
        self.plant("DT_BACKUP_DIR", "archive_warehouse.log", b"ok\n", age=10)
        self.plant("DT_PUB_BACKUP_DIR", PUB, seven_zip(payload=b"pub" * 25), age=4200)
        self.plant("DT_KEYCLOAK_BACKUP_DIR", KEYCLOAK, seven_zip(payload=b"kc" * 10), age=8100)
        secrets = tmp_path / "secrets"
        secrets.mkdir()
        self.config = secrets / "rclone.conf"
        self.config.write_text(f'[onedrive]\ntype = onedrive\ndrive_type = personal\ndrive_id = {DRIVE_ID}\n'
                               f'access_scopes = Files.Read Files.ReadWrite offline_access\ntoken = {{"access_token":"{SECRET_ACCESS}",'
                               f'"token_type":"Bearer","refresh_token":"{SECRET_REFRESH}","expiry":"2026-12-01T05:00:00Z"}}\n',
                               encoding="utf-8")
        if os.name == "posix":
            self.config.chmod(0o600)
        self.env = {k: v for k, v in os.environ.items() if k not in SETTINGS}
        self.env.update({"PATH": str(self.stub), "PGDT_HOST_ENV": str(tmp_path / "absent_host.env"), oc.REMOTE_SETTING: "onedrive",
                         oc.FOLDER_SETTING: "pgdt_offsite", oc.CONFIG_SETTING: str(self.config),
                         **{k: str(v) for k, v in self.folders.items()}})
        self.pings = []
        monkeypatch.setattr(w.liveness_ping, "ping", lambda check, signal="", body="", **_: self.pings.append((check, signal, body)) or "ok")

    def plant(self, setting, name, data, age):
        p = self.folders[setting] / name
        p.write_bytes(data)
        os.utime(p, (NOW - age, NOW - age))
        return p

    def scenario(self, data):
        (self.stub / "scenario.json").write_text(json.dumps(data), encoding="utf-8")

    def remote(self, kind=None):
        f = self.stub / "remote.json"
        store = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        return store if kind is None else sorted(store.get(f"onedrive:pgdt_offsite/{kind}", {}))

    def seed(self, kind, names):
        f = self.stub / "remote.json"
        store = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
        store.setdefault(f"onedrive:pgdt_offsite/{kind}", {}).update({n: {"size": 1, "hashes": {"quickxor": "0" * 40}} for n in names})
        f.write_text(json.dumps(store), encoding="utf-8")

    def calls(self):
        f = self.stub / "calls.jsonl"
        return [json.loads(ln) for ln in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []

    def commands(self, cmd):
        return [c[3:] for c in self.calls() if c[2] == cmd]

    def run(self, *argv, **env):
        self.env.update({k: v for k, v in env.items() if v is not None})
        for k in [k for k, v in env.items() if v is None]:
            self.env.pop(k, None)
        return oc.main(["--log", str(self.root / "archive_offsite.log"), "--healthcheck", "offsite-backup-prd", *argv], environ=self.env)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


# ---- settings and configuration --------------------------------------------------------------------------------------------------------
def test_missing_settings_are_refused_together_before_rclone_is_called(world, capsys):
    assert world.run(**{oc.REMOTE_SETTING: None, oc.CONFIG_SETTING: None, "DT_PUB_BACKUP_DIR": None}) == 1
    out = capsys.readouterr().err
    for name in (oc.REMOTE_SETTING, oc.CONFIG_SETTING, "DT_PUB_BACKUP_DIR"):
        assert f"{name} is not set" in out
    assert world.calls() == [] and world.pings == [("offsite-backup-prd", "start", ""), ("offsite-backup-prd", "fail", "exit 1: the preflight")]


@pytest.mark.parametrize("name, value, why", [
    (oc.REMOTE_SETTING, "onedrive:", "a remote's name alone"),
    (oc.FOLDER_SETTING, "pgdt/../other", "a relative folder"),
    (oc.FOLDER_SETTING, "/pgdt_offsite", "a relative folder"),
    (oc.CONFIG_SETTING, "rclone.conf", "an absolute path"),
    (oc.KEEP_SETTING, "0", "1 or more"),
    (oc.KEEP_SETTING, "three", "1 or more"),
])
def test_a_malformed_setting_is_refused_before_rclone_is_called(world, capsys, name, value, why):
    assert world.run(**{name: value}) == 1
    assert why in capsys.readouterr().err and world.calls() == []


def test_a_missing_rclone_or_configuration_is_refused(world, capsys):
    assert world.run(**{oc.CONFIG_SETTING: str(world.root / "secrets" / "absent.conf")}) == 1
    assert "does not exist or cannot be read" in capsys.readouterr().err
    assert world.run(PATH=str(world.root), **{oc.CONFIG_SETTING: str(world.config)}) == 1
    assert "rclone is not on PATH" in capsys.readouterr().err and world.calls() == []


class _Stat:
    def __init__(self, mode, uid):
        self.st_mode, self.st_uid = mode, uid


@pytest.mark.parametrize("mode, uid, why", [
    (0o100600, 1000, ""),
    (0o100640, 1000, "open to the group or others (mode 0640)"),
    (0o100604, 1000, "open to the group or others (mode 0604)"),
    (0o100600, 0, "belongs to another account"),
    (0o040700, 1000, "is not a file"),
])
def test_under_posix_the_configuration_is_this_accounts_alone(mode, uid, why):
    got = oc.config_problem("/home/x/.config/pgdt/secrets/rclone.conf", stat_of=lambda _: _Stat(mode, uid), uid=1000, posix=True)
    assert (why in got) if why else got == ""


def test_rclone_text_is_cut_and_the_configuration_values_never_shown():
    secrets = oc.secrets_of(f'[onedrive]\ntype = onedrive\ndrive_type = personal\ndrive_id = {DRIVE_ID}\nclient_secret = {SECRET_CLIENT}\n'
                            f'token = {{"access_token":"{SECRET_ACCESS}","refresh_token":"{SECRET_REFRESH}"}}\n')
    assert {SECRET_ACCESS, SECRET_REFRESH, SECRET_CLIENT, DRIVE_ID} <= secrets
    assert not {"onedrive", "personal"} & secrets, "the remote's type and drive type are not secrets"
    text = f"2026/12/01 NOTICE: retrying\nERROR : couldn't refresh: client_secret {SECRET_CLIENT} rejected for {SECRET_REFRESH}\n"
    out = oc.redact(text, secrets)
    assert "retrying" not in out and SECRET_CLIENT not in out and SECRET_REFRESH not in out and "rejected" in out
    cut = oc.redact('failed to get token: {"error":"invalid_grant"} xyz')
    assert cut.startswith("failed to get token") and "invalid_grant" not in cut
    assert "[cut]" in oc.redact("bearer " + "A" * 40)


# ---- a night: what is copied, verified and pruned ---------------------------------------------------------------------------------------
def test_a_night_copies_the_newest_encrypted_archive_of_each_kind_and_nothing_else(world, capsys):
    assert world.run() == 0
    uploads = world.commands("copyto")
    assert [pathlib.Path(c[0]).name for c in uploads] == [KEYCLOAK, WAREHOUSE_NEW, PUB, AIRFLOW]
    assert {tuple(c[2:]) for c in uploads} == {("--checksum", "--onedrive-no-versions")}, \
        "an upload is compared by its hash, so a copy of the same size and time is resent; no old version is left behind"
    assert [c[1] for c in uploads] == [f"onedrive:pgdt_offsite/keycloak/{KEYCLOAK}", f"onedrive:pgdt_offsite/warehouse/{WAREHOUSE_NEW}",
                                       f"onedrive:pgdt_offsite/pub/{PUB}", f"onedrive:pgdt_offsite/airflow/{AIRFLOW}"]
    every_arg = [a for c in world.calls() for a in c]
    assert not [a for a in every_arg if a.endswith((".dump", ".sql", ".partial", ".log")) or WAREHOUSE_OLD in a]
    assert {c[0] for c in world.commands("hashsum")} == {"quickxor"} and len(world.commands("hashsum")) == 4
    assert all(c[c.index("--hash-type") + 1] == "quickxor" for c in world.commands("lsjson"))
    assert not [a for a in every_arg if "md5" in a.lower()], "OneDrive offers no MD5; the hash is the one the remote offers"
    assert all(c[:2] == ["--config", str(world.config)] for c in world.calls())
    assert world.remote("warehouse") == [WAREHOUSE_NEW] and world.remote("airflow") == [AIRFLOW]
    assert world.pings == [("offsite-backup-prd", "start", ""), ("offsite-backup-prd", "", "")]
    out = capsys.readouterr()
    assert SECRET_ACCESS not in out.out + out.err and SECRET_REFRESH not in out.out + out.err
    assert "copies verified by size and quickxor; deletions skip its recycle bin" in out.out
    assert f"copied {WAREHOUSE_NEW} (" in out.out and "bytes), verified by size and quickxor" in out.out
    assert "ok: the newest archive of each of the 4 kinds is on onedrive:pgdt_offsite, verified" in out.out


def test_a_plain_archive_is_refused_and_the_other_kinds_still_go(world, capsys):
    world.plant("DT_PUB_BACKUP_DIR", "pgdt_pub_20261201_035000.7z", seven_zip((LZMA,), payload=b"plain" * 9), age=600)
    assert world.run() == 1
    assert "pgdt_pub_20261201_035000.7z is refused: its header is packed without AES" in capsys.readouterr().err
    assert [pathlib.Path(c[0]).name for c in world.commands("copyto")] == [KEYCLOAK, WAREHOUSE_NEW, AIRFLOW]
    assert world.remote("pub") == [] and world.pings[-1] == ("offsite-backup-prd", "fail", "exit 1: pub (encryption)")


def test_a_kind_with_no_archive_or_no_folder_fails_by_name(world, capsys):
    (world.folders["DT_KEYCLOAK_BACKUP_DIR"] / KEYCLOAK).unlink()
    assert world.run(DT_PUB_BACKUP_DIR=str(world.root / "absent")) == 1
    err = capsys.readouterr().err
    assert "no Keycloak backup archive (*.7z)" in err and "cannot be read" in err
    assert world.pings[-1] == ("offsite-backup-prd", "fail", "exit 1: keycloak (archive), pub (folder)")
    assert world.remote("warehouse") == [WAREHOUSE_NEW]


@pytest.mark.parametrize("about", [{"total": 15 << 30, "used": (15 << 30) - (1 << 30)}, {"free": (1 << 30) + 10}, {"used": 5}, {}])
def test_an_upload_that_would_not_fit_with_the_margin_is_refused_and_nothing_is_deleted(world, capsys, about):
    world.seed("warehouse", ["lab_database_20261101_020000.7z", "lab_database_20261102_020000.7z", "lab_database_20261103_020000.7z"])
    world.scenario({"about": about})
    assert world.run() == 1
    err = capsys.readouterr().err
    assert ("under the margin" in err) if about.get("total") or about.get("free") else ("states no free space" in err)
    assert world.commands("copyto") == [] and world.commands("deletefile") == []
    assert len(world.remote("warehouse")) == 3
    assert world.pings[-1] == ("offsite-backup-prd", "fail", "exit 1: keycloak (space), warehouse (space), pub (space), airflow (space)")


def test_older_copies_are_pruned_to_the_newest_n_only_after_the_new_copy_verified(world):
    older = warehouse_names(26, 27, 28, 29)
    world.seed("warehouse", older + ["notes.txt", "airflow_20261101_031500.7z", "lab_database_20261125_020000.dump"])
    assert world.run() == 0
    assert world.remote("warehouse") == sorted(["lab_database_20261128_020000.7z", "lab_database_20261129_020000.7z", WAREHOUSE_NEW,
                                                "notes.txt", "airflow_20261101_031500.7z", "lab_database_20261125_020000.dump"])
    calls = world.calls()
    where = "onedrive:pgdt_offsite/warehouse"
    upload = next(i for i, c in enumerate(calls) if c[2] == "copyto" and c[4].startswith(where))
    verify = next(i for i, c in enumerate(calls) if i > upload and c[2] == "lsjson" and c[-1] == where)
    deletes = [i for i, c in enumerate(calls) if c[2] == "deletefile" and c[-1].startswith(where)]
    assert len(deletes) == 2 and verify < min(deletes)
    assert all(calls[i][3:-1] == ["--onedrive-hard-delete"] for i in deletes), "past the recycle bin, which counts against the quota"


def test_the_count_kept_is_the_setting(world):
    world.seed("pub", ["pgdt_pub_20261129_025000.7z", "pgdt_pub_20261130_025000.7z"])
    assert world.run(**{oc.KEEP_SETTING: "1"}) == 0
    assert world.remote("pub") == [PUB]


def test_a_host_copies_only_the_kinds_it_names_and_leaves_the_others_alone(world, capsys):
    """A host that holds only some of the backups (the warehouse on its own server) names them; the others are neither copied nor
    pruned on the remote, and their folder settings are not needed."""
    world.seed("pub", ["pgdt_pub_20261127_025000.7z", "pgdt_pub_20261128_025000.7z", "pgdt_pub_20261129_025000.7z",
                       "pgdt_pub_20261130_025000.7z"])
    assert world.run(**{oc.KINDS_SETTING: " airflow, warehouse ", "DT_PUB_BACKUP_DIR": None, "DT_KEYCLOAK_BACKUP_DIR": None}) == 0
    assert [pathlib.Path(c[0]).name for c in world.commands("copyto")] == [WAREHOUSE_NEW, AIRFLOW], "in TWINS' order"
    assert len(world.remote("pub")) == 4 and world.remote("keycloak") == [] and world.commands("deletefile") == []
    assert not [c for c in world.calls() if any("/pub" in a or "/keycloak" in a for a in c)]
    assert "ok: the newest archive of each of the 2 kinds is on onedrive:pgdt_offsite, verified" in capsys.readouterr().out
    assert world.pings[-1] == ("offsite-backup-prd", "", "")


@pytest.mark.parametrize("value", ["", " , "])
def test_an_empty_list_of_kinds_copies_all_four(world, value):
    assert world.run(**{oc.KINDS_SETTING: value}) == 0
    assert [pathlib.Path(c[0]).name for c in world.commands("copyto")] == [KEYCLOAK, WAREHOUSE_NEW, PUB, AIRFLOW]


def test_a_kind_that_is_not_one_is_refused_before_rclone_is_called(world, capsys):
    assert world.run(**{oc.KINDS_SETTING: "warehouse,research", "DT_PUB_BACKUP_DIR": None}) == 1
    err = capsys.readouterr().err
    assert f"{oc.KINDS_SETTING} names research, not a kind" in err and "DT_PUB_BACKUP_DIR is not set" not in err
    assert world.calls() == [] and world.pings[-1] == ("offsite-backup-prd", "fail", "exit 1: the preflight")


def test_a_copy_that_does_not_verify_is_removed_and_no_older_copy_is_deleted(world, capsys):
    world.seed("warehouse", warehouse_names(27, 28, 29))
    world.scenario({"about": {"free": 14 << 30}, "corrupt": True})
    assert world.run() == 1
    assert "does not match its size and quickxor hash" in capsys.readouterr().err
    assert world.remote("warehouse") == warehouse_names(27, 28, 29)
    removed = world.commands("deletefile")
    assert sorted(c[-1].rpartition("/")[2] for c in removed) == sorted([KEYCLOAK, WAREHOUSE_NEW, PUB, AIRFLOW])
    assert all(c[:-1] == ["--onedrive-hard-delete"] for c in removed)
    assert world.pings[-1][2] == "exit 1: keycloak (verification), warehouse (verification), pub (verification), airflow (verification)"


def test_an_archive_already_on_the_remote_and_verified_is_not_sent_again(world):
    assert world.run() == 0
    uploads, abouts = len(world.commands("copyto")), len(world.commands("about"))
    assert world.run() == 0
    assert (len(world.commands("copyto")), len(world.commands("about"))) == (uploads, abouts) == (4, 4)


def test_a_failed_upload_names_the_step_and_never_shows_the_token(world, capsys):
    world.scenario({"about": {"free": 14 << 30}, "copy_exit": 7,
                    "copy_err": f"ERROR : oauth2: cannot fetch token: refresh_token {SECRET_REFRESH} invalid\n"})
    assert world.run() == 1
    text = capsys.readouterr().err + (world.root / "archive_offsite.log").read_text(encoding="utf-8")
    assert "the upload of" in text and "rclone exit 7" in text
    assert SECRET_REFRESH not in text and SECRET_ACCESS not in text
    assert world.pings[-1][2].startswith("exit 1: keycloak (upload)") and SECRET_REFRESH not in world.pings[-1][2]


def test_a_dry_run_reads_the_remote_and_copies_deletes_and_pings_nothing(world, capsys):
    world.seed("warehouse", warehouse_names(26, 27, 28, 29))
    assert world.run("--dry-run") == 0
    out = capsys.readouterr().out
    assert f"would copy {WAREHOUSE_NEW}" in out and "would delete 2 older" in out and "dry run: nothing was copied or deleted" in out
    assert world.commands("copyto") == [] and world.commands("deletefile") == [] and world.commands("about")
    assert len(world.remote("warehouse")) == 4 and world.pings == []


# ---- the remote: asked what it is before anything is copied --------------------------------------------------------------------------------
def test_a_remote_that_offers_no_hash_is_refused_before_anything_is_copied(world, capsys):
    """Refused, not verified by size alone: older copies are deleted once the newest verifies, so a size-only check that passed a damaged
    copy would trade good copies for it. On OneDrive this is a hash_type of none, or an rclone too old for QuickXorHash."""
    world.seed("warehouse", warehouse_names(26, 27, 28, 29))
    world.scenario({"about": {"free": 14 << 30}, "hashes": []})
    assert world.run() == 1
    assert "offers no hash" in capsys.readouterr().err
    assert [c[2] for c in world.calls()] == ["version", "listremotes", "backend"]
    assert len(world.remote("warehouse")) == 4 and world.pings[-1] == ("offsite-backup-prd", "fail", "exit 1: the preflight")


@pytest.mark.parametrize("scenario, why", [
    ({"version": "rclone v1.60.1-DEV"}, "rclone 1.60 is older than 1.67"),           # Ubuntu 24.04's own
    ({"remotes": {"gdrive": "drive"}}, "the remote onedrive (PGDT_OFFSITE_REMOTE) is not in the rclone configuration"),
])
def test_an_old_rclone_or_a_remote_not_in_the_configuration_is_refused(world, capsys, scenario, why):
    world.scenario({"about": {"free": 14 << 30}, **scenario})
    assert world.run() == 1
    assert why in capsys.readouterr().err
    assert not world.commands("copyto") and not world.commands("deletefile") and not world.commands("hashsum")


def test_a_copy_listed_without_its_hash_does_not_verify_and_no_older_copy_is_deleted(world, capsys):
    world.seed("warehouse", warehouse_names(26, 27, 28, 29))
    world.scenario({"about": {"free": 14 << 30}, "hashless_listing": True})
    assert world.run() == 1
    assert "does not match its size and quickxor hash" in capsys.readouterr().err
    assert world.remote("warehouse") == warehouse_names(26, 27, 28, 29)


@pytest.mark.parametrize("backend, delete, upload, note", [
    ("s3", [], [], "its deletions may land in its trash"),
])
def test_the_deletion_and_upload_flags_follow_the_remotes_backend(world, capsys, backend, delete, upload, note):
    world.seed("warehouse", warehouse_names(26, 27, 28, 29))
    world.scenario({"about": {"free": 14 << 30}, "remotes": {"onedrive": backend}, "hashes": ["md5", "sha1"]})
    assert world.run() == 0
    assert note in capsys.readouterr().out
    assert {tuple(c[2:]) for c in world.commands("copyto")} == {("--checksum", *upload)}
    assert {tuple(c[:-1]) for c in world.commands("deletefile")} == {tuple(delete)}
    assert {c[0] for c in world.commands("hashsum")} == {"md5"}, "the first hash the remote offers"


@pytest.mark.parametrize("offered, passed", [("quickxor", "quickxor"), ("QuickXorHash", "quickxor"), ("SHA-1", "sha1"), ("MD5", "md5")])
def test_the_probe_passes_a_hash_name_rclone_takes_as_an_argument(offered, passed):
    """However `backend features` spells the hash, hashsum and lsjson --hash-type get rclone's own lower-case name."""
    answers = {"version": "rclone v1.75.2\n", "listremotes": "onedrive:   onedrive\n",
               "backend": json.dumps({"Hashes": [offered]})}

    def rc(args, what, timeout, step, **_):
        return 0, answers[args[0]]

    assert oc.probe(rc, "onedrive")["hash"] == passed


def test_the_production_account_copies_pub_and_its_own_keycloak_archives(world, capsys):
    """ESI's production account (conf/deploy/host_tasks.yaml prd_host_timers, off-site copy) sets PGDT_OFFSITE_KINDS=pub,keycloak and a folder
    of its own; its Keycloak archives are prd-<stamp>.7z (db/archive_keycloak.py prd), which the kind keycloak takes as it takes lan's."""
    prd = "prd-20261204T014500Z.7z"
    for p in world.folders["DT_KEYCLOAK_BACKUP_DIR"].iterdir():
        p.unlink()
    world.plant("DT_KEYCLOAK_BACKUP_DIR", prd, seven_zip(payload=b"prd" * 10), age=8100)
    world.plant("DT_KEYCLOAK_BACKUP_DIR", "members-20261204T090000Z.7z", seven_zip(payload=b"by hand" * 3), age=60)   # by hand: never copied
    assert world.run(**{oc.KINDS_SETTING: "pub,keycloak", oc.FOLDER_SETTING: "pgdt_offsite_prd", "DT_BACKUP_DIR": None}) == 0
    assert [c[1] for c in world.commands("copyto")] == [f"onedrive:pgdt_offsite_prd/keycloak/{prd}", f"onedrive:pgdt_offsite_prd/pub/{PUB}"]
    assert "ok: the newest archive of each of the 2 kinds is on onedrive:pgdt_offsite_prd, verified" in capsys.readouterr().out


# ---- append-only mode: the storage's retention policy deletes, never the writer (#486) ----------------------------------------------------
DELETING = ("delete", "deletefile", "purge", "rmdir", "rmdirs", "cleanup", "move", "moveto", "sync", "--onedrive-hard-delete",
            "--onedrive-no-versions", "--max-age", "--min-age", "--delete-before", "--delete-during", "--delete-after", "--delete-excluded")


def deleting_args(world):
    """Every argument of every rclone call that deletes, or that names a flag of a deletion or a pruning."""
    return [a for c in world.calls() for a in c[2:] if a in DELETING or a.startswith(("--max-age", "--min-age", "--delete"))]


def test_in_storage_mode_a_night_over_every_kind_issues_no_deleting_command(world, capsys):
    for kind in ("warehouse", "airflow", "pub", "keycloak"):
        world.seed(kind, warehouse_names(23, 24, 25, 26, 27, 28, 29) if kind == "warehouse" else [])
    assert world.run(**{oc.RETENTION_SETTING: "storage", oc.KEEP_SETTING: "1"}) == 0
    assert [pathlib.Path(c[0]).name for c in world.commands("copyto")] == [KEYCLOAK, WAREHOUSE_NEW, PUB, AIRFLOW]
    assert {tuple(c[2:]) for c in world.commands("copyto")} == {("--checksum",)}
    assert deleting_args(world) == []
    assert world.remote("warehouse") == sorted(warehouse_names(23, 24, 25, 26, 27, 28, 29) + [WAREHOUSE_NEW]), "nothing pruned"
    out = capsys.readouterr().out
    assert "retention: by the storage's policy; this run deletes nothing" in out
    assert out.count("retention: by the storage's policy") == 5 and "deleted" not in out.replace("deletes nothing", "")
    assert world.pings[-1] == ("offsite-backup-prd", "", "")


def test_in_storage_mode_a_copy_that_does_not_verify_fails_by_name_and_nothing_is_deleted(world, capsys):
    world.seed("warehouse", warehouse_names(27, 28, 29))
    world.scenario({"about": {"free": 14 << 30}, "corrupt": True})
    assert world.run(**{oc.RETENTION_SETTING: "storage"}) == 1
    err = capsys.readouterr().err
    assert f"{WAREHOUSE_NEW} on the remote does not match its size and quickxor hash" in err
    assert "left for the storage's retention policy to expire, and nothing was deleted" in err
    assert deleting_args(world) == []
    assert world.remote("warehouse") == sorted(warehouse_names(27, 28, 29) + [WAREHOUSE_NEW]), "the unverified copy stays, by name"
    assert world.pings[-1][2] == "exit 1: keycloak (verification), warehouse (verification), pub (verification), airflow (verification)"


def test_in_storage_mode_a_dry_run_names_no_deletion(world, capsys):
    world.seed("warehouse", warehouse_names(26, 27, 28, 29))
    assert world.run("--dry-run", **{oc.RETENTION_SETTING: "storage"}) == 0
    out = capsys.readouterr().out
    assert f"would copy {WAREHOUSE_NEW}" in out and "would delete" not in out
    assert deleting_args(world) == [] and world.commands("copyto") == []


@pytest.mark.parametrize("value", ["", "client", " Client "])
def test_client_mode_is_the_default_and_still_prunes(world, value):
    world.seed("warehouse", warehouse_names(26, 27, 28, 29))
    assert world.run(**{oc.RETENTION_SETTING: value}) == 0
    assert len(world.commands("deletefile")) == 2


def test_a_malformed_retention_is_refused_before_rclone_is_called(world, capsys):
    assert world.run(**{oc.RETENTION_SETTING: "append"}) == 1
    assert f"{oc.RETENTION_SETTING} must be client or storage (empty for client)" in capsys.readouterr().err
    assert world.calls() == []


def test_a_sharepoint_document_library_is_probed_as_onedrive():
    """rclone's onedrive backend serves a SharePoint document library (drive_type = documentLibrary); the probe reads the backend's type
    from `listremotes --long`, never the drive type, so the library passes as OneDrive does and its hash is still QuickXorHash."""
    answers = {"version": "rclone v1.75.2\n", "listremotes": "lab_backup:   onedrive\n",
               "backend": json.dumps({"Hashes": ["quickxor"]})}

    def rc(args, what, timeout, step, **_):
        return 0, answers[args[0]]

    got = oc.probe(rc, "lab_backup")
    assert (got["type"], got["hash"]) == ("onedrive", "quickxor")
