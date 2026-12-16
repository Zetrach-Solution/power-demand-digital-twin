"""PLATEAU buildings (3D City Models, MLIT and the municipalities): every building's attributes in the lakehouse, a 500 m aggregate in the
warehouse, loaded through dlt.

Source: Project PLATEAU's open data (https://www.mlit.go.jp/plateau/open-data/), one CityGML zip per city and edition, listed by the data
catalogue (CATALOGUE_URL: JSON, one entry per city and edition with the CityGML zip's address). Licence PDL-1.0 (PLATEAU Site Policy section 3,
LICENSE_URL): commercial use allowed, the copyright stays with each municipality, the source credited with ATTRIBUTION and the processing stated.
No login and no key.

Three steps, each its own run:
  --catalogue  fetches the catalogue into data/plateau/catalogue.json with a retrieval.json beside it (untracked; the operator pins both in
               data/MANIFEST.yaml). The selection keeps each city's newest edition that has a CityGML zip.
  --lake       for each city of the pinned selection not yet in the lake at that edition (or the cities named by --city), reads only the
               zip's `udx/bldg/*.gml` members and its `codelists/Building_usage.xml` by HTTP range requests (the central directory first,
               then the members in a few large ranges; never the whole zip), through the project's polite client (dt/ingest/polite_http.py:
               robots.txt, a gap of GAP_SECONDS between two requests, a timeout), parses each building, and replaces the city's partition of
               the Iceberg table bronze.plateau_building; then it writes the city's row of bronze.plateau_municipality, which marks the city done.
               A city that stops half way is read again in full on the next run.
  --load       reads the lake, aggregates the buildings on the JIS half mesh, and replaces the three warehouse tables through dlt, with
               ALLOW_DB_WRITE=1. `--check` (the default) prints what the pinned selection holds, with no network and no database.

Parsing. GDAL through pyogrio was tried first (#1221): the wheel's GDAL has no GMLAS driver, and its GML driver stops at the layer list on
PLATEAU's LOD1 solids ("Geometry type is not supported"), so the files are read with a streaming lxml parse, one building at a time. Per
building: gml_id; the city (`municipality_code`, the catalogue's city code: a designated city is published under its city code, not its
wards', and the ward is in building_city_code where the file gives it); the edition; uro's survey year; bldg:usage (the raw code, its label from
the city's Building_usage.xml, and USAGE_GROUPS' group); measured height; storeys above and below ground; year of construction; uro's
totalFloorArea (PLATEAU's own floor area, where the city publishes it); the 2D footprint in EPSG:4326 (lod0FootPrint, else lod0RoofEdge, else
the base of the LOD1 solid; which one is footprint_source), its geodesic area on GRS80, and the half mesh code of its centroid
(dt/grid/jis_mesh.py). JGD2011 coordinates are written as EPSG:4326 unchanged: the two datums agree to within a metre. A value PLATEAU marks
unknown (9999 storeys, a height of -9999, a year outside YEARS) is null.

What lands:
  lake (Iceberg, PyIceberg's catalogue as the scenario results use it: load_catalog(), the REST catalogue on ESI)
    bronze.plateau_building       one row per building, partitioned by municipality_code
    bronze.plateau_municipality   one row per city: its edition, zip, members, building count and a sha256 over its members
  warehouse (public_data, one dlt resource per table, each replaced whole)
    plateau_building_mesh500      one row per half mesh with a building of a covered city: buildings, footprint area and estimated floor area
                                  by usage group, PLATEAU's published floor area beside them. A mesh with no row is unknown, not zero.
    plateau_building_usage        the usage codes: group, the codelists' label, an English label
    plateau_municipality          the cities covered, as bronze.plateau_municipality holds them
Processing, as the licence asks us to state it: the footprint is reduced to 2D and its area computed; the estimated floor area is footprint
area times storeys above ground, which runs above PLATEAU's own published floor area (it counts every storey at the full footprint); the
buildings are summed by half mesh and usage group.

Not here: 3D geometry (LOD1, LOD2), PLATEAU's other themes, and any use of these tables by the estimate.
"""

import copy
import datetime as dt
import hashlib
import io
import json
import re
import zipfile
from collections import Counter
from typing import TYPE_CHECKING

if (
    TYPE_CHECKING
):  # dlt, PyIceberg and pyarrow are imported where they run; --check needs none of them
    from dlt.common.schema.typing import TColumnSchema


class Refused(ValueError):
    pass


# ---- the source ------------------------------------------------------------------------------------------------------------------------
CATALOGUE_URL = "https://api.plateau.reearth.io/datacatalog/plateau-datasets"
PAGE = "https://www.mlit.go.jp/plateau/open-data/"
LICENSE = "PDL-1.0"
LICENSE_URL = "https://www.mlit.go.jp/plateau/site-policy/"
PUBLISHER = "Ministry of Land, Infrastructure, Transport and Tourism (MLIT) and each municipality, Project PLATEAU"
# The credit the licence asks for, verbatim, as escapes so that no literal CJK character is in the code (the language rule). In English:
# 'Source: "3D City Models (Project PLATEAU)" (MLIT and each local government) (<page>), processed by us'.
ATTRIBUTION = (
    "\u51fa\u5178\uff1a\u300c3D\u90fd\u5e02\u30e2\u30c7\u30eb\uff08Project PLATEAU\uff09\u300d"
    "\uff08\u56fd\u571f\u4ea4\u901a\u7701\u3001\u5404\u5730\u65b9\u516c\u5171\u56e3\u4f53\uff09"
    "\uff08https://www.mlit.go.jp/plateau/open-data/\uff09"
    "\u3092\u3082\u3068\u306b\u52a0\u5de5\u3057\u3066\u4f5c\u6210"
)
SOURCE_ID = "mlit_plateau_bldg"
DATASET_NAME = "PLATEAU 3D City Models, buildings (bldg): attributes and 2D footprints"
RAW_DIR = ("plateau",)  # under data/, untracked, pinned in data/MANIFEST.yaml
GAP_SECONDS = 1.5  # between two requests to one host: the source asks for at least 1 s

# The catalogue's fields this module reads. The catalogue is a JSON object whose LIST_KEY holds one entry per city, edition and kind of
# dataset; an entry with a CityGML zip names it under ZIP_KEY. Read by these names alone: a renamed field is refused, never guessed.
LIST_KEY = "datasets"
CITY_KEY = "city_code"
YEAR_KEY = "year"
ZIP_KEY = "citygml_url"

# ---- the files ---------------------------------------------------------------------------------------------------------------------------
BLDG_MEMBER = re.compile(r"(?:^|/)udx/bldg/[^/]+\.gml$")
USAGE_MEMBER = re.compile(r"(?:^|/)codelists/Building_usage\.xml$")
TAIL_BYTES = (
    1 << 20
)  # the first request: the zip's last MiB, which holds the central directory of most city zips
CHUNK_BYTES = 64 << 20  # members read together in one range request, up to this span
GAP_BYTES = 1 << 20  # two members further apart than this are read by separate requests
LOCAL_SLACK = 1024  # past a member's data: its local header's extra field may be longer than the central directory's copy

NS = {
    "gml": "http://www.opengis.net/gml",
    "bldg": "http://www.opengis.net/citygml/building/2.0",
}
URO = "/iur/uro/"  # i-UR's namespaces (1.4, 2.0, 3.x) all hold this; an i-UR element is read by its local name under any of them
# PLATEAU's marks for an unknown value.
UNKNOWN_STOREYS = 9999
YEARS = (1000, 2100)
# Japan, with a margin: a coordinate outside it is a swapped axis or a broken file.
LON_RANGE, LAT_RANGE = (122.0, 154.0), (20.0, 46.0)

# The usage codes of PLATEAU's Building_usage code list, the group each is summed in, and an English label of ours. A building with no
# bldg:usage is in `unknown`; a code not listed here is refused.
GROUPS = ("residential", "commercial", "public", "industrial", "other", "unknown")
USAGE = {
    "401": ("commercial", "business facility (offices)"),
    "402": ("commercial", "commercial facility"),
    "403": ("commercial", "accommodation facility"),
    "404": ("commercial", "mixed commercial facility"),
    "411": ("residential", "detached house"),
    "412": ("residential", "apartment house"),
    "413": ("residential", "house with a shop"),
    "414": ("residential", "apartment house with shops"),
    "415": ("residential", "house with a workshop"),
    "421": ("public", "government office"),
    "422": ("public", "education, culture and welfare facility"),
    "431": ("industrial", "transport and warehouse facility"),
    "441": ("industrial", "factory"),
    "451": ("other", "agriculture, forestry and fishery facility"),
    "452": ("industrial", "supply and treatment facility (utilities)"),
    "453": ("other", "defence facility"),
    "454": ("other", "other"),
    "461": ("unknown", "unknown"),
}


# ---- the catalogue ---------------------------------------------------------------------------------------------------------------------
def selection(doc):
    """[{municipality_code, edition_year, citygml_url}] from the catalogue: each city's newest edition with a CityGML zip, by city code.

    Refused unless the catalogue is an object holding LIST_KEY, some entry names a zip under ZIP_KEY, and every such entry has a 5-digit
    CITY_KEY and a year; two zips for one city and edition are refused (the catalogue would not say which)."""
    entries = doc.get(LIST_KEY) if isinstance(doc, dict) else None
    if not isinstance(entries, list):
        raise Refused(f"the catalogue is not an object with a list {LIST_KEY!r}")
    best: dict[str, tuple[int, str]] = {}
    seen = 0
    for n, e in enumerate(entries, start=1):
        if not isinstance(e, dict) or not e.get(ZIP_KEY):
            continue
        seen += 1
        city, year, url = str(e.get(CITY_KEY) or ""), e.get(YEAR_KEY), str(e[ZIP_KEY])
        if not re.fullmatch(r"[0-9]{5}", city):
            raise Refused(f"entry {n}: {CITY_KEY} {city!r} is not a 5-digit city code")
        if isinstance(year, bool) or not re.fullmatch(r"20[0-9]{2}", str(year)):
            raise Refused(f"entry {n}: {YEAR_KEY} {year!r} is not a year")
        if not re.fullmatch(r"https://[^\s]+\.zip", url):
            raise Refused(f"entry {n}: {ZIP_KEY} {url!r} is not the https address of a zip")
        y = int(str(year))
        if city in best and best[city][0] == y and best[city][1] != url:
            raise Refused(f"entry {n}: city {city} has two zips for {y}")
        if city not in best or y > best[city][0]:
            best[city] = (y, url)
    if not seen:
        keys = sorted({k for e in entries if isinstance(e, dict) for k in e})
        raise Refused(f"no entry names a zip under {ZIP_KEY!r}; the entries' keys are {keys}")
    return [
        {"municipality_code": c, "edition_year": y, "citygml_url": u}
        for c, (y, u) in sorted(best.items())
    ]


# ---- reading the zip by ranges ---------------------------------------------------------------------------------------------------------
class RangeFile(io.RawIOBase):
    """A remote file, read-only and seekable, whose bytes come from `fetch(start, stop)` -> (bytes, whole size); `fetch(-n, None)` is the
    last n bytes. zipfile reads it as it reads a local file. It keeps the tail it read first and the last span it fetched; `prefetch` asks for
    a span in one request, so the members read next come from memory.

    Product: none fits (searched fsspec's HTTPFileSystem/HTTPFile, in the lock, and remotezip). Both read a remote zip by ranges, but each
    sends its requests through its own HTTP session (aiohttp, requests), outside dt/ingest/polite_http.py, which holds the data-engineer
    charter's robots.txt check, the gap between two requests and the project's User-Agent in one place; fsspec's block cache also fetches
    by fixed blocks, not by the members' spans. This class only maps zipfile's seeks and reads onto PoliteClient.get_range."""

    def __init__(self, fetch, tail=TAIL_BYTES):
        self._fetch = fetch
        body, self.size = fetch(-tail, None)
        self.requests = 1
        self.fetched = len(body)
        self._tail = (self.size - len(body), body)
        self._span = (0, b"")
        self._pos = 0

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self._pos

    def seek(self, offset, whence=io.SEEK_SET):
        base = {io.SEEK_SET: 0, io.SEEK_CUR: self._pos, io.SEEK_END: self.size}[whence]
        if base + offset < 0:
            raise OSError("seek before the start of the file")
        self._pos = base + offset
        return self._pos

    def prefetch(self, start, stop):
        stop = min(stop, self.size)
        held = self._cached(start)
        if held is not None and stop <= held[0] + len(
            held[1]
        ):  # in memory already: the tail, or the last span
            return
        if start < stop:
            body, _ = self._fetch(start, stop)
            self.requests += 1
            self.fetched += len(body)
            self._span = (start, body)

    def _cached(self, pos):
        for start, body in (self._span, self._tail):
            if start <= pos < start + len(body):
                return start, body
        return None

    def read(self, size=-1):
        stop = self.size if size is None or size < 0 else min(self.size, self._pos + size)
        out = bytearray()
        while self._pos < stop:
            hit = self._cached(self._pos)
            if hit is None:
                self.prefetch(self._pos, stop)
                continue
            start, body = hit
            piece = body[self._pos - start : stop - start]
            out += piece
            self._pos += len(piece)
        return bytes(out)

    def readinto(self, b):
        data = self.read(len(b))
        b[: len(data)] = data
        return len(data)


def wanted(zf):
    """(the bldg GML members in file order, the Building_usage code list) of an open zip; refused without either."""
    infos = zf.infolist()
    bldg = sorted(
        (i for i in infos if BLDG_MEMBER.search(i.filename)), key=lambda i: i.header_offset
    )
    usage = [i for i in infos if USAGE_MEMBER.search(i.filename)]
    if not bldg:
        raise Refused("the zip holds no udx/bldg/*.gml member")
    if len(usage) != 1:
        raise Refused(f"expected one codelists/Building_usage.xml, found {len(usage)}")
    return bldg, usage[0]


def chunks(infos, limit=CHUNK_BYTES, gap=GAP_BYTES):
    """[(start, stop, [member])]: the members, in file order, grouped into spans read by one request each; a group closes when the next
    member lies more than `gap` past it or would take the span over `limit`."""
    out: list[tuple[int, int, list]] = []
    for i in sorted(infos, key=lambda i: i.header_offset):
        start = i.header_offset
        stop = start + 30 + len(i.filename.encode()) + len(i.extra) + i.compress_size + LOCAL_SLACK
        if out and start - out[-1][1] <= gap and stop - out[-1][0] <= limit:
            out[-1] = (out[-1][0], max(out[-1][1], stop), out[-1][2] + [i])
        else:
            out.append((start, stop, [i]))
    return out


def members(fetch, tail=TAIL_BYTES):
    """(the RangeFile, the usage code list's bytes, an iterator of (member name, bytes)) of a remote zip read through `fetch`: the code list
    first, then the bldg members a chunk at a time. zipfile checks each member's CRC."""
    f = RangeFile(fetch, tail)
    zf = zipfile.ZipFile(f)
    bldg, usage = wanted(zf)
    codelist = zf.read(usage)

    def each():
        with zf:
            for start, stop, group in chunks(bldg):
                f.prefetch(start, stop)
                for i in group:
                    yield i.filename, zf.read(i)

    return f, codelist, each()


# ---- parsing ---------------------------------------------------------------------------------------------------------------------------
def _etree():
    from lxml import etree

    return etree


def usage_labels(raw):
    """{code: label} of a PLATEAU code list (a gml:Dictionary of gml:Definition, gml:name the code and gml:description the label)."""
    etree = _etree()
    try:
        root = etree.fromstring(raw)
    except etree.XMLSyntaxError as e:
        raise Refused(f"Building_usage.xml is not XML: {e}") from e
    out = {}
    for d in root.iter(f"{{{NS['gml']}}}Definition"):
        code, label = (
            d.findtext("gml:name", namespaces=NS),
            d.findtext("gml:description", namespaces=NS),
        )
        if code and label:
            out[code.strip()] = label.strip()
    if not out:
        raise Refused("Building_usage.xml defines no code")
    return out


def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else ""


def _uro(building, name):
    """The text of i-UR attribute `name` of the building: uro:<attribute>/uro:<Object>/uro:<name>, under any i-UR version."""
    for attribute in building:
        if URO not in str(attribute.tag):
            continue
        for obj in attribute:
            for el in obj:
                if _local(el.tag) == name and el.text and el.text.strip():
                    return el.text.strip()
    return None


def _number(text, kind, gml_id, what):
    if text is None:
        return None
    try:
        return kind(text.strip())
    except ValueError as e:
        raise Refused(f"{gml_id}: {what} {text!r} is not a number") from e


def _storeys(building, gml_id, name):
    v = _number(building.findtext(f"bldg:{name}", namespaces=NS), int, gml_id, name)
    return None if v is None or v < 0 or v >= UNKNOWN_STOREYS else v


def _ring(pos_list, gml_id):
    """[(lon, lat, h)] of a gml:posList in EPSG:6697's order (latitude, longitude, height); refused outside Japan."""
    values = _number_list(pos_list, gml_id)
    if len(values) % 3 or len(values) < 12:
        raise Refused(f"{gml_id}: a posList of {len(values)} values is not a ring of 3D positions")
    out = []
    for k in range(0, len(values), 3):
        lat, lon, h = values[k : k + 3]
        if not (LON_RANGE[0] <= lon <= LON_RANGE[1] and LAT_RANGE[0] <= lat <= LAT_RANGE[1]):
            raise Refused(f"{gml_id}: position ({lat}, {lon}) is outside Japan (a swapped axis?)")
        out.append((lon, lat, h))
    return out


def _number_list(text, gml_id):
    try:
        return [float(v) for v in (text or "").split()]
    except ValueError as e:
        raise Refused(f"{gml_id}: a posList holds something not a number") from e


def _polygons(el, gml_id):
    """[(exterior, [interiors])] of every gml:Polygon under `el`, each ring as [(lon, lat, h)]."""
    out = []
    for p in el.iter(f"{{{NS['gml']}}}Polygon"):
        ext = p.findtext("gml:exterior/gml:LinearRing/gml:posList", namespaces=NS)
        if ext is None:
            raise Refused(f"{gml_id}: a polygon with no exterior posList")
        holes = [
            _ring(t, gml_id)
            for t in p.xpath("gml:interior/gml:LinearRing/gml:posList/text()", namespaces=NS)
        ]
        out.append((_ring(ext, gml_id), holes))
    return out


def footprint(building, gml_id):
    """(shapely geometry in lon/lat, source) of the building's 2D footprint, or (None, None): lod0FootPrint, else lod0RoofEdge, else the
    faces of the LOD1 solid that lie at its lowest height."""
    import shapely

    def shape(polys):
        parts = [
            shapely.Polygon([c[:2] for c in ext], [[c[:2] for c in h] for h in holes])
            for ext, holes in polys
        ]
        parts = [shapely.make_valid(p) if not p.is_valid else p for p in parts]
        geom = parts[0] if len(parts) == 1 else shapely.union_all(parts)
        return geom if geom.area > 0 else None

    for tag, source in (("lod0FootPrint", "lod0_footprint"), ("lod0RoofEdge", "lod0_roofedge")):
        el = building.find(f"bldg:{tag}", namespaces=NS)
        if el is not None:
            polys = _polygons(el, gml_id)
            if polys:
                return shape(polys), source
    solid = building.find("bldg:lod1Solid", namespaces=NS)
    if solid is not None:
        polys = _polygons(solid, gml_id)
        if polys:
            low = min(c[2] for ext, _ in polys for c in ext)
            base = [(ext, holes) for ext, holes in polys if max(c[2] for c in ext) <= low + 0.01]
            if base:
                return shape(base), "lod1_base"
    return None, None


_GEOD = None


def area_m2(geom):
    """The geodesic area of a lon/lat geometry on GRS80 (JGD2011's ellipsoid), square metres."""
    global _GEOD
    if _GEOD is None:
        from pyproj import Geod

        _GEOD = Geod(ellps="GRS80")
    return abs(_GEOD.geometry_area_perimeter(geom)[0])


def building_row(b, city, edition, labels):
    """One row of bronze.plateau_building from a bldg:Building element (without the member's name and sha256)."""
    import shapely

    from dt.grid import jis_mesh

    gml_id = b.get(f"{{{NS['gml']}}}id")
    if not gml_id:
        raise Refused("a building without a gml:id")
    usage = (b.findtext("bldg:usage", namespaces=NS) or "").strip() or None
    if usage is not None and usage not in USAGE:
        raise Refused(
            f"{gml_id}: usage code {usage!r} is not in PLATEAU's Building_usage list as this module knows it"
        )
    height = _number(
        b.findtext("bldg:measuredHeight", namespaces=NS), float, gml_id, "measuredHeight"
    )
    built = _number(
        b.findtext("bldg:yearOfConstruction", namespaces=NS), int, gml_id, "yearOfConstruction"
    )
    survey = _number(_uro(b, "surveyYear"), int, gml_id, "surveyYear")
    published = _number(_uro(b, "totalFloorArea"), float, gml_id, "totalFloorArea")
    above = _storeys(b, gml_id, "storeysAboveGround")
    geom, source = footprint(b, gml_id)
    area = area_m2(geom) if geom is not None else None
    mesh = None
    if geom is not None:
        c = geom.centroid
        mesh = jis_mesh.mesh_code(c.y, c.x, 4)
    return {
        "gml_id": gml_id,
        "municipality_code": city,
        "edition_year": edition,
        "survey_year": survey if survey is not None and YEARS[0] <= survey <= YEARS[1] else None,
        "building_city_code": _uro(b, "city"),
        "usage_code": usage,
        "usage_label": labels.get(usage) if usage else None,
        "usage_group": USAGE[usage][0] if usage else "unknown",
        "measured_height_m": height
        if height is not None and 0 < height < UNKNOWN_STOREYS
        else None,
        "storeys_above_ground": above,
        "storeys_below_ground": _storeys(b, gml_id, "storeysBelowGround"),
        "year_of_construction": built
        if built is not None and YEARS[0] <= built <= YEARS[1]
        else None,
        "published_floor_area_m2": published if published is not None and published > 0 else None,
        "footprint_wkb": shapely.to_wkb(geom) if geom is not None else None,
        "footprint_source": source,
        "footprint_area_m2": area,
        "estimated_floor_area_m2": area * above if area is not None and above else None,
        "mesh_code": mesh,
    }


def buildings(raw_gml, city, edition, labels):
    """The rows of one bldg GML member, one per top-level bldg:Building, streamed: each element is dropped once read."""
    etree = _etree()
    tag = f"{{{NS['bldg']}}}Building"
    try:
        for _, el in etree.iterparse(io.BytesIO(raw_gml), events=("end",), tag=tag, huge_tree=True):
            yield building_row(el, city, edition, labels)
            el.clear()
            while el.getprevious() is not None:
                del el.getparent()[0]
    except etree.XMLSyntaxError as e:
        raise Refused(f"not XML: {e}") from e


def sha256(raw):
    return hashlib.sha256(raw).hexdigest()


def read_city(fetch, city, edition, tail=TAIL_BYTES):
    """(building rows, the city's row of bronze.plateau_municipality, the RangeFile) of one city's zip read through `fetch`. Refused when a
    gml_id repeats in the city or the city has no building."""
    f, codelist, each = members(fetch, tail)
    labels = usage_labels(codelist)
    rows, digest, n_members, seen = [], hashlib.sha256(), 0, set()
    for name, raw in each:
        n_members += 1
        sha = sha256(raw)
        digest.update(f"{name}\t{sha}\n".encode())
        for r in buildings(raw, city, edition, labels):
            if r["gml_id"] in seen:
                raise Refused(f"{city}: gml_id {r['gml_id']} repeats")
            seen.add(r["gml_id"])
            rows.append(r | {"source_member": name, "source_sha256": sha})
    if not rows:
        raise Refused(f"{city}: no building")
    city_row = {
        "municipality_code": city,
        "edition_year": edition,
        "zip_bytes": f.size,
        "gml_members": n_members,
        "buildings": len(rows),
        "buildings_placed": sum(1 for r in rows if r["mesh_code"]),
        "source_sha256": digest.hexdigest(),
    }
    return rows, city_row, f


# ---- the lake --------------------------------------------------------------------------------------------------------------------------
NAMESPACE = "bronze"  # orchestration/lake/bootstrap.py makes it
BUILDING_TABLE = (NAMESPACE, "plateau_building")
CITY_TABLE = (NAMESPACE, "plateau_municipality")


def _lake_schemas():
    from pyiceberg.schema import Schema
    from pyiceberg.types import (
        BinaryType,
        DoubleType,
        IntegerType,
        LongType,
        NestedField,
        StringType,
    )

    def f(i, name, kind, required=False, doc=None):
        return NestedField(i, name, kind(), required=required, doc=doc)

    building = Schema(
        f(1, "gml_id", StringType, True, "The building's gml:id"),
        f(
            2,
            "municipality_code",
            StringType,
            True,
            "The catalogue's 5-digit city code; a designated city's, not its wards'",
        ),
        f(3, "edition_year", IntegerType, True, "The PLATEAU edition (year) read"),
        f(4, "survey_year", IntegerType),
        f(
            5,
            "building_city_code",
            StringType,
            doc="uro:city of the building where given: a ward's code in a designated city",
        ),
        f(6, "usage_code", StringType, doc="bldg:usage, raw"),
        f(7, "usage_label", StringType, doc="The code's label in the city's Building_usage.xml"),
        f(8, "usage_group", StringType, True),
        f(9, "measured_height_m", DoubleType),
        f(10, "storeys_above_ground", IntegerType),
        f(11, "storeys_below_ground", IntegerType),
        f(12, "year_of_construction", IntegerType),
        f(
            13,
            "published_floor_area_m2",
            DoubleType,
            doc="uro:totalFloorArea, PLATEAU's own floor area",
        ),
        f(
            14,
            "footprint_wkb",
            BinaryType,
            doc="The 2D footprint, WKB, EPSG:4326 (longitude, latitude)",
        ),
        f(15, "footprint_source", StringType, doc="lod0_footprint, lod0_roofedge or lod1_base"),
        f(16, "footprint_area_m2", DoubleType, doc="Geodesic area on GRS80"),
        f(
            17,
            "estimated_floor_area_m2",
            DoubleType,
            doc="footprint_area_m2 times storeys_above_ground",
        ),
        f(18, "mesh_code", StringType, doc="JIS half mesh (9 digits) of the footprint's centroid"),
        f(19, "source_member", StringType, True, doc="The zip member read"),
        f(20, "source_sha256", StringType, True, doc="sha256 of the member's bytes"),
        identifier_field_ids=[2, 1],
    )
    city = Schema(
        f(1, "municipality_code", StringType, True),
        f(2, "edition_year", IntegerType, True),
        f(3, "citygml_url", StringType, True),
        f(4, "zip_bytes", LongType, True),
        f(5, "gml_members", IntegerType, True),
        f(6, "buildings", LongType, True),
        f(7, "buildings_placed", LongType, True, doc="Buildings with a footprint, so a half mesh"),
        f(
            8,
            "source_sha256",
            StringType,
            True,
            doc="sha256 over the members' names and sha256s, in file order",
        ),
        f(9, "written_at", StringType, True, doc="UTC, ISO 8601"),
        identifier_field_ids=[1],
    )
    return building, city


def ensure_tables(catalog):
    """Create bronze.plateau_building (partitioned by municipality_code, sorted by mesh_code) and bronze.plateau_municipality where they
    do not exist yet; existing tables are left as they are."""
    from pyiceberg.partitioning import PartitionField, PartitionSpec
    from pyiceberg.table.sorting import SortField, SortOrder
    from pyiceberg.transforms import IdentityTransform

    building, city = _lake_schemas()
    catalog.create_namespace_if_not_exists(NAMESPACE)
    note = {
        "license": LICENSE,
        "license-url": LICENSE_URL,
        "attribution": ATTRIBUTION,
        "loader": "dt/ingest/plateau_buildings.py",
    }
    catalog.create_table_if_not_exists(
        BUILDING_TABLE,
        schema=building,
        partition_spec=PartitionSpec(
            PartitionField(
                source_id=2, field_id=1000, transform=IdentityTransform(), name="municipality_code"
            )
        ),
        sort_order=SortOrder(SortField(source_id=18, transform=IdentityTransform())),
        properties={"comment": "PLATEAU buildings, one row per building (#1221)", **note},
    )
    catalog.create_table_if_not_exists(
        CITY_TABLE,
        schema=city,
        properties={"comment": "PLATEAU cities in the lake, one row per city (#1221)", **note},
    )


def _arrow(table, rows):
    import pyarrow as pa

    schema = table.schema().as_arrow()
    return pa.Table.from_pylist(rows, schema=schema)


def _eq(column, value):
    from pyiceberg.expressions import EqualTo

    # PyIceberg 0.12's predicates are pydantic models with their own __init__ (term, literal); mypy reads pydantic's field signature.
    return EqualTo(column, value)  # type: ignore[call-arg]


def write_city(catalog, rows, city_row, url, now=None):
    """Replace the city's partition of bronze.plateau_building with `rows`, then its row of bronze.plateau_municipality (the mark that the
    city is done). Returns the building table's new snapshot id."""
    city = city_row["municipality_code"]
    if {r["municipality_code"] for r in rows} != {city}:
        raise Refused(f"{city}: rows of another city")
    table = catalog.load_table(BUILDING_TABLE)
    table.overwrite(_arrow(table, rows), overwrite_filter=_eq("municipality_code", city))
    snapshot = table.current_snapshot()
    done = catalog.load_table(CITY_TABLE)
    written = (now or dt.datetime.now(dt.UTC)).isoformat(timespec="seconds")
    done.overwrite(
        _arrow(done, [city_row | {"citygml_url": url, "written_at": written}]),
        overwrite_filter=_eq("municipality_code", city),
    )
    return snapshot.snapshot_id if snapshot else None


def lake_cities(catalog):
    """{municipality_code: row} of bronze.plateau_municipality."""
    return {
        r["municipality_code"]: r
        for r in catalog.load_table(CITY_TABLE).scan().to_arrow().to_pylist()
    }


def due(chosen, done, only=()):
    """The entries of the selection to read: those named in `only`, else those the lake does not hold at their edition."""
    if only:
        unknown = sorted(set(only) - {e["municipality_code"] for e in chosen})
        if unknown:
            raise Refused(f"not in the selection: {', '.join(unknown)}")
        return [e for e in chosen if e["municipality_code"] in only]
    return [
        e
        for e in chosen
        if (done.get(e["municipality_code"]) or {}).get("edition_year") != e["edition_year"]
    ]


# ---- the aggregate ---------------------------------------------------------------------------------------------------------------------
AGG_FIELDS = (
    "mesh_code",
    "usage_group",
    "usage_code",
    "usage_label",
    "footprint_area_m2",
    "estimated_floor_area_m2",
    "published_floor_area_m2",
)


def city_buildings(catalog, city):
    """The columns of AGG_FIELDS of one city's buildings in the lake, as an Arrow table."""
    table = catalog.load_table(BUILDING_TABLE)
    return table.scan(
        row_filter=_eq("municipality_code", city), selected_fields=AGG_FIELDS
    ).to_arrow()


def aggregate(tables):
    """(mesh rows, {(usage_code, usage_label): buildings}) from Arrow tables of AGG_FIELDS (one per city): per half mesh, the buildings, the
    footprint area and the estimated floor area of each usage group, PLATEAU's published floor area and how many buildings carry it, and how
    many have no estimate (no storeys). A building with no footprint has no mesh and is left out of the meshes."""
    import pyarrow as pa
    import pyarrow.compute as pc

    parts: list = []
    labels: Counter = Counter()
    for t in tables:
        for r in (
            t.group_by(["usage_code", "usage_label"])
            .aggregate([("usage_group", "count")])
            .to_pylist()
        ):
            if r["usage_code"] is not None:
                labels[(r["usage_code"], r["usage_label"])] += r["usage_group_count"]
        t = t.filter(pc.is_valid(t["mesh_code"]))
        parts.append(
            t.group_by(["mesh_code", "usage_group"]).aggregate(
                [
                    ("usage_group", "count"),
                    ("footprint_area_m2", "sum"),
                    ("estimated_floor_area_m2", "sum"),
                    ("estimated_floor_area_m2", "count"),
                    ("published_floor_area_m2", "sum"),
                    ("published_floor_area_m2", "count"),
                ]
            )
        )
    if not parts:
        return [], labels
    both = (
        pa.concat_tables(parts)
        .group_by(["mesh_code", "usage_group"])
        .aggregate(
            [
                ("usage_group_count", "sum"),
                ("footprint_area_m2_sum", "sum"),
                ("estimated_floor_area_m2_sum", "sum"),
                ("estimated_floor_area_m2_count", "sum"),
                ("published_floor_area_m2_sum", "sum"),
                ("published_floor_area_m2_count", "sum"),
            ]
        )
    )
    meshes: dict[str, dict] = {}
    for r in both.to_pylist():
        m = meshes.setdefault(r["mesh_code"], _empty_mesh(r["mesh_code"]))
        g, n = r["usage_group"], r["usage_group_count_sum"]
        m["buildings"] += n
        m[f"buildings_{g}"] += n
        m[f"footprint_area_m2_{g}"] += r["footprint_area_m2_sum_sum"] or 0.0
        m[f"estimated_floor_area_m2_{g}"] += r["estimated_floor_area_m2_sum_sum"] or 0.0
        m["published_floor_area_m2"] += r["published_floor_area_m2_sum_sum"] or 0.0
        m["buildings_with_published_floor_area"] += r["published_floor_area_m2_count_sum"]
        m["buildings_without_estimate"] += n - r["estimated_floor_area_m2_count_sum"]
    return [meshes[k] for k in sorted(meshes)], labels


def _empty_mesh(mesh):
    row: dict = {"mesh_code": mesh, "covered": True, "buildings": 0}
    for g in GROUPS:
        row |= {
            f"buildings_{g}": 0,
            f"footprint_area_m2_{g}": 0.0,
            f"estimated_floor_area_m2_{g}": 0.0,
        }
    return row | {
        "published_floor_area_m2": 0.0,
        "buildings_with_published_floor_area": 0,
        "buildings_without_estimate": 0,
    }


def usage_rows(labels):
    """The rows of plateau_building_usage: every code of USAGE, with the label the code lists give it most often (none if never seen)."""
    rows = []
    for code, (group, en) in USAGE.items():
        seen = Counter({label: n for (c, label), n in labels.items() if c == code and label})
        rows.append(
            {
                "usage_code": code,
                "usage_group": group,
                "label_ja": seen.most_common(1)[0][0] if seen else None,
                "label_en": en,
            }
        )
    return rows


# ---- the load, through dlt -----------------------------------------------------------------------------------------------------------
# As the ingestion pilot (dt/ingest/national_holidays.py, #1173, decision 0059), the KSJ railway slice (#1217) and the economic census slice
# (#1219): dlt writes the rows, with no SQL of ours; every table is replaced by insert-from-staging, all or nothing per table; the schema contract
# is frozen, and Platform's migration (migrate_202612162100) owns the DDL.
DATASET = "public_data"
STAGING_SCHEMA = "staging"
REPLACE_STRATEGY = "insert-from-staging"
PIPELINE = "plateau_buildings"  # dlt's pipeline and schema name, as _dlt_version and _dlt_loads record them
MESH_TABLE = "plateau_building_mesh500"
USAGE_TABLE = "plateau_building_usage"
CITY_WAREHOUSE_TABLE = "plateau_municipality"
TABLES = (MESH_TABLE, USAGE_TABLE, CITY_WAREHOUSE_TABLE)


def _col(name, data_type, nullable=False, precision=None) -> "TColumnSchema":
    """One of dlt's column hints, naming itself; a precision of 16 on bigint is PostgreSQL's smallint."""
    c: TColumnSchema = {"name": name, "data_type": data_type, "nullable": nullable}
    if precision:
        c["precision"] = precision
    return c


def _columns(*cols):
    """{name: hint}, in the order given."""
    return {str(c["name"]): c for c in cols}


def _group_columns():
    out = []
    for g in GROUPS:
        out += [
            _col(f"buildings_{g}", "bigint"),
            _col(f"footprint_area_m2_{g}", "double"),
            _col(f"estimated_floor_area_m2_{g}", "double"),
        ]
    return out


_DLT = [_col("_dlt_load_id", "text"), _col("_dlt_id", "text")]
# The columns dlt writes to each table, in the order the migration creates them; the last two are dlt's own (the load and the row).
COLUMNS: "dict[str, dict[str, TColumnSchema]]" = {
    MESH_TABLE: _columns(
        _col("mesh_code", "text"),
        _col("covered", "bool"),
        _col("buildings", "bigint"),
        *_group_columns(),
        _col("published_floor_area_m2", "double"),
        _col("buildings_with_published_floor_area", "bigint"),
        _col("buildings_without_estimate", "bigint"),
        _col("source_id", "text"),
        _col("load_batch_id", "bigint"),
        *_DLT,
    ),
    USAGE_TABLE: _columns(
        _col("usage_code", "text"),
        _col("usage_group", "text"),
        _col("label_ja", "text", nullable=True),
        _col("label_en", "text"),
        *_DLT,
    ),
    CITY_WAREHOUSE_TABLE: _columns(
        _col("municipality_code", "text"),
        _col("edition_year", "bigint", precision=16),
        _col("citygml_url", "text"),
        _col("zip_bytes", "bigint"),
        _col("gml_members", "bigint"),
        _col("buildings", "bigint"),
        _col("buildings_placed", "bigint"),
        _col("source_sha256", "text"),
        _col("source_id", "text"),
        _col("load_batch_id", "bigint"),
        *_DLT,
    ),
}
# Every relation the load touches. The four of dlt's own came with the pilot's migrate_202612152330; migrate_202612162100 creates the rest.
DLT_RELATIONS = (
    f"{DATASET}._dlt_loads",
    f"{DATASET}._dlt_version",
    f"{DATASET}._dlt_pipeline_state",
    f"{STAGING_SCHEMA}._dlt_version",
)
RELATIONS = (
    tuple(f"{DATASET}.{t}" for t in TABLES)
    + tuple(f"{STAGING_SCHEMA}.{t}" for t in TABLES)
    + DLT_RELATIONS
)
# dlt reads and appends to every relation, and empties each table and its staging copy with TRUNCATE (insert-from-staging).
TRUNCATED = RELATIONS[: 2 * len(TABLES)]
PRIVILEGES = [(r, p) for r in RELATIONS for p in ("SELECT", "INSERT")] + [
    (r, "TRUNCATE") for r in TRUNCATED
]
_CITY_COLUMNS = (
    "municipality_code",
    "edition_year",
    "citygml_url",
    "zip_bytes",
    "gml_members",
    "buildings",
    "buildings_placed",
    "source_sha256",
)


def warehouse_data(meshes, labels, cities, batch_id):
    """{table: rows} dlt loads: the meshes and the cities with the source and the batch, and the usage lookup. Refused with no mesh."""
    if not meshes:
        raise Refused("no mesh to load: is the lake empty?")
    extra = {"source_id": SOURCE_ID, "load_batch_id": int(batch_id)}
    return {
        MESH_TABLE: [m | extra for m in meshes],
        USAGE_TABLE: usage_rows(labels),
        CITY_WAREHOUSE_TABLE: [
            {k: c[k] for k in _CITY_COLUMNS} | extra
            for c in sorted(cities, key=lambda c: c["municipality_code"])
        ],
    }


def destination_options():
    """As the pilot's: replace through a staging copy, in the scratch schema `staging`."""
    return {"replace_strategy": REPLACE_STRATEGY, "staging_dataset_name_layout": STAGING_SCHEMA}


def postgres_destination():
    """dlt's postgres destination over the session's DSN, built as the pilot builds it."""
    from dt.db import client
    from dt.ingest import national_holidays

    creds = national_holidays.postgres_credentials(client.dsn_fields())
    import dlt

    return dlt.destinations.postgres(
        credentials=creds, create_indexes=False, **destination_options()
    )


def schema():
    """dlt's schema with every table already in it, complete: a frozen contract refuses a table new to the schema, and these are the migration's."""
    import dlt
    from dlt.common.schema.utils import new_table

    s = dlt.Schema(PIPELINE)
    for t in TABLES:
        s.update_table(
            new_table(
                t, write_disposition="replace", columns=list(copy.deepcopy(COLUMNS[t]).values())
            )
        )
    return s


def source(data):
    """The dlt source: one resource per table of `data` ({table: rows}), each replaced whole, under a frozen schema contract."""
    import dlt

    if set(data) != set(TABLES):
        raise Refused(
            f"the load needs every table: missing {sorted(set(TABLES) - set(data))}, unexpected {sorted(set(data) - set(TABLES))}"
        )

    @dlt.source(
        schema=schema(), schema_contract="freeze"
    )  # the source's name is its schema's, PIPELINE
    def plateau_buildings():
        return [
            dlt.resource(
                data[t],
                name=t,
                table_name=t,
                write_disposition="replace",
                columns=copy.deepcopy(COLUMNS[t]),
                schema_contract="freeze",
            )
            for t in TABLES
        ]

    return plateau_buildings()


def run(data, destination, pipelines_dir):
    """Load `data` ({table: rows}) through dlt and return dlt's load id; dlt's working state goes to `pipelines_dir`, telemetry is off."""
    import os

    os.environ["RUNTIME__DLTHUB_TELEMETRY"] = "false"
    import dlt

    pipeline = dlt.pipeline(
        pipeline_name=PIPELINE,
        destination=destination,
        dataset_name=DATASET,
        pipelines_dir=str(pipelines_dir),
    )
    info = pipeline.run(source(data))
    info.raise_on_failed_jobs()
    (load_id,) = info.loads_ids
    return load_id


# ---- the operator's run ----------------------------------------------------------------------------------------------------------------
MISSING_SQL = "SELECT coalesce(string_agg(t, ', '), '') FROM unnest(%s::text[]) t WHERE to_regclass(t) IS NULL"
UNPRIVILEGED_SQL = (
    "SELECT coalesce(string_agg(t || ' ' || p, ', '), '') FROM unnest(%s::text[], %s::text[]) AS g(t, p) "
    "WHERE NOT has_table_privilege(t, p)"
)
CATALOGUE_SQL = """
INSERT INTO metadata.source_catalog(source_id, dataset_name, provider, tier, category, official_url, download_url, license,
  data_period, original_format, file_name, local_path, file_size_bytes, encoding, download_date, registered_by, notes)
VALUES(%s, %s, 'MLIT and municipalities (Project PLATEAU)', 'public', 'buildings', %s, %s, %s, %s, 'CityGML 2.0 (zip per city, bldg members read by range)',
  %s, %s, %s, 'utf-8', %s, 'plateau_buildings', %s)
ON CONFLICT (source_id) DO UPDATE SET download_url = EXCLUDED.download_url, license = EXCLUDED.license, data_period = EXCLUDED.data_period,
  file_size_bytes = EXCLUDED.file_size_bytes, download_date = EXCLUDED.download_date, notes = EXCLUDED.notes, registered_at = now()
"""
RAW_INGESTION_SQL = (
    "INSERT INTO metadata.raw_ingestion (source_id, target_schema, target_table, loader_script, git_commit, status, "
    "loaded_by, notes) VALUES (%s, 'public_data', %s, 'dt/ingest/plateau_buildings.py', %s, 'partial', 'plateau_buildings', %s) "
    "RETURNING ingestion_id"
)
BATCH_DONE_SQL = "UPDATE metadata.raw_ingestion SET rows_loaded = %s, status = 'success', notes = notes || ' ' || %s WHERE ingestion_id = %s"
# The rows each table holds from dlt load %(load)s, as 'table=count' pairs in TABLES' order: one statement, the table names written out.
LANDED_SQL = (
    "SELECT string_agg(t || '=' || n, ',' ORDER BY o) FROM ("
    "SELECT 1 o, 'plateau_building_mesh500' t, count(*) n FROM public_data.plateau_building_mesh500 WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 2, 'plateau_building_usage', count(*) FROM public_data.plateau_building_usage WHERE _dlt_load_id = %(load)s UNION ALL "
    "SELECT 3, 'plateau_municipality', count(*) FROM public_data.plateau_municipality WHERE _dlt_load_id = %(load)s"
    ") c"
)


def catalogue_params(cities, retrieved):
    """The bound values of CATALOGUE_SQL, from the cities loaded ({municipality_code, edition_year, zip_bytes} each)."""
    years = sorted({c["edition_year"] for c in cities})
    return [
        SOURCE_ID,
        DATASET_NAME,
        PAGE,
        CATALOGUE_URL,
        f"{LICENSE} ({LICENSE_URL}); attribution: {ATTRIBUTION}; processed: footprints reduced to 2D, floor area estimated as footprint "
        "times storeys above ground, summed by 500 m mesh and usage group",
        f"editions {years[0]} to {years[-1]}, the newest per city" if years else "none",
        f"the CityGML zip of each of {len(cities)} cities",
        "lake: bronze.plateau_building",
        int(sum(c["zip_bytes"] for c in cities)),
        str(retrieved),
        f"{len(cities)} cities; only udx/bldg/*.gml and codelists/Building_usage.xml read, by HTTP range",
    ]


def expected_landed(data):
    """What LANDED_SQL answers when every row of `data` ({table: rows}) landed."""
    return ",".join(f"{t}={len(data[t])}" for t in TABLES)


def preflight(query):
    """Stop before any write unless every relation of the load exists and the session's role holds PRIVILEGES on them (`query` is dt.db.text)."""
    missing = query(MISSING_SQL, params=[list(RELATIONS)]).strip()
    if missing:
        raise SystemExit(
            f"[plateau_buildings] missing: {missing}; they arrive with Platform's migrations, never from this loader"
        )
    lacking = query(
        UNPRIVILEGED_SQL, params=[[r for r, _ in PRIVILEGES], [p for _, p in PRIVILEGES]]
    ).strip()
    if lacking:
        raise SystemExit(
            f"[plateau_buildings] the session's role does not hold: {lacking}; a grant is Platform's, by migration"
        )


def fetch_catalogue(root, client=None, now=None):
    """Download the catalogue into data/plateau/catalogue.json and write retrieval.json beside it; returns the selection."""
    from dt.ingest import polite_http

    client = client or polite_http.PoliteClient(gap=GAP_SECONDS)
    body, _ = client.get(CATALOGUE_URL)
    chosen = selection(json.loads(body))
    base = root.joinpath("data", *RAW_DIR)
    base.mkdir(parents=True, exist_ok=True)
    (base / "catalogue.json").write_bytes(body)
    record = {
        "retrieved_at": (now or dt.datetime.now(dt.UTC)).isoformat(timespec="seconds"),
        "user_agent": polite_http.USER_AGENT,
        "catalogue_url": CATALOGUE_URL,
        "cities": len(chosen),
    }
    (base / "retrieval.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return chosen


def pinned_selection(root, verify=None):
    """(the selection, the retrieval date) from the pinned data/plateau/catalogue.json and retrieval.json; `verify(path)` raises for a file
    the manifest does not pin (the manifest's check by default)."""
    if verify is None:
        from dt.ingest import flow_source_hash as fsh

        manifest = fsh.load_manifest(root)

        def verify(path):
            return fsh.verified_sha256(path, root, manifest)

    base = root.joinpath("data", *RAW_DIR)
    paths = (base / "catalogue.json", base / "retrieval.json")
    for p in paths:
        if not p.is_file():
            raise SystemExit(
                f"[plateau_buildings] no {p.name} at {p}; run --catalogue, then pin it"
            )
        verify(p)
    chosen = selection(json.loads(paths[0].read_bytes()))
    return chosen, json.loads(paths[1].read_text(encoding="utf-8"))["retrieved_at"][:10]


def summary(chosen):
    """The lines --check prints: the cities and their editions."""
    years = Counter(e["edition_year"] for e in chosen)
    return [
        f"{len(chosen)} cities, the newest edition of each: "
        + ", ".join(f"{y} {n}" for y, n in sorted(years.items()))
    ]


def _fetcher(client, url):
    def fetch(start, stop):
        return client.get_range(url, start, stop)

    return fetch


def lake(root, catalog, only=(), client=None):
    """Read every city due (`due`) into the lake, one at a time; prints a line per city. Returns the cities read."""
    from dt.ingest import polite_http

    client = client or polite_http.PoliteClient(gap=GAP_SECONDS)
    chosen, _ = pinned_selection(root)
    ensure_tables(catalog)
    todo = due(chosen, lake_cities(catalog), only)
    for n, e in enumerate(todo, start=1):
        rows, city_row, f = read_city(
            _fetcher(client, e["citygml_url"]), e["municipality_code"], e["edition_year"]
        )
        write_city(catalog, rows, city_row, e["citygml_url"])
        print(
            f"[plateau_buildings] {n}/{len(todo)} {e['municipality_code']} {e['edition_year']}: {city_row['buildings']} buildings "
            f"({city_row['buildings_placed']} placed), {city_row['gml_members']} members; {f.fetched} of {f.size} bytes in {f.requests} requests"
        )
    return todo


def main(argv=None):
    """`--catalogue` fetches the catalogue (pin it afterwards). `--lake [--city CODE ...]` reads the cities due into the lake. `--check` (the
    default) prints the pinned selection, with no network and no database. `--load` aggregates the lake and writes the warehouse, with
    ALLOW_DB_WRITE=1, over the session's DSN. The lake is PyIceberg's own configuration (load_catalog()). Run as
    `dt.ingest.plateau_buildings:main` (orchestration/pgdt_pins.call)."""
    import os
    import pathlib
    import sys

    argv = sys.argv[1:] if argv is None else argv
    if (
        "--load" in argv and os.environ.get("ALLOW_DB_WRITE") != "1"
    ):  # before anything is read or opened
        raise SystemExit(
            "[plateau_buildings] --load writes the database; set ALLOW_DB_WRITE=1 to mean it"
        )
    root = pathlib.Path(__file__).resolve().parents[2]
    if "--catalogue" in argv:
        chosen = fetch_catalogue(root)
        print(
            f"[plateau_buildings] catalogue fetched: {len(chosen)} cities; pin it with governance/data_manifest.py --write"
        )
        return 0
    chosen, retrieved = pinned_selection(root)
    for line in summary(chosen):
        print("[plateau_buildings] " + line)
    if "--lake" not in argv and "--load" not in argv:
        return 0
    from pyiceberg.catalog import load_catalog

    catalog = load_catalog()
    if "--lake" in argv:
        only = tuple(argv[k + 1] for k, a in enumerate(argv[:-1]) if a == "--city")
        lake(root, catalog, only)
        return 0
    import subprocess
    import tempfile

    done = lake_cities(catalog)
    missing = [e["municipality_code"] for e in due(chosen, done)]
    if missing:
        raise SystemExit(
            f"[plateau_buildings] the lake lacks {len(missing)} cities at their edition: {' '.join(missing[:20])}; run --lake"
        )
    cities = [done[e["municipality_code"]] for e in chosen]
    meshes, labels = aggregate(city_buildings(catalog, c["municipality_code"]) for c in cities)
    destination = (
        postgres_destination()
    )  # stops here, before any write, when the session has no DSN
    git = subprocess.run(
        ["git", "-C", str(root), "rev-parse", "--short", "HEAD"], capture_output=True, text=True
    ).stdout.strip()
    from dt import db
    from dt.db import lock
    from dt.ingest import flow_reload

    lock.acquire_for_process("plateau_buildings")
    preflight(db.text)
    db.execute(CATALOGUE_SQL, params=catalogue_params(cities, retrieved))
    found = re.search(
        r"\d+",
        db.text(RAW_INGESTION_SQL, params=[SOURCE_ID, MESH_TABLE, git, f"{len(cities)} cities"]),
    )
    if not found:
        raise SystemExit("[plateau_buildings] no batch id")
    batch = found.group(0)
    flow_reload.track_batch(
        db.text, batch
    )  # a batch that does not finish is marked 'failed' on the way out
    data = warehouse_data(meshes, labels, cities, batch)
    with tempfile.TemporaryDirectory(prefix="pgdt-dlt-") as work:
        try:
            load_id = run(data, destination, work)
        except Exception as e:  # dlt's PipelineStepFailed, or a refusal
            raise SystemExit(f"[plateau_buildings] the load failed: {str(e)[:600]}") from e
    landed = db.text(LANDED_SQL, params={"load": load_id}).strip()
    if landed != expected_landed(data):
        raise SystemExit(
            f"[plateau_buildings] dlt load {load_id}: landed {landed}, expected {expected_landed(data)}"
        )
    db.execute(BATCH_DONE_SQL, params=[len(data[MESH_TABLE]), "dlt_load_id=" + load_id, int(batch)])
    flow_reload.batch_succeeded(batch)
    print(
        f"[plateau_buildings] dlt load {load_id}: "
        + "; ".join(f"{t} {len(data[t])}" for t in TABLES)
        + f"; {sum(c['buildings'] for c in cities)} buildings"
    )
    return 0
