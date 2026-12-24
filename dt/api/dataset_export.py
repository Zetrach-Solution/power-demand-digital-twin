"""The dataset files: one whole-year file of each published dataset, in Parquet and in CSV, exported from pgdt_pub's sealed run.

Layer: serve. Single source: the published release, which is pgdt_pub's sealed run (decision 0049, row "The published release"). The columns and the
rows' shape come from the dataset definition (dt/api/datasets.py, from dbt). A file is an export of one run and nothing else: it is built from the
member-readable tables (schema pub and metadata) by the member view's own reads, so it can hold nothing a member's JSON answer could not.

Where the files are: PGDT_EXPORT_DIR, an absolute folder outside the working tree, one folder per run. Without it the downloads are not switched on
(503), as the series export is without a kept audit location. Each export is recorded beside it, in `<dataset>.<format>.json`: the run id, the file's
sha256, its size, its row, substation and area counts and its period, all counted from what was written. The record is written last, so a file without
one is not served; a record whose definition signature differs from the current definition (a column renamed in dbt) is rebuilt, not served. A run's
files never change once written, because a sealed run does not. The run id is in the record and in the folder name, never in a file a member receives,
its name, or any answer: the download names the build date instead (decision 0039).

What each format holds:
  * Parquet: the declared columns with their declared types (an hour is a timestamp at +09:00), zstd-compressed, one row group per chunk of
    substations. The file's key-value metadata carries pgdt.dataset, pgdt.built, pgdt.columns and the file notes in English and Japanese.
  * CSV: UTF-8 with a byte order mark, a `#` header block (the dataset id, the build date, the columns, then each file note in English and Japanese, as
    the copy rows say them), the column names, then the rows. An hourly dataset is one CSV per area in a ZIP (`csv: zip_by_area`): a whole year of
    every substation is billions of bytes as text. A missing value is an empty cell, never zero. A text value a spreadsheet would read as a formula
    starts with an apostrophe, as in the headroom export (dt/api/export.py).

Files are built on the first request for them, or ahead of it by `warm` (dt/api/main.py starts it), one dataset at a time under a lock, and written to
a temporary name before they take their own; however a build ends, no temporary file is left. The disclosure middleware still holds each answer in
memory before sending it (dt/api/app.py), so one download costs about its file size in memory while it is sent: the download route serves at most
`dataset_export.max_concurrent` files at once (governance/policies/disclosure.yaml).
"""

import datetime
import hashlib
import io
import json
import logging
import os
import pathlib
import re
import threading
import uuid
import zipfile
from collections.abc import Iterator
from typing import Any

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.csv as pacsv
import pyarrow.parquet as pq

from dt.api import datasets, disclose, export
from dt.api.store import SERIES_COLUMN, unbounded
from dt.core.fiscal_calendar import fiscal_year_hours

REPO = pathlib.Path(__file__).resolve().parents[2]
EXPORT_ENV = "PGDT_EXPORT_DIR"
FORMATS = ("parquet", "csv")
MEDIA = {
    "parquet": "application/vnd.apache.parquet",
    "csv": "text/csv; charset=utf-8",
    "zip": "application/zip",
}
CHUNK = 256  # substations per chunk of an hourly dataset (about 2.2 million rows)
BOM = chr(0xFEFF)
RUN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,80}$")  # a run id that is also a plain folder name
JST = datetime.timedelta(hours=9)
HEADROOM_KINDS = ("reverse", "load")
HEADROOM_COLUMNS = export.MEMBER_COLUMNS  # the member headroom export's columns: the build date and the caveat on every row (docs/product/copy/headroom.md)
HEADROOM_FROM = {
    "station_name": "name",
    "area": "utility",
    "reached90_mw": "reached90",
    "capacity_mw": "operating_capacity_mw",  # deprecated: the same value under the old name (indicative_headroom.yml)
    "capacity_field": "operating_capacity_source",
}  # file column -> PubStore.headroom_export row key
HOURLY_FIXED = ("station_key", "hour_jst")
ARROW = {
    "text": pa.string(),
    "real": pa.float32(),
    "integer": pa.int32(),
    "boolean": pa.bool_(),
    "date": pa.date32(),
    "timestamp with time zone": pa.timestamp("s", tz="+09:00"),
}
LANGS = ("en", "ja")
# What the code does to a definition's rows when it writes them. It is part of every file's signature, so a change to the writing (a column a shape adds,
# the formula guard) rebuilds a run's files instead of serving ones made the old way. Raise it with any such change.
FORMAT_VERSION = 2
log = logging.getLogger(__name__)


class BuildError(RuntimeError):
    """The run cannot give this file: no build date, a file note's copy row missing or still holding a placeholder, or a definition whose columns are
    not the ones its shape writes. The routes answer 503; nothing is written."""


def export_problem(env: Any = None) -> str | None:
    """None when the export folder is fit for a served route, else what is wrong (never a value: a path is not a secret, and none is printed). Fit means:
    set, absolute, outside the working tree, and writable."""
    value = ((env if env is not None else os.environ).get(EXPORT_ENV) or "").strip()
    if not value:
        return f"{EXPORT_ENV} is not set: the dataset files have no kept location"
    path = pathlib.Path(value)
    if not path.is_absolute():
        return f"{EXPORT_ENV} is not an absolute path"
    try:
        path.resolve().relative_to(REPO)
        return f"{EXPORT_ENV} is inside the working tree, which is not a kept location"
    except ValueError:
        pass
    try:
        path.mkdir(parents=True, exist_ok=True)
        # One name per call: concurrent requests in one process must not remove each other's probe and read that as "not writable".
        probe = path / f".write-probe-{os.getpid()}-{threading.get_ident()}-{uuid.uuid4().hex}"
        probe.write_bytes(b"")
        probe.unlink(missing_ok=True)
    except OSError as e:
        return f"{EXPORT_ENV} is not writable ({type(e).__name__})"
    return None


def max_concurrent(policy: dict[str, Any]) -> int | None:
    """How many dataset files the route may send at once: `dataset_export.max_concurrent` of the disclosure policy, never typed here. None when the policy
    does not set a positive whole number, and then the downloads are not switched on."""
    value = (policy.get("dataset_export") or {}).get("max_concurrent")
    return value if isinstance(value, int) and not isinstance(value, bool) and value >= 1 else None


def extension(ds: datasets.Dataset, fmt: str) -> str:
    return "parquet" if fmt == "parquet" else ("zip" if ds.csv == "zip_by_area" else "csv")


def media(ds: datasets.Dataset, fmt: str) -> str:
    return MEDIA[extension(ds, fmt) if fmt == "csv" else "parquet"]


def download_name(ds: datasets.Dataset, fmt: str, built: str) -> str:
    """The name a member's file is saved under: the dataset and the build date, never a run id."""
    return f"pgdt_{ds.id}_{built}.{extension(ds, fmt)}"


def signature(ds: datasets.Dataset) -> str:
    """What decides a file's bytes, as a short hash: a record made under another definition is rebuilt rather than served."""
    fields = {
        "format": FORMAT_VERSION,
        "shape": ds.shape,
        "table": ds.table,
        "variable": ds.variable,
        "order_by": ds.order_by,
        "csv": ds.csv,
        "notes": ds.file_notes,
        "columns": [(c.name, c.data_type, c.source) for c in ds.columns],
    }
    return hashlib.sha256(json.dumps(fields, sort_keys=True).encode("utf-8")).hexdigest()[:16]


def check_shape(ds: datasets.Dataset) -> None:
    """Raise BuildError when a definition's columns are not the ones its shape writes: an hourly dataset is station_key, hour_jst and one value
    column, in that order; a headroom dataset is HEADROOM_COLUMNS. A table dataset writes the columns it declares. Reads no database, so the
    image build's tests run it on every published definition (tests/unit/test_build_bundle.py)."""
    if ds.shape == "hourly_series":
        value = [c for c in ds.column_names if c not in HOURLY_FIXED]
        if tuple(ds.column_names[:2]) != HOURLY_FIXED or len(value) != 1:
            raise BuildError(
                f"{ds.id}: an hourly dataset's columns are station_key, hour_jst and one value column, in that order"
            )
    elif ds.shape == "headroom" and ds.column_names != HEADROOM_COLUMNS:
        raise BuildError(f"{ds.id}: a headroom dataset's columns are {HEADROOM_COLUMNS}")


def hour_strings(utc_seconds: np.ndarray) -> np.ndarray:
    """ISO hours in Japan time (`2024-04-01T00:00:00+09:00`) from UTC seconds since the epoch."""
    local: Any = utc_seconds.astype("datetime64[s]") + np.timedelta64(9, "h")
    return np.char.add(np.datetime_as_string(local, unit="s").astype("U19"), "+09:00")


def hours_utc(fiscal_year: int) -> np.ndarray:
    """Every hour of the fiscal year (the run's, from its build record) as UTC seconds, from 1 April 00:00 in Japan time."""
    first = np.datetime64(f"{fiscal_year}-03-31T15:00:00", "s")
    return first + np.arange(fiscal_year_hours(fiscal_year)) * np.timedelta64(1, "h")


def schema(ds: datasets.Dataset, metadata: dict[str, str] | None = None) -> pa.Schema:
    return pa.schema([pa.field(c.name, ARROW[c.data_type]) for c in ds.columns], metadata=metadata)


def guarded(column: pa.ChunkedArray) -> pa.Array:
    """A text column as a spreadsheet may open it: a value that would be read as a formula gets a leading apostrophe, the headroom export's rule
    (dt/api/export.py `cell`). Each distinct value is checked once, so a chunk of millions of rows costs its distinct keys and names."""
    encoded = pc.dictionary_encode(column.combine_chunks())
    values = [None if v is None else export.cell(v) for v in encoded.dictionary.to_pylist()]
    return pa.DictionaryArray.from_arrays(encoded.indices, pa.array(values, pa.string())).cast(
        pa.string()
    )


def csv_table(table: pa.Table) -> pa.Table:
    """The table as the CSV writes it: a timestamp becomes its hour in Japan time as text (the writer would print UTC), and a text value a spreadsheet would
    read as a formula is guarded. Each distinct hour is formatted once and the column is rebuilt from the distinct values, so a chunk of millions of rows
    costs one string per hour of the year. The Parquet file keeps every value as it is."""
    for i, field in enumerate(table.schema):
        if pa.types.is_string(field.type):
            table = table.set_column(i, field.name, guarded(table.column(i)))
        elif pa.types.is_timestamp(field.type):
            encoded = pc.dictionary_encode(table.column(i).combine_chunks().cast(pa.int64()))
            text = pa.array(hour_strings(encoded.dictionary.to_numpy(zero_copy_only=False)))
            table = table.set_column(
                i,
                field.name,
                pa.DictionaryArray.from_arrays(encoded.indices, text).cast(pa.string()),
            )
    return table


def fill(text: str, values: dict[str, str]) -> str:
    out = text
    for name, value in values.items():
        out = out.replace("{" + name + "}", value)
    if "{" in out and "}" in out:
        raise BuildError("a file note still holds a placeholder")
    return " ".join(out.split())


class _Writer:
    """Writes one dataset's chunks into the Parquet file and the CSV file (or ZIP) at once, counting what it writes."""

    def __init__(
        self,
        folder: pathlib.Path,
        ds: datasets.Dataset,
        header: list[str],
        meta: dict[str, str],
        area_of: dict[str, str],
    ):
        self.ds, self.header, self.area_of = ds, header, area_of
        self.tag = f".tmp-{os.getpid()}-{threading.get_ident()}"
        self.paths = {fmt: folder / f"{ds.id}.{extension(ds, fmt)}{self.tag}" for fmt in FORMATS}
        self.parquet: Any = None
        self.zip: Any = None
        self.csv: Any = None
        self.entry: Any = None
        try:
            self.parquet = pq.ParquetWriter(
                self.paths["parquet"], schema(ds, meta), compression="zstd"
            )
            if ds.csv == "zip_by_area":
                self.zip = zipfile.ZipFile(
                    self.paths["csv"], "w", zipfile.ZIP_DEFLATED, compresslevel=6
                )
            else:
                self.csv = open(self.paths["csv"], "wb")
                self.csv.write(self._head())
        except BaseException:  # a writer that cannot open leaves no temporary file
            self.close()
            self.discard()
            raise
        self.entry_area: str | None = None
        self.rows = 0
        self.stations: set[str] = set()
        self.areas: set[str] = set()
        self.first: Any = None
        self.last: Any = None

    def _head(self, area: str | None = None) -> bytes:
        lines = (
            [f"# dataset: {self.ds.id}"]
            + ([f"# area: {area}"] if area else [])
            + self.header
            + [",".join(self.ds.column_names)]
        )
        return (BOM + "\n".join(lines) + "\n").encode(
            "utf-8"
        )  # LF, as the CSV writer ends its rows

    def write(self, table: pa.Table, area: str | None = None) -> None:
        if table.num_rows == 0:
            return
        self.parquet.write_table(table)
        text = io.BytesIO()
        pacsv.write_csv(
            csv_table(table), text, pacsv.WriteOptions(include_header=False, quoting_style="needed")
        )
        if self.zip is not None:
            if area != self.entry_area:
                if self.entry is not None:
                    self.entry.close()
                self.entry = self.zip.open(f"{self.ds.id}_{area}.csv", "w", force_zip64=True)
                self.entry.write(self._head(area))
                self.entry_area = area
            self.entry.write(text.getvalue())
        else:
            self.csv.write(text.getvalue())
        self.rows += table.num_rows
        keys = set(table.column("station_key").unique().to_pylist())
        self.stations |= keys
        self.areas |= {self.area_of[k] for k in keys if k in self.area_of}
        if "hour_jst" in table.column_names:
            seconds = table.column("hour_jst").cast(pa.int64()).to_numpy(zero_copy_only=False)
            low, high = int(seconds.min()), int(seconds.max())
            self.first = low if self.first is None else min(self.first, low)
            self.last = high if self.last is None else max(self.last, high)

    def close(self) -> None:
        """Close what is open, the ZIP's open entry before the ZIP; a second call does nothing."""
        for name in ("parquet", "entry", "zip", "csv"):
            handle = getattr(self, name)
            if handle is not None:
                setattr(self, name, None)
                handle.close()

    def discard(self) -> None:
        for p in self.paths.values():
            p.unlink(missing_ok=True)


class DatasetFiles:
    """The dataset files of the runs the store serves. One instance per application (dt/api/app.py create_app)."""

    def __init__(self, store: Any, env: Any = None):
        self.store = store
        self.env = env if env is not None else os.environ
        self._locks: dict[tuple[str, str], threading.Lock] = {}
        self._guard = threading.Lock()
        self._warming: threading.Thread | None = None
        self._sending = 0

    # ---- how many are being sent ------------------------------------------------------------------------------------------------------------
    def begin_delivery(self, limit: int) -> bool:
        """Take one of `limit` delivery slots; False when all are taken (the route then answers 503 and reads nothing)."""
        with self._guard:
            if self._sending >= limit:
                return False
            self._sending += 1
            return True

    def end_delivery(self) -> None:
        with self._guard:
            self._sending = max(0, self._sending - 1)

    # ---- where ------------------------------------------------------------------------------------------------------------------------------
    def problem(self) -> str | None:
        return export_problem(self.env)

    def folder(self, run: str) -> pathlib.Path:
        if not RUN.match(run):
            raise BuildError("the run id is not a plain folder name")
        return pathlib.Path(self.env[EXPORT_ENV].strip()) / run

    def _record_path(self, run: str, ds: datasets.Dataset, fmt: str) -> pathlib.Path:
        return self.folder(run) / f"{ds.id}.{fmt}.json"

    def path(self, run: str, ds: datasets.Dataset, fmt: str) -> pathlib.Path:
        return self.folder(run) / f"{ds.id}.{extension(ds, fmt)}"

    # ---- what is there ----------------------------------------------------------------------------------------------------------------------
    def record(self, run: str, ds: datasets.Dataset, fmt: str) -> dict[str, Any] | None:
        """The export record of a file that exists, is whole and was built under the current definition; None otherwise."""
        try:
            rec = json.loads(self._record_path(run, ds, fmt).read_text(encoding="utf-8"))
            size = self.path(run, ds, fmt).stat().st_size
        except (OSError, ValueError):
            return None
        if (
            rec.get("signature") != signature(ds)
            or rec.get("bytes") != size
            or rec.get("run") != run
        ):
            return None
        return rec

    def ready(self, run: str, ds: datasets.Dataset) -> dict[str, dict[str, Any]] | None:
        """{format: record} when both files of the dataset are there, else None."""
        found = {fmt: self.record(run, ds, fmt) for fmt in FORMATS}
        if any(r is None for r in found.values()):
            return None
        return found  # type: ignore[return-value]

    # ---- building ---------------------------------------------------------------------------------------------------------------------------
    def _lock(self, run: str, ds: datasets.Dataset) -> threading.Lock:
        with self._guard:
            return self._locks.setdefault((run, ds.id), threading.Lock())

    def ensure(self, run: str, ds: datasets.Dataset) -> dict[str, dict[str, Any]]:
        """{format: record}, building the two files first when they are not there."""
        with self._lock(run, ds):
            found = self.ready(run, ds)
            if found is None:
                found = self._build(run, ds)
            return found

    def start_warm(self, run: str, wanted: list[datasets.Dataset]) -> None:
        """Build the missing files of `wanted` in one background thread, unless one is already running."""
        with self._guard:
            if self._warming is not None and self._warming.is_alive():
                return
            # a build reads without the read bound, as the download route does (store.UNBOUNDED_READ)
            self._warming = threading.Thread(
                target=unbounded(lambda: self._warm(run, wanted)),
                name="dataset-files",
                daemon=True,
            )
            self._warming.start()

    def _warm(self, run: str, wanted: list[datasets.Dataset]) -> None:
        for ds in wanted:
            try:
                self.ensure(run, ds)
            except Exception as e:  # one dataset that cannot be built does not stop the others; its row stays off the page
                log.warning("dataset file %s not built: %s", ds.id, repr(e)[:300])

    def warm(self) -> None:
        """Build every published dataset's files for the latest sealed run (dt/api/main.py runs this in the background at start)."""
        if self.problem() is not None:
            return
        try:
            found = datasets.load()
            run = self.store.run(None, disclose.MEMBER)
        except Exception as e:
            log.warning("dataset files not warmed: %s", repr(e)[:300])
            return
        if found and run:
            self._warm(run, found)

    def _notes(
        self, run: str, ds: datasets.Dataset, values: dict[str, str]
    ) -> tuple[list[str], dict[str, str]]:
        """The header lines (`# <note>`, English then Japanese for each copy row) and the Parquet metadata of the notes."""
        rows = self.store.copy_rows(run, ds.file_notes, disclose.MEMBER)
        missing = [k for k in ds.file_notes if not all(lang in rows.get(k, {}) for lang in LANGS)]
        if missing:
            raise BuildError(
                f"the run has no copy row {missing} in both languages: the file cannot carry its notes"
            )
        text = {lang: [fill(rows[k][lang], values) for k in ds.file_notes] for lang in LANGS}
        lines = [
            f"# {line}"
            for k in range(len(ds.file_notes))
            for line in (text["en"][k], text["ja"][k])
        ]
        return lines, {f"pgdt.notes.{lang}": "\n".join(text[lang]) for lang in LANGS}

    def _build(self, run: str, ds: datasets.Dataset) -> dict[str, dict[str, Any]]:
        view = disclose.MEMBER
        built = self.store.built_on(run, view)
        if built is None:
            raise BuildError("the run has no build date")
        stations = self.store.dataset_stations(run, view)
        area_of = {s["station_key"]: s["utility"] for s in stations}
        chunks = self._chunks(run, ds, stations)
        first = next(chunks, None)
        values = {"built": built}
        if first is not None and "as_of" in first[0].column_names and first[0].num_rows:
            values["date"] = max(first[0].column("as_of").to_pylist()).isoformat()
        header, notes = self._notes(run, ds, values)
        meta = {
            "pgdt.dataset": ds.id,
            "pgdt.built": built,
            "pgdt.columns": ",".join(ds.column_names),
            **notes,
        }
        folder = self.folder(run)
        folder.mkdir(parents=True, exist_ok=True)
        writer = _Writer(folder, ds, [f"# built: {built}"] + header, meta, area_of)
        temporary: list[pathlib.Path] = []
        try:
            try:
                if first is not None:
                    writer.write(*first)
                    for table, area in chunks:
                        writer.write(table, area)
            finally:
                writer.close()
            return self._seal(run, ds, built, writer, temporary)
        finally:  # however the build ends, no temporary file stays behind (one already moved to its own name is gone already)
            writer.discard()
            for path in temporary:
                path.unlink(missing_ok=True)

    def _seal(
        self,
        run: str,
        ds: datasets.Dataset,
        built: str,
        writer: _Writer,
        temporary: list[pathlib.Path],
    ) -> dict[str, dict[str, Any]]:
        """Give the two written files their own names, hash them and write their records, the record last, so a file without one is never served."""
        period = self._period(ds, built, writer, self.store.fiscal_year(run, disclose.MEMBER))
        out = {}
        for fmt in FORMATS:
            final = self.path(run, ds, fmt)
            os.replace(writer.paths[fmt], final)
            digest = hashlib.sha256()
            with open(final, "rb") as fh:
                for block in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(block)
            rec = {
                "dataset": ds.id,
                "format": fmt,
                "file": final.name,
                "media": media(ds, fmt),
                "packaging": "zip" if extension(ds, fmt) == "zip" else "file",
                "bytes": final.stat().st_size,
                "sha256": digest.hexdigest(),
                "rows": writer.rows,
                "stations": len(writer.stations),
                "areas": len(writer.areas),
                "period": period,
                "built": built,
                "run": run,
                "signature": signature(ds),
                "columns": list(ds.column_names),
            }
            tmp = self._record_path(run, ds, fmt).with_name(
                self._record_path(run, ds, fmt).name + writer.tag
            )
            temporary.append(tmp)
            tmp.write_text(
                json.dumps(rec, indent=1, sort_keys=True) + "\n", encoding="utf-8", newline="\n"
            )
            os.replace(tmp, self._record_path(run, ds, fmt))
            out[fmt] = rec
        log.info("dataset file %s built: %d rows", ds.id, writer.rows)
        return out

    @staticmethod
    def _period(
        ds: datasets.Dataset, built: str, writer: _Writer, fiscal_year: int
    ) -> dict[str, Any]:
        """The period the file covers, counted from it: the dates of its first and last hour; the fiscal year of the run's series; or the build date."""
        if ds.period == "hours":
            if writer.first is None:
                raise BuildError("an hourly dataset wrote no hour")
            start = (
                datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=writer.first) + JST
            ).date()
            end = (
                datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=writer.last) + JST
            ).date()
            whole = start == datetime.date(start.year, 4, 1) and end == datetime.date(
                start.year + 1, 3, 31
            )
            return {
                "start": start.isoformat(),
                "end": end.isoformat(),
                "fiscalYear": start.year if whole else None,
            }
        if ds.period == "fiscal_year":
            return {
                "start": f"{fiscal_year}-04-01",
                "end": f"{fiscal_year + 1}-03-31",
                "fiscalYear": fiscal_year,
            }
        return {"asOf": built}

    # ---- the rows, by shape -----------------------------------------------------------------------------------------------------------------
    def _chunks(
        self, run: str, ds: datasets.Dataset, stations: list[dict[str, Any]]
    ) -> Iterator[tuple[pa.Table, str | None]]:
        if ds.shape == "hourly_series":
            return self._hourly(run, ds, stations)
        if ds.shape == "headroom":
            return iter([(self._headroom(run, ds), None)])
        return iter([(self._table(run, ds), None)])

    def _hourly(
        self, run: str, ds: datasets.Dataset, stations: list[dict[str, Any]]
    ) -> Iterator[tuple[pa.Table, str | None]]:
        """Every register substation of the run, each with all its hours: a substation with no series has empty values, so the file holds
        substations x hours rows. Chunks never straddle two areas, so the ZIP gets one CSV per area."""
        check_shape(ds)
        stored = SERIES_COLUMN[
            ds.variable or ""
        ]  # datasets.definition requires a known variable for this shape
        by_area: dict[str, list[str]] = {}
        for s in stations:
            by_area.setdefault(s["utility"], []).append(s["station_key"])
        sch = schema(ds)
        stamps = hours_utc(self.store.fiscal_year(run, disclose.MEMBER))
        hours = len(stamps)
        for area, keys in by_area.items():
            for i in range(0, len(keys), CHUNK):
                part = keys[i : i + CHUNK]
                arrays = self.store.series_export_arrays(
                    run, part, disclose.MEMBER, stored=(stored,)
                )
                blank = np.full(hours, np.nan, dtype=np.float32)
                vals = np.concatenate([arrays[k][stored] if k in arrays else blank for k in part])
                idx = np.repeat(np.arange(len(part), dtype=np.int32), hours)
                key_col = pa.DictionaryArray.from_arrays(
                    pa.array(idx), pa.array(part, pa.string())
                ).cast(pa.string())
                hour_col = pa.array(np.tile(stamps, len(part)), ARROW["timestamp with time zone"])
                val_col = pa.array(vals, pa.float32(), mask=np.isnan(vals))
                yield pa.Table.from_arrays([key_col, hour_col, val_col], schema=sch), area

    def _table(self, run: str, ds: datasets.Dataset) -> pa.Table:
        rows = self.store.dataset_table(
            run, ds.table, [c.source for c in ds.columns], ds.order_by, disclose.MEMBER
        )
        return pa.Table.from_pylist(
            [{c.name: r[c.source] for c in ds.columns} for r in rows], schema=schema(ds)
        )

    def _headroom(self, run: str, ds: datasets.Dataset) -> pa.Table:
        check_shape(ds)
        out = []
        for kind in HEADROOM_KINDS:
            found = self.store.headroom_export(kind, "en", run, disclose.MEMBER)
            if not found:
                continue
            # The build date and the caveat on every row, as the member export writes them: the caveat is the member file note with its dates filled, in
            # English (the file's notes carry it in Japanese as well). A note that still holds a placeholder stops the build.
            try:
                caveat = export.file_note(found["note"], found["built"], found["asOf"], None)
            except ValueError as e:
                raise BuildError(f"{ds.id}: the caveat cannot be written ({e})") from e
            fixed = {
                "kind": kind,
                "built": datetime.date.fromisoformat(found["built"]),
                "caveat": caveat,
            }
            for r in found["rows"]:
                out.append(
                    {
                        c: fixed[c] if c in fixed else r[HEADROOM_FROM.get(c, c)]
                        for c in HEADROOM_COLUMNS
                    }
                )
        return pa.Table.from_pylist(out, schema=schema(ds))
