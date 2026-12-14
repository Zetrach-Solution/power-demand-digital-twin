"""The PDF reader (dt/core/pdf_read.py, issue #389) and the two table parsers that read through it, on small PDFs built here.

The utilities' own files are not in the repository, and no name or number of theirs is used here: the stations, lines and values are made
up. The comparison of the port with pymupdf on the real files (every page of the Kansai roster, the fourteen TEPCO forecast flow tables
and the fifteen system diagrams) is in the pull request that made it. The Japanese words the parsers look for, and the placeholder names,
are built from code points, so this file adds no CJK characters (the english-only hook).
"""

import io
import pathlib
import sys
import zlib

import numpy as np
from PIL import Image

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[2]))
from dt.core import pdf_read  # noqa: E402
from dt.ingest import ingest_kansai_official_roster as kansai  # noqa: E402
from dt.ingest import ingest_tepco_yosochoryu as tepco  # noqa: E402


def build_pdf(objects):
    """A PDF file from its numbered objects (1 is the catalogue), with a correct cross-reference table."""
    out = b"%PDF-1.4\n"
    offsets = []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    for o in offsets:
        out += f"{o:010d} 00000 n \n".encode()
    out += (
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    )
    return out


def stream(head, data):
    return (
        b"<< "
        + head
        + b" /Length "
        + str(len(data)).encode()
        + b" >>\nstream\n"
        + data
        + b"\nendstream"
    )


def one_page_pdf(path, content, images=()):
    """One page with Helvetica as /F1, the content stream given, and each image as /Im1, /Im2, ... in that order."""
    xo = b" ".join(f"/Im{k} {6 + k - 1} 0 R".encode() for k in range(1, len(images) + 1))
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 400 200] /Resources << /Font << /F1 4 0 R >> /XObject << "
        + xo
        + b" >> >> /Contents 5 0 R >>",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        stream(b"", content),
        *images,
    ]
    path.write_bytes(build_pdf(objects))
    return path


def image_object(img, filt):
    head = f"/Type /XObject /Subtype /Image /Width {img.width} /Height {img.height} /ColorSpace /DeviceRGB /BitsPerComponent 8".encode()
    if filt == "jpeg":
        buf = io.BytesIO()
        img.save(buf, "JPEG", quality=75)
        return stream(head + b" /Filter /DCTDecode", buf.getvalue()), buf.getvalue()
    if filt == "broken":
        return stream(head + b" /Filter /FlateDecode", b"not a zlib stream"), None
    return stream(head + b" /Filter /FlateDecode", zlib.compress(img.tobytes())), None


CELLS = (
    b"BT /F1 10 Tf 20 150 Td (K01) Tj ET\n"
    b"BT /F1 10 Tf 120 150 Td (Alpha) Tj ET\n"
    b"BT /F1 10 Tf 220 150 Td (77) Tj ET\n"
    b"BT /F1 10 Tf 20 130 Td (K02) Tj ET\n"
    b"BT /F1 10 Tf 120 130 Td (Beta) Tj ET\n"
    b"BT /F1 10 Tf 220 130 Td (66) Tj ET\n"
)


def test_page_cells_gives_each_text_run_as_its_own_piece(tmp_path):
    pdf = one_page_pdf(tmp_path / "cells.pdf", CELLS)
    assert list(pdf_read.page_cells(pdf)) == [["K01", "Alpha", "77", "K02", "Beta", "66"]]


def test_text_rows_gives_one_table_row_per_line(tmp_path):
    pdf = one_page_pdf(tmp_path / "rows.pdf", CELLS)
    rows = [r.split() for r in pdf_read.text_rows(pdf) if r.strip()]
    assert rows == [["K01", "Alpha", "77"], ["K02", "Beta", "66"]]


def test_page_images_keeps_the_order_and_the_stored_jpeg_and_drops_what_does_not_decode(tmp_path):
    rng = np.random.default_rng(0)
    photo = Image.fromarray(rng.integers(0, 255, (16, 24, 3), dtype=np.uint8))
    flat = Image.fromarray(np.full((4, 8, 3), (200, 10, 10), dtype=np.uint8))
    jpeg_obj, jpeg_bytes = image_object(photo, "jpeg")
    broken_obj, _ = image_object(flat, "broken")
    flate_obj, _ = image_object(flat, "flate")
    pdf = one_page_pdf(tmp_path / "images.pdf", b"q Q", images=(jpeg_obj, broken_obj, flate_obj))
    (page,) = list(pdf_read.page_images(pdf))
    assert [im.size for im in page] == [(24, 16), (8, 4)]
    # the JPEG is the file's own stream, decoded once, not a re-encoded copy
    assert np.array_equal(
        np.asarray(page[0].convert("RGB")),
        np.asarray(Image.open(io.BytesIO(jpeg_bytes)).convert("RGB")),
    )
    assert np.array_equal(np.asarray(page[1].convert("RGB")), np.asarray(flat))


# The TEPCO table words: the substation-row prefix, the distribution-substation word, the arrow of the flow direction.
HEN = chr(0x5909)
SS = "".join(map(chr, (0x914D, 0x96FB, 0x7528, 0x5909, 0x96FB, 0x6240)))
ARROW = chr(0x2192)
# Fictitious names: the Japanese placeholders ko, otsu, hei and tei (the A, B, C and D of a form), built from code points. Every name and
# number below is made up; none is a station, a line or a value of a utility's table.
KO, OTSU, HEI, TEI = chr(0x7532), chr(0x4E59), chr(0x4E19), chr(0x4E01)


def test_tepco_rows_parse_substations_and_lines():
    rows = [
        f"{HEN}Testarea {SS} 1 {KO}{KO} 2 40 41 Heat - 11 0 No - Yes Flag Upper 999kV 9",
        f"{HEN}Testarea {SS} 2 {OTSU}{OTSU} 3 1,234 1,236 Heat - 7 - No - - - -",
        f"{HEN}Testarea {SS} 98,Testarea 66kV 97,{HEN}Otherarea",  # an upstream list wrapped onto its own line: no row
        f"Testarea 154kV 1 {HEI}{HEI} 154 2 600 300 Heat {KO} {ARROW} {OTSU} 33 - - Yes 111",
        f"Testarea 66kV 3 {TEI}{TEI} 66 2 1,500 1,200 Heat {OTSU}{ARROW}{HEI} -44 - - Yes 111",
        f"Testarea 154kV 5 {KO}{OTSU} 154 2 - - - - - - - - - - - Yes",
        "Testarea 154kV 6 Remark only: Upper 999kV 9",  # no voltage column repeating 154: not a line row
    ]
    ss, ln, n = tepco.parse_rows(rows, "testarea")
    assert ss == [
        ("testarea", "Testarea", 1, f"{KO}{KO}", 2, 40.0, 41.0, 11.0, 0.0, "Upper 999kV 9"),
        ("testarea", "Testarea", 2, f"{OTSU}{OTSU}", 3, 1234.0, 1236.0, 7.0, None, ""),
    ]
    assert n == 2
    assert ln == [
        ("testarea", "Testarea", 154, 1, f"{HEI}{HEI}", 2, 600.0, 300.0, KO, OTSU, 33.0),
        ("testarea", "Testarea", 66, 3, f"{TEI}{TEI}", 2, 1500.0, 1200.0, OTSU, HEI, -44.0),
        ("testarea", "Testarea", 154, 5, f"{KO}{OTSU}", 2, None, None, None, None, None),
    ]


def test_kansai_roster_reads_seven_cells_per_row_and_counts_every_code_cell():
    kita = chr(0x5317)  # an area letter of a Kansai substation code; the codes below are made up
    below = chr(0x4EE5) + chr(0x4E0B)  # "or below", after a secondary voltage
    page = [
        "header",
        f"{kita}ZZZ1",
        f"{KO}{KO}",
        "77",
        "22",
        "2",
        "50",
        "50",
        "Heat",
        f"{kita}ZZZ2",
        f"{OTSU}{OTSU}",
        chr(0xFF17) * 2,  # full-width 77, which the parse normalises
        f"6.6{below}",
        "3",
        "45",
        "44",
        "Heat",
        f"{kita}ZZZ3",
        "Broken",
        "77",
        "6.6",
        "two",
        "30",
        "30",
        "Heat",
    ]
    rows, ncodes = kansai.parse_roster([page])
    assert rows == [
        (f"{kita}ZZZ1", f"{KO}{KO}", "77", "22", 2, 50.0, 50.0),
        (f"{kita}ZZZ2", f"{OTSU}{OTSU}", "77", "6.6", 3, 45.0, 44.0),
    ]
    assert ncodes == 3  # the broken row is counted, so the load's assertion stops on it
