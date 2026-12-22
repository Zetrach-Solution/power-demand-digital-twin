"""pub_build_w as db/pub/grants.yml declares it, without what migrate_pub_202612230900 (#1613) added: the series and the means. grants.yml states the role
after the newest migration, so the test of an earlier migration's closing assertions reads the role as it stood before this one."""

import pathlib

import yaml

GRANTS = pathlib.Path(__file__).resolve().parents[2] / "db" / "pub" / "grants.yml"
SERIES = {
    "select": ["pub.station_mean"],
    "insert": ["pub.station_series", "pub.station_mean"],
}  # pub.station_series SELECT is migrate_pub_202612212000's
SERIES_UPDATE = ("pub.station_series", "pub.station_mean")


def before_series():
    """pub_build_w's holdings before migrate_pub_202612230900."""
    role = yaml.safe_load(GRANTS.read_text(encoding="utf-8"))["roles"]["pub_build_w"]
    for privilege, tables in SERIES.items():
        role[privilege] = [t for t in role[privilege] if t not in tables]
    role["update"] = {t: cs for t, cs in role["update"].items() if t not in SERIES_UPDATE}
    return role
