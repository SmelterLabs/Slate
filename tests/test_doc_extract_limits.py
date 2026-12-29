"""What one upload may cost the server to read: extraction stays inside fixed budgets of
characters, pages and time whatever the file claims to hold."""

from __future__ import annotations

import io
import json
import subprocess
import sys
import threading
import time
import zipfile
import zlib

import pytest

from measure import ARRIVES
from slate import extract as parsers
from slate.service import doc_files

NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG = "http://schemas.openxmlformats.org/package/2006"
XLSX = doc_files._XLSX_TYPES[0]
CAP = 64 * 1024 * 1024


def _read(kind: str, data: bytes, cap: int = CAP):
    """What an upload keeps, read in this process so a test can watch the parser."""
    try:
        return parsers.read(kind, data, cap)
    except Exception:  # noqa: BLE001 - the child's caller treats every failure alike
        return None, None


def _col(n: int) -> str:
    s = ""
    n += 1
    while n:
        n, r = divmod(n - 1, 26)
        s = chr(65 + r) + s
    return s


def _shared_string_book(rows: int, cols: int, strlen: int) -> bytes:
    """A workbook whose every cell points at one long shared string: tiny on disk, huge if
    each cell is copied out in full."""
    buf = io.BytesIO()
    main = "application/vnd.openxmlformats-officedocument.spreadsheetml"
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            f'<?xml version="1.0"?><Types xmlns="{PKG}/content-types">'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Default Extension="rels" '
            f'ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
            f'<Override PartName="/xl/workbook.xml" ContentType="{main}.sheet.main+xml"/>'
            '<Override PartName="/xl/worksheets/sheet1.xml" '
            f'ContentType="{main}.worksheet+xml"/>'
            '<Override PartName="/xl/sharedStrings.xml" '
            f'ContentType="{main}.sharedStrings+xml"/>'
            "</Types>",
        )
        z.writestr(
            "_rels/.rels",
            f'<?xml version="1.0"?><Relationships xmlns="{PKG}/relationships">'
            f'<Relationship Id="rId1" Type="{REL}/officeDocument" Target="xl/workbook.xml"/>'
            "</Relationships>",
        )
        z.writestr(
            "xl/workbook.xml",
            f'<?xml version="1.0"?><workbook xmlns="{NS}" xmlns:r="{REL}"><sheets>'
            '<sheet name="S" sheetId="1" r:id="rId1"/></sheets></workbook>',
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<?xml version="1.0"?><Relationships xmlns="{PKG}/relationships">'
            f'<Relationship Id="rId1" Type="{REL}/worksheet" Target="worksheets/sheet1.xml"/>'
            f'<Relationship Id="rId2" Type="{REL}/sharedStrings" Target="sharedStrings.xml"/>'
            "</Relationships>",
        )
        z.writestr(
            "xl/sharedStrings.xml",
            f'<?xml version="1.0"?><sst xmlns="{NS}" count="1" uniqueCount="1">'
            f"<si><t>{'A' * strlen}</t></si></sst>",
        )
        body = "".join(
            f'<row r="{r + 1}">'
            + "".join(f'<c r="{_col(c)}{r + 1}" t="s"><v>0</v></c>' for c in range(cols))
            + "</row>"
            for r in range(rows)
        )
        z.writestr(
            "xl/worksheets/sheet1.xml",
            f'<?xml version="1.0"?><worksheet xmlns="{NS}"><sheetData>{body}</sheetData>'
            "</worksheet>",
        )
    return buf.getvalue()


def _cells(tables):
    return [cell for _name, rows in tables for row in rows for cell in row]


# --- tables: one character budget for cells, sheets and text -------------------------------------


def test_shared_strings_cannot_amplify_a_small_workbook():
    data = _shared_string_book(rows=2000, cols=10, strlen=32_000)
    assert len(data) < 200_000  # a small upload ...
    text, tables = _read("xlsx", data)
    cells = _cells(tables)
    # ... stays small once read: no cell is copied whole, and the total is capped.
    assert cells and max(len(c) for c in cells) <= parsers.MAX_CELL
    assert sum(len(c) for c in cells) <= parsers.MAX_TABLE_CHARS
    assert len(json.dumps(tables)) < 2 * parsers.MAX_TABLE_CHARS
    assert text is not None and len(text) <= parsers.MAX_TEXT


def test_csv_cells_share_the_same_budget():
    row = ",".join(["B" * 5000] * 50)
    data = "\n".join([row] * 100).encode()
    text, tables = _read("table", data)
    cells = _cells(tables)
    assert max(len(c) for c in cells) <= parsers.MAX_CELL
    assert sum(len(c) for c in cells) <= parsers.MAX_TABLE_CHARS
    assert text is not None and len(text) <= parsers.MAX_TEXT


def _pdf(pages: int, content: bytes, filt: str, *, text: bytes = b"") -> bytes:
    """A minimal PDF whose `pages` pages all draw one content stream object, encoded with
    `filt` (`/FlateDecode`, `/Fl`, the chain `AHx+Fl`, or `none`)."""
    if filt in ("/FlateDecode", "/Fl"):
        stream, decl = zlib.compress(content, 9), f" /Filter {filt}"
    elif filt == "AHx+Fl":
        stream = zlib.compress(content, 9).hex().encode() + b">"
        decl = " /Filter [/ASCIIHexDecode /FlateDecode]"
    else:
        stream, decl = content, ""
    font = (
        b" /Resources << /Font << /F1 << /Type /Font /Subtype /Type1 /BaseFont /Helvetica >> >> >>"
    )
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{' '.join(f'{4 + i} 0 R' for i in range(pages))}] "
        f"/Count {pages} >>".encode(),
        f"<< /Length {len(stream)}{decl} >>\nstream\n".encode() + stream + b"\nendstream",
    ]
    objs += [
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 3 0 R" + font + b" >>"
    ] * pages
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for n, o in enumerate(objs, 1):
        offsets.append(out.tell())
        out.write(f"{n} 0 obj\n".encode() + o + b"\nendobj\n")
    xref = out.tell()
    out.write(f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode())
    for off in offsets:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF".encode()
    )
    return out.getvalue()


HEAVY = b"0 0 m 1 1 l S\n" * (1024 * 1024 // 14)  # ~1 MiB of path operators, no text


def _pdf_cost(monkeypatch, data: bytes, cap: int) -> tuple[str | None, list[int]]:
    """Extract `data` under an inflate cap of `cap` bytes; return the text and the page
    numbers pypdf was asked to read."""
    from pypdf import PageObject

    read: list[int] = []
    real = PageObject.extract_text

    def counting(page, *a, **k):
        read.append(1)
        return real(page, *a, **k)

    monkeypatch.setattr(PageObject, "extract_text", counting)
    text, _tables = _read("pdf", data, cap)
    return text, read


@pytest.mark.parametrize("filt", ["/FlateDecode", "/Fl", "AHx+Fl"])
def test_every_spelling_of_flate_counts_against_the_inflate_budget(monkeypatch, filt):
    # 16 pages x 1 MiB of drawing under a 4 MiB budget: only the first 4 pages are read,
    # whatever the stream's filter is called.
    _text, read = _pdf_cost(monkeypatch, _pdf(16, HEAVY, filt), 4 * 1024 * 1024)
    assert len(read) <= 4


def test_a_stream_that_does_not_inflate_is_skipped_not_read(monkeypatch):
    data = _pdf(1, b"", "none").replace(b"<< /Length 0", b"<< /Length 5 /Filter /Fl", 1)
    data = data.replace(b"stream\n\nendstream", b"stream\nxxxxx\nendstream", 1)
    text, read = _pdf_cost(monkeypatch, data, 4 * 1024 * 1024)
    assert read == []
    assert text is not None


def test_pdf_reading_stops_at_the_page_limit(monkeypatch):
    monkeypatch.setattr(parsers, "MAX_PDF_PAGES", 5)
    _text, read = _pdf_cost(monkeypatch, _pdf(12, b"BT /F1 9 Tf 9 9 Td (hi) Tj ET", "none"), 10**9)
    assert len(read) == 5


def test_pdf_reading_stops_at_the_time_limit(monkeypatch):
    monkeypatch.setattr(parsers, "PDF_SECONDS", 0.0)
    _text, read = _pdf_cost(monkeypatch, _pdf(12, b"BT /F1 9 Tf 9 9 Td (hi) Tj ET", "none"), 10**9)
    assert len(read) <= 1


def test_nested_forms_count_against_the_budget():
    from pypdf.generic import DictionaryObject, NameObject

    inner = DictionaryObject({NameObject("/Subtype"): NameObject("/Form")})
    outer = DictionaryObject(
        {
            NameObject("/Subtype"): NameObject("/Form"),
            NameObject("/Resources"): DictionaryObject(
                {NameObject("/XObject"): DictionaryObject({NameObject("/I"): inner})}
            ),
        }
    )
    page = DictionaryObject(
        {
            NameObject("/Resources"): DictionaryObject(
                {NameObject("/XObject"): DictionaryObject({NameObject("/O"): outer})}
            )
        }
    )
    found = parsers._streams_of(page)
    assert any(f is inner for f in found) and any(f is outer for f in found)


def test_a_readable_pdf_still_yields_its_text():
    text, _ = doc_files.extract(
        "a.pdf",
        "application/pdf",
        _pdf(2, b"BT /F1 12 Tf 20 100 Td (Quarterly total) Tj ET", "/Fl"),
    )
    assert text is not None and text.count("Quarterly total") == 2


def test_ordinary_tables_are_kept_whole():
    text, tables = doc_files.extract("q.csv", "text/csv", b"item,price\nbolt,0.25\n")
    assert tables == [["q.csv", [["item", "price"], ["bolt", "0.25"]]]]
    assert "bolt" in text


def test_empty_cells_count_against_the_table_budget():
    budget = parsers._Budget()
    rows = 0
    while budget.cells([None] * parsers.MAX_TABLE_COLS) is not None:
        rows += 1
    assert rows * parsers.MAX_TABLE_COLS <= parsers.MAX_TABLE_CELLS + parsers.MAX_TABLE_COLS


def test_the_pdf_deadline_holds_inside_a_page(monkeypatch):
    ticks = iter([0.0, 0.0])  # the deadline is set, the first page starts in time

    monkeypatch.setattr(parsers.time, "monotonic", lambda: next(ticks, 10_000.0))
    text = parsers._pdf_text(_pdf(2, b"BT /F1 12 Tf 20 100 Td (Quarterly total) Tj ET", "/Fl"), CAP)
    assert "Quarterly total" not in text


def _rebuilt(book: bytes, change) -> bytes:
    """`book` with each part passed through `change(name, data)`."""
    out = io.BytesIO()
    with (
        zipfile.ZipFile(io.BytesIO(book)) as src,
        zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as dst,
    ):
        for info in src.infolist():
            dst.writestr(info.filename, change(info.filename, src.read(info)))
    return out.getvalue()


def _unread(book: bytes) -> bool:
    return _read("xlsx", book) == (None, None)


def test_many_sheets_cannot_share_one_part():
    """Each `<sheet>` costs a full parse of the part it names, so a small file naming one big
    part thousands of times would hold a worker for days."""
    book = _shared_string_book(3, 3, 5)
    one = b'<sheet name="S" sheetId="1" r:id="rId1"/>'
    many = b"".join(
        f'<sheet name="S{n}" sheetId="{n + 1}" r:id="rId1"/>'.encode() for n in range(5000)
    )

    def change(name, data):
        return data.replace(one, many) if name == "xl/workbook.xml" else data

    assert not _unread(book)
    assert _unread(_rebuilt(book, change))


def test_only_the_sheets_that_are_kept_are_opened(monkeypatch):
    from openpyxl import Workbook

    monkeypatch.setattr(parsers, "MAX_TABLE_SHEETS", 2)
    wb = Workbook()
    for n in range(4):
        wb.create_sheet(f"T{n}")["A1"] = n
    buf = io.BytesIO()
    wb.save(buf)
    assert [name for name, _ in parsers._xlsx_sheets(buf.getvalue(), CAP)] == ["Sheet", "T0"]


def test_a_row_wider_than_a_spreadsheet_is_refused():
    wide = b"<row>" + b"<c/>" * 20_000 + b"</row></sheetData>"

    def change(name, data):
        return data.replace(b"</sheetData>", wide) if "worksheets/" in name else data

    assert _unread(_rebuilt(_shared_string_book(3, 3, 5), change))


def test_a_part_that_is_read_whole_has_an_element_limit(monkeypatch):
    monkeypatch.setattr(parsers, "MAX_TREE_ELEMENTS", 50)
    padded = b"<workbook>" + b"<x/>" * 60 + b"</workbook>"
    book = _shared_string_book(3, 3, 5)

    def change(name, data):
        return padded if name == "xl/workbook.xml" else data

    with pytest.raises(ValueError) as refused:
        parsers._xlsx_sheets(_rebuilt(book, change), CAP)
    assert "over 50 elements" in str(refused.value.__cause__)


@pytest.mark.parametrize("hide", ["", "<!--" + "x" * 5000 + "-->"])
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16"])
def test_a_doctype_is_refused_wherever_it_hides(encoding, hide):
    """Behind a long comment, or in another encoding, a DOCTYPE still defines entities."""
    declared = (
        hide + f'<!DOCTYPE sst [<!ENTITY a "boom">]><sst xmlns="{NS}"><si><t>&a;</t></si></sst>'
    ).encode(encoding)

    def change(name, data):
        return declared if name == "xl/sharedStrings.xml" else data

    with pytest.raises(ValueError, match="DOCTYPE"):
        parsers._xlsx_sheets(_rebuilt(_shared_string_book(3, 3, 5), change), CAP)


def test_reading_a_workbook_stops_at_the_time_limit(monkeypatch):
    monkeypatch.setattr(parsers, "XLSX_SECONDS", -1.0)
    assert _unread(_shared_string_book(3, 3, 5))


# --- the reader runs apart from the server -------------------------------------------------------


def _member(data: bytes, compression: int, name: str = "word/document.xml") -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression) as z:
        z.writestr(name, data)
    return buf.getvalue()


@pytest.mark.parametrize("compression", [zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_only_deflated_parts_are_inflated(compression):
    """Python inflates bzip2 and LZMA without a limit, so 1 GB can come out of one read."""
    packed = _member(b"<x/>", compression)
    with pytest.raises(ValueError, match="does not allow"):
        parsers._docx_text(packed, CAP)
    with pytest.raises(ValueError, match="does not allow"):
        parsers._check_archive(packed, CAP)


def test_a_word_file_of_millions_of_elements_is_refused(monkeypatch):
    bomb = _member(b"<x>" + b"<a/>" * 4_000_000 + b"</x>", zipfile.ZIP_DEFLATED)
    assert len(bomb) < 100_000
    with pytest.raises(ValueError, match="inflates"):
        parsers._docx_text(bomb, CAP)
    monkeypatch.setattr(parsers, "MAX_WORD_ELEMENTS", 100)
    with pytest.raises(ValueError, match="over 100 elements"):
        parsers._docx_text(_member(b"<x>" + b"<a/>" * 200 + b"</x>", zipfile.ZIP_DEFLATED), CAP)


def test_a_csv_row_without_end_stops_the_reading(monkeypatch):
    monkeypatch.setattr(parsers, "MAX_ROW_CHARS", 1000)
    text, tables = _read("table", b"a,b\n1,2\n" + b"x," * 5000)
    assert tables == [["", [["a", "b"], ["1", "2"]]]]
    assert text.startswith("a,b")  # still found by search
    # Quotes cannot spread one row over any number of lines either.
    _, tables = _read("table", b"a,b\n" + b'"\n",' * 5000)
    assert len(tables[0][1]) <= 2


def _child(monkeypatch, tmp_path, code: str) -> None:
    script = tmp_path / "reader.py"
    script.write_text(code, encoding="utf-8")
    monkeypatch.setattr(parsers, "__file__", str(script))


def test_a_file_that_takes_too_long_is_given_up_and_the_upload_kept(monkeypatch, tmp_path):
    _child(monkeypatch, tmp_path, "import time; time.sleep(60)")
    monkeypatch.setattr(doc_files, "READ_SECONDS", 0.5)
    started = time.monotonic()
    assert doc_files.extract("a.pdf", "application/pdf", b"%PDF") == (None, None)
    assert time.monotonic() - started < ARRIVES


def test_a_reader_that_dies_leaves_the_file_unindexed(monkeypatch, tmp_path):
    _child(monkeypatch, tmp_path, "import os; os._exit(9)")
    assert doc_files.extract("a.pdf", "application/pdf", b"%PDF") == (None, None)


def test_the_reader_holds_none_of_slates_settings(monkeypatch, tmp_path):
    monkeypatch.setenv("SLATE_SECRET_KEY", "not-for-a-parser")
    _child(
        monkeypatch,
        tmp_path,
        "import json, os; print(json.dumps([' '.join(sorted(os.environ)), None]))",
    )
    text, _ = doc_files.extract("a.pdf", "application/pdf", b"%PDF")
    assert "SLATE" not in text


def test_uploads_wait_their_turn_and_say_so_when_it_does_not_come(monkeypatch):
    from slate.service.errors import Unavailable

    monkeypatch.setattr(doc_files, "_reading", threading.BoundedSemaphore(1))
    monkeypatch.setattr(doc_files, "READ_WAIT_SECONDS", 0.05)
    with doc_files._reading, pytest.raises(Unavailable, match="try this upload again"):
        doc_files.extract("a.csv", "text/csv", b"a,b")
    assert doc_files.extract("a.csv", "text/csv", b"a,b")[0] == "a,b"  # the turn was given back


@pytest.mark.skipif(sys.platform != "linux", reason="the memory limit is the kernel's")
def test_the_reader_cannot_outgrow_its_memory_limit(monkeypatch):
    code = (
        "import sys; sys.argv = ['x', 'text', '1']\n"
        f"import runpy; m = runpy.run_path({parsers.__file__!r})\n"
        "import io; sys.stdin = type('S', (), {'buffer': io.BytesIO(b'ok')})\n"
        "m['main'](); bytearray(2 * 1024**3)"
    )
    out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True)
    assert out.returncode != 0 and b"MemoryError" in out.stderr
