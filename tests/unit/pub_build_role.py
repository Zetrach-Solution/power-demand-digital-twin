"""pub_build_w as db/pub/grants.yml declares it, without what later migrations added: migrate_pub_202612242301 the area prices, before it
migrate_pub_202612232330 the build record, before it
migrate_pub_202612231301 (#1671) the headroom, and before it migrate_pub_202612230900 (#1613) the series and the means. grants.yml states the role after
the newest migration, so the test of an earlier migration's closing assertions reads the role as it stood before the later ones."""

import pathlib

import yaml

GRANTS = pathlib.Path(__file__).resolve().parents[2] / "db" / "pub" / "grants.yml"
RECORD = "metadata.build_info"  # INSERT alone: SELECT is migrate_pub_202612212000's
AREA_PRICE = "pub.area_price"  # SELECT, INSERT and DELETE: migrate_pub_202612242301
# SELECT, INSERT and UPDATE of their value columns
HEADROOM = ("pub.station_headroom", "pub.headroom_load", "pub.headroom_flags")
SERIES = {
    "select": ["pub.station_mean"],
    "insert": ["pub.station_series", "pub.station_mean"],
}  # pub.station_series SELECT is migrate_pub_202612212000's
SERIES_UPDATE = ("pub.station_series", "pub.station_mean")


def before_area_price():
    """pub_build_w's holdings before migrate_pub_202612242301 (#2082): no SELECT, INSERT or DELETE on pub.area_price."""
    role = yaml.safe_load(GRANTS.read_text(encoding="utf-8"))["roles"]["pub_build_w"]
    for privilege in ("select", "insert", "delete"):
        role[privilege] = [t for t in role[privilege] if t != AREA_PRICE]
    return role


def before_record():
    """pub_build_w's holdings before migrate_pub_202612232330."""
    role = before_area_price()
    role["insert"] = [t for t in role["insert"] if t != RECORD]
    return role


def before_headroom():
    """pub_build_w's holdings before migrate_pub_202612231301."""
    role = before_record()
    for privilege in ("select", "insert"):
        role[privilege] = [t for t in role[privilege] if t not in HEADROOM]
    role["update"] = {t: cs for t, cs in role["update"].items() if t not in HEADROOM}
    return role


def before_series():
    """pub_build_w's holdings before migrate_pub_202612230900."""
    role = before_headroom()
    for privilege, tables in SERIES.items():
        role[privilege] = [t for t in role[privilege] if t not in tables]
    role["update"] = {t: cs for t, cs in role["update"].items() if t not in SERIES_UPDATE}
    return role
