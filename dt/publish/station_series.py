"""The hourly series of the register stations, as the publication database stores them: pub.station_series (net, gross, PV as float16 runs of the year's hours) and pub.station_mean.

Source: the hourly export (dt/publish/hourly_export.py), one file per engine id, three float16 runs of the hours of its manifest's fiscal year (net, gross, PV, in MW). The register station reaches its
file the way the card and the register CSV do: tier file entry -> engine id -> `hourly_export.station_path`. A station gets a series row exactly where the card draws a line
(`station_card.draws_series`); a station with no series, or one that would be a sum of several, gets no row and never a summed or invented one.

Nothing here touches a database. `plan` reads and checks every file against the manifest (size, sha256, finite values) and returns the rows in byte order of the
station key. The station key is the register key UTILITY/station_id, not the engine id.
"""

import hashlib

import numpy as np

from dt.publish import hourly_export as he
from dt.publish import station_card as sc


class SeriesStop(SystemExit):
    """A rule failed; raised before anything is sent to a database."""


def drawn(notes):
    """[(register key, area, engine id)] for every station whose card draws a line, in byte order of the key."""
    out = []
    for key in sorted(notes["stations"], key=lambda k: k.encode("utf-8")):
        area, sid = key.split("/", 1)
        c = sc.card(notes, area, sid, "en")
        if sc.draws_series(c) and c["engine_ids"]:
            out.append((key, area, c["engine_ids"][0]))
    return out


def mean(run):
    """The arithmetic mean of one float16 run, taken in float64 and stored as a 4-byte real (the column's type)."""
    return float(np.float32(np.frombuffer(run, dtype="<f2").astype(np.float64).mean()))


def plan(notes, manifest, fetch):
    """Rows for every drawn station: {key, net, gross, pv (bytes), md5, mean_net, mean_pv}. `manifest` is the export's; its fiscal_year gives the files' length.
    `fetch(path)` returns a file's bytes. Stops on a manifest without a fiscal year, a file the manifest does not list, a file that does not match its manifest
    sha256 or size, a value that is not finite, and on two register stations that would be given the same file twice with different content (they cannot: the
    same path is the same bytes; a shared series is stored once per register station, as the card draws it)."""
    try:
        year = he.manifest_year(manifest)
    except SystemExit as stop:
        raise SeriesStop(str(stop)) from None
    manifest_files, size = manifest["files"], he.block_bytes(year)
    # one variable: one float16 value per hour of the export's year
    run_bytes = size // len(he.VARIABLES)
    rows = []
    for key, area, engine_id in drawn(notes):
        path = he.station_path(area, engine_id)
        if path not in manifest_files:
            raise SeriesStop(f"stop: {key} needs {path}, which is not in the export's manifest")
        data = fetch(path)
        entry = manifest_files[path]
        if len(data) != size or len(data) != entry.get("bytes", len(data)):
            raise SeriesStop(f"stop: {path} has {len(data)} bytes, expected {size}")
        if hashlib.sha256(data).hexdigest() != entry["sha256"]:
            raise SeriesStop(f"stop: {path} does not match the manifest sha256")
        if not np.isfinite(np.frombuffer(data, dtype="<f2")).all():
            raise SeriesStop(f"stop: {path} holds a value that is not finite")
        net, gross, pv = data[:run_bytes], data[run_bytes : 2 * run_bytes], data[2 * run_bytes :]
        rows.append(
            {
                "key": key,
                "net": net,
                "gross": gross,
                "pv": pv,
                # A change-detection fingerprint; the integrity check is the sha256 above.
                "md5": hashlib.md5(net + gross + pv, usedforsecurity=False).hexdigest(),
                "mean_net": mean(net),
                "mean_pv": mean(pv),
            }
        )
    return rows
