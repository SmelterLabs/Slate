"""Reading an uploaded file's text and tables, in a process of its own.

    python -I extract.py <kind> <inflated-byte cap>     file on stdin, JSON on stdout

A PDF, a Word file or a workbook is a program for its parser: a small one can ask for hours of
work or gigabytes of memory, and no check made beforehand covers every way to do it. So
`service.doc_files.extract` runs this file as a child process for each upload that needs a
parser and ends it when it takes too long; on Linux the child also may not grow past
`MEMORY_BYTES`. Whatever a file does, the server keeps serving and the upload is stored,
only not indexed. The child is started without Slate's environment, so it holds no secret.

The limits below bound the honest work: they cut a large file short instead of losing all of
its text. This module imports nothing of Slate's and loads a parser only when it needs one,
which keeps a child cheap to start.
"""

from __future__ import annotations

import csv
import io
import json
import sys
import time
import xml.etree.ElementTree as ET
import zipfile
import zlib
from typing import Any
from xml.parsers import expat

MEMORY_BYTES = 1024 * 1024 * 1024  # what the child may map, the interpreter included
CPU_SECONDS = 30

MAX_TEXT = 300_000  # characters kept per revision
MAX_TABLE_ROWS = 2_000
MAX_TABLE_COLS = 200
MAX_TABLE_SHEETS = 64
# Characters kept per cell and in all of a revision's tables together. A workbook's cells can
# all point at one long shared string, so the inflated-size check alone does not bound what
# reading the cells out produces; this does. Past the budget the tables are cut short.
MAX_CELL = 1_000
MAX_TABLE_CHARS = 4_000_000
# Cells kept in all of a revision's tables, empty ones included: a sparse sheet whose last cell
# sits far out cost nothing against the character budget yet filled millions of empty cells.
MAX_TABLE_CELLS = 400_000
# A PDF is read for at most this many pages and seconds, and at most PDF_CONTENT_BYTES of
# decoded page content (pypdf parses about a megabyte a second in pure Python, and the
# deadline is only checked between pages), whatever its streams claim to weigh.
MAX_PDF_PAGES = 300
PDF_SECONDS = 15.0
PDF_CONTENT_BYTES = 16 * 1024 * 1024
MAX_FORM_DEPTH = 8
XLSX_SECONDS = 15.0
MAX_ROW_CELLS = 16_384  # the columns a spreadsheet has
MAX_ROW_CHARS = 2_000_000  # one CSV row, over as many lines as its quotes span
DOCX_SECONDS = 15.0
MAX_WORD_ELEMENTS = 2_000_000  # XML elements in a Word file's text part
MAX_TREE_ELEMENTS = 250_000  # XML elements in a workbook part that is loaded as one tree
# A zip member this much bigger than its compressed bytes is a bomb, not a spreadsheet: real
# OOXML parts deflate 10-50x. Only members over RATIO_FLOOR count (a tiny part may be anything).
MAX_INFLATE_RATIO = 200
RATIO_FLOOR = 4 * 1024 * 1024


def _check_member(info: zipfile.ZipInfo, cap: int) -> None:
    """Refuse a package member by what the directory says of it. Only stored and deflated
    members are read (OOXML allows no other): Python inflates the rest without a limit."""
    if info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise ValueError(f"{info.filename} is compressed in a way OOXML does not allow")
    if info.file_size > cap:
        raise ValueError(f"{info.filename} inflates to {info.file_size} bytes, over cap")
    if info.file_size > RATIO_FLOOR and info.file_size > MAX_INFLATE_RATIO * max(
        info.compress_size, 1
    ):
        raise ValueError(f"{info.filename} inflates {MAX_INFLATE_RATIO}x or more")


def _check_archive(data: bytes, cap: int) -> None:
    """Refuse an OOXML package before any parser inflates it: every member's declared size and
    their total must fit the cap, no member may inflate absurdly, and the declared sizes are
    then verified by inflating each member in chunks under the same budget (a central directory
    can lie). Raises ValueError, the failure `read` turns into "not indexed"."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        total = 0
        for info in archive.infolist():
            _check_member(info, cap)
            total += info.file_size
            if total > cap:
                raise ValueError(f"the package inflates to over {cap} bytes")
        seen = 0
        for info in archive.infolist():
            with archive.open(info) as source:
                while chunk := source.read(64 * 1024):
                    seen += len(chunk)
                    if seen > cap:
                        raise ValueError(f"the package inflates to over {cap} bytes")


def _decode(data: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "cp1252"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="replace")


class _Budget:
    """Characters left for one revision's tables (`MAX_TABLE_CHARS`), shared by every sheet."""

    def __init__(self) -> None:
        self.left = MAX_TABLE_CHARS
        self.cells_left = MAX_TABLE_CELLS

    def cells(self, values: Any) -> list[str] | None:
        """One row's cells, each cut to `MAX_CELL`; None once either budget is spent."""
        if self.left <= 0 or self.cells_left <= 0:
            return None
        out = []
        for v in values:
            cell = "" if v is None else str(v)[:MAX_CELL]
            self.left -= len(cell)
            out.append(cell)
        self.cells_left -= len(out)
        return out


def _csv_rows(text: str) -> list[list[str]]:
    budget = _Budget()
    sample = text[:4096]
    delim = "\t" if "\t" in sample and sample.count("\t") >= sample.count(",") else ","
    rows: list[list[str]] = []
    fed = 0

    def lines() -> Any:
        # The reader builds a whole row before the column limit cuts it, so a row that runs on
        # past `MAX_ROW_CHARS` ends the reading.
        nonlocal fed
        for line in io.StringIO(text):
            fed += len(line)
            if fed > MAX_ROW_CHARS:
                return
            yield line

    for row in csv.reader(lines(), delimiter=delim):
        fed = 0
        cells = budget.cells(row[:MAX_TABLE_COLS])
        if cells is None:
            break
        rows.append(cells)
        if len(rows) >= MAX_TABLE_ROWS:
            break
    return rows


def _in_time(deadline: float) -> None:
    if time.monotonic() > deadline:
        raise ValueError(f"the workbook takes over {XLSX_SECONDS:g} seconds to read")


def _count_elements(data: bytes, deadline: float) -> dict[str, int]:
    """Walk every part of the package once, as a stream: part name -> XML elements in it.
    Refuses a DOCTYPE (it defines entities; the parser itself finds it, so no encoding, comment
    or part name hides one) and a row with more cells than a spreadsheet has columns (openpyxl
    builds a whole row before Slate cuts it)."""
    counts: dict[str, int] = {}

    def doctype(*_: Any) -> None:
        raise ValueError("a part declares a DOCTYPE, which OOXML never does")

    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        for info in archive.infolist():
            elements = cells = 0

            def start(tag: str, _attrs: Any) -> None:
                nonlocal elements, cells
                elements += 1
                name = tag.rpartition(":")[2]
                if name == "row":
                    cells = 0
                elif name == "c":
                    cells += 1
                    if cells > MAX_ROW_CELLS:
                        raise ValueError(f"a row has over {MAX_ROW_CELLS} cells")

            parser = expat.ParserCreate()
            parser.StartDoctypeDeclHandler = doctype
            parser.StartElementHandler = start
            with archive.open(info) as source:
                try:
                    while chunk := source.read(64 * 1024):
                        _in_time(deadline)
                        parser.Parse(chunk, False)
                except expat.ExpatError:
                    pass  # not XML (an image, a macro): openpyxl's parser stops there too
            counts[info.filename] = max(elements, counts.get(info.filename, 0))
    return counts


class _Timed:
    """A part openpyxl reads as a stream: every chunk checks the deadline."""

    def __init__(self, source: Any, deadline: float) -> None:
        self._source = source
        self._deadline = deadline

    def read(self, n: int = -1) -> bytes:
        _in_time(self._deadline)
        return self._source.read(n)

    def close(self) -> None:
        self._source.close()

    def __enter__(self) -> _Timed:
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()


def _open_workbook(data: bytes, deadline: float) -> Any:
    """`openpyxl.load_workbook(read_only=True)` within Slate's limits. openpyxl streams the
    sheets and shared strings (`archive.open`) and loads every other part whole as a tree
    (`archive.read`). It parses a sheet's part once per `<sheet>` that names it, so only the
    sheets Slate keeps are opened, and two naming one part (no spreadsheet program writes that)
    are refused."""
    from openpyxl.reader.excel import ExcelReader

    counts = _count_elements(data, deadline)

    class Reader(ExcelReader):
        def read_worksheets(self) -> None:
            sheets = [(s, r) for s, r in self.parser.find_sheets() if "chartsheet" not in r.Type]
            sheets = sheets[:MAX_TABLE_SHEETS]
            if len({rel.target for _, rel in sheets}) < len(sheets):
                raise ValueError("two sheets share one part")
            self.parser.sheets = [sheet for sheet, _ in sheets]
            super().read_worksheets()

    reader = Reader(io.BytesIO(data), read_only=True, keep_links=False)
    archive = reader.archive
    stream, whole = archive.open, archive.read

    def tree(name: str) -> bytes:
        if counts.get(name, 0) > MAX_TREE_ELEMENTS:
            raise ValueError(f"{name} has over {MAX_TREE_ELEMENTS} elements")
        _in_time(deadline)
        # `read` opens the part through the archive's own `open`, which is timed below.
        return whole(name)

    archive.open = lambda *args, **kw: _Timed(stream(*args, **kw), deadline)
    archive.read = tree
    reader.read()
    return reader.wb


def _xlsx_sheets(data: bytes, cap: int) -> list[tuple[str, list[list[str]]]]:
    # openpyxl loads xl/sharedStrings.xml whole even read-only; the row and column limits
    # below only apply after that, so the package is measured first.
    deadline = time.monotonic() + XLSX_SECONDS
    _check_archive(data, cap)
    budget = _Budget()
    wb = _open_workbook(data, deadline)
    out: list[tuple[str, list[list[str]]]] = []
    for ws in wb.worksheets:
        if budget.left <= 0 or budget.cells_left <= 0:
            break
        rows: list[list[str]] = []
        for row in ws.iter_rows(
            values_only=True,
            max_row=min(ws.max_row or MAX_TABLE_ROWS, MAX_TABLE_ROWS),
            max_col=min(ws.max_column or MAX_TABLE_COLS, MAX_TABLE_COLS),
        ):
            cells = budget.cells(row[:MAX_TABLE_COLS])
            if cells is None:
                break
            while cells and cells[-1] == "":
                cells.pop()
            rows.append(cells)
            if len(rows) >= MAX_TABLE_ROWS:
                break
        while rows and not rows[-1]:
            rows.pop()
        out.append((ws.title, rows))
    wb.close()
    return out


def _tables_text(sheets: list[tuple[str, list[list[str]]]]) -> str:
    """The sheets as searchable text, written up to `MAX_TEXT` characters and no further."""
    out = io.StringIO()
    left = MAX_TEXT
    for n, (name, rows) in enumerate(sheets):
        for part in ("\n\n" if n else "", f"## {name}\n", *_lines(rows)):
            if left <= 0:
                return out.getvalue()
            out.write(part[:left])
            left -= len(part)
    return out.getvalue()


def _lines(rows: list[list[str]]) -> Any:
    for n, r in enumerate(rows):
        yield ("\n" if n else "") + "\t".join(r)


def _docx_text(data: bytes, cap: int) -> str:
    # Streaming target: no XML tree, descendant rescans, or unbounded output join.
    # Continue parsing after the output cap to reject malformed/DTD-bearing tails too.
    ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"

    class TextTarget:
        def __init__(self):
            self.out = io.StringIO()
            self.remaining = MAX_TEXT
            self.depth = 0
            self.elements = 0
            self.paragraph = False
            self.text = False
            self.seen_paragraph = False

        def append(self, value):
            kept = value[: self.remaining]
            self.out.write(kept)
            self.remaining -= len(kept)

        def start(self, tag, attrs):
            self.elements += 1
            if self.elements > MAX_WORD_ELEMENTS:
                raise ValueError(f"the Word text has over {MAX_WORD_ELEMENTS} elements")
            self.depth += 1
            if self.depth > 128:
                raise ValueError("Word XML nesting is too deep")
            if tag == ns + "p":
                if self.paragraph:
                    raise ValueError("Nested Word paragraphs are not supported")
                self.paragraph = True
                if self.seen_paragraph:
                    self.append("\n")
                self.seen_paragraph = True
            if tag == ns + "t":
                if self.text:
                    raise ValueError("Nested Word text is not supported")
                self.text = True

        def end(self, tag):
            if tag == ns + "t":
                self.text = False
            if tag == ns + "p":
                self.paragraph = False
            self.depth -= 1

        def data(self, value):
            if self.paragraph and self.text and self.remaining:
                self.append(value)

        def doctype(self, name, pubid, system):
            raise ValueError("DOCTYPE is not allowed in OOXML")

        def close(self):
            return self.out.getvalue()

    parser = ET.XMLParser(target=TextTarget())
    deadline = time.monotonic() + DOCX_SECONDS
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        part = archive.getinfo("word/document.xml")
        _check_member(part, cap)
        with archive.open(part) as source:
            size = 0
            while chunk := source.read(64 * 1024):
                size += len(chunk)
                if size > cap:
                    raise ValueError("Word text part is too large")
                if time.monotonic() > deadline:
                    raise ValueError(f"the Word text takes over {DOCX_SECONDS:g} seconds to read")
                parser.feed(chunk)
    return parser.close()


def _streams_of(page: Any) -> list[Any]:
    """The content streams pypdf decodes to read a page's text: its `/Contents` (one stream
    or an array) and every form XObject its resources draw, nested forms included (each
    object once, at most `MAX_FORM_DEPTH` levels down)."""
    found: list[Any] = []
    contents = page.get("/Contents")
    contents = contents.get_object() if contents is not None else None
    if isinstance(contents, list):
        found.extend(c.get_object() for c in contents)
    elif contents is not None:
        found.append(contents)
    seen: set[int] = set()

    def forms(holder: Any, depth: int) -> None:
        resources = holder.get("/Resources")
        resources = resources.get_object() if resources is not None else None
        xobjects = resources.get("/XObject") if resources is not None else None
        if xobjects is None:
            return
        if depth >= MAX_FORM_DEPTH:
            raise ValueError("form XObjects nest too deep")
        for ref in xobjects.get_object().values():
            obj = ref.get_object()
            if id(obj) in seen or obj.get("/Subtype") != "/Form":
                continue
            seen.add(id(obj))
            found.append(obj)
            forms(obj, depth + 1)

    forms(page, 0)
    return found


# Short names some writers give a stream's filter (PDF 32000-1, table 94); pypdf reads only
# the full ones.
_FILTER_NAMES = {
    "/Fl": "/FlateDecode",
    "/AHx": "/ASCIIHexDecode",
    "/A85": "/ASCII85Decode",
    "/LZW": "/LZWDecode",
    "/RL": "/RunLengthDecode",
    "/CCF": "/CCITTFaxDecode",
    "/DCT": "/DCTDecode",
}
# Image codecs: pypdf does not decode them to read text, so their bytes cost what they weigh.
_IMAGE_FILTERS = {"/CCITTFaxDecode", "/DCTDecode", "/JBIG2Decode", "/JPXDecode"}


def _filters(stream: Any) -> list[str]:
    """The stream's filters by their full names, which are also written back to the stream so
    pypdf reads the page the same way it was measured."""
    from pypdf.generic import ArrayObject, NameObject

    value = stream.get("/Filter")
    value = value.get_object() if value is not None else None
    if value is None:
        return []
    given = [str(n) for n in (value if isinstance(value, list) else [value])]
    names = [_FILTER_NAMES.get(n, n) for n in given]
    if names != given:
        stream[NameObject("/Filter")] = ArrayObject(NameObject(n) for n in names)
    return names


def _decoded_size(stream: Any, remaining: int) -> int:
    """How many bytes `stream` decodes to, through its whole filter chain with the names
    normalised as pypdf reads them. Flate output is capped at `remaining + 1`, so a stream
    over the budget costs at most that much to measure; the ASCII filters only shrink or
    expand their input a little. A filter that cannot be measured cheaply (LZW, run-length,
    an unknown name) or a stream that will not decode raises ValueError: the page is then
    not read."""
    data = getattr(stream, "_data", b"") or b""
    for name in _filters(stream):
        if name in _IMAGE_FILTERS:
            break
        if name == "/FlateDecode":
            try:
                data = zlib.decompressobj().decompress(data, remaining + 1)
            except zlib.error as e:
                raise ValueError(f"a content stream does not inflate: {e}") from None
        elif name == "/ASCIIHexDecode":
            from pypdf.filters import ASCIIHexDecode

            data = ASCIIHexDecode.decode(data)
        elif name == "/ASCII85Decode":
            from pypdf.filters import ASCII85Decode

            data = ASCII85Decode.decode(data)
        else:
            raise ValueError(f"content stream filter {name} is not measured")
        if len(data) > remaining:
            break
    return len(data)


class _OverBudget(Exception):
    pass


def _pdf_text(data: bytes, cap: int) -> str:
    """Pages' text, within fixed limits on the work: `MAX_TEXT` characters, `MAX_PDF_PAGES`
    pages, `PDF_SECONDS` of reading (checked between pages and at each piece of text inside
    one), and the inflated-byte cap. pypdf decodes each page's
    content streams to read it, so they are measured first and pages past the budget are
    never opened; a page whose streams cannot be measured is skipped."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    pages = []
    chars = 0
    remaining = min(cap, PDF_CONTENT_BYTES)
    deadline = time.monotonic() + PDF_SECONDS

    def on_time(*_: Any) -> None:
        # Called by pypdf for each piece of text: the deadline holds inside a page too, not
        # only between pages (one page can hold all of a file's work).
        if time.monotonic() >= deadline:
            raise _OverBudget()

    for n, page in enumerate(reader.pages, 1):
        if n > MAX_PDF_PAGES or time.monotonic() >= deadline:
            break
        try:
            for stream in _streams_of(page):
                remaining -= _decoded_size(stream, remaining)
                if remaining < 0:
                    raise _OverBudget()
            text = page.extract_text(visitor_text=on_time) or ""
        except _OverBudget:
            break
        except Exception:  # noqa: BLE001 - a broken page must not sink the upload
            text = ""
        pages.append(f"--- page {n} ---\n{text.strip()}")
        chars += len(pages[-1])
        if chars > MAX_TEXT:
            break
    return "\n".join(pages)


Tables = list[list[Any]]  # [[sheet name, rows], ...]: the JSON in `doc_files.tables_json`


def read(kind: str, data: bytes, cap: int) -> tuple[str | None, Tables | None]:
    """A file's searchable text and, for a table or a workbook, its tables. `kind` is
    `doc_files.text_kind`'s answer; a CSV's one table has no name of its own (""). Raises
    whatever its parser raises: the caller treats any failure as a file that cannot be read."""
    tables: Tables | None = None
    if kind == "table":
        text = _decode(data)
        tables = [["", _csv_rows(text)]]
    elif kind == "xlsx":
        sheets = _xlsx_sheets(data, cap)
        tables = [[name, rows] for name, rows in sheets]
        text = _tables_text(sheets)
    elif kind == "docx":
        text = _docx_text(data, cap)
    elif kind == "pdf":
        text = _pdf_text(data, cap)
    else:
        text = _decode(data)
    # NUL ends a string in SQLite, and half a surrogate pair cannot be stored at all.
    text = text.replace("\x00", "")[:MAX_TEXT].encode("utf-8", "replace").decode()
    return (text if text.strip() else None), tables


def main() -> None:
    kind, cap = sys.argv[1], int(sys.argv[2])
    try:
        import resource  # Linux and macOS; elsewhere the parent's time limit stands alone

        resource.setrlimit(resource.RLIMIT_AS, (MEMORY_BYTES, MEMORY_BYTES))
        resource.setrlimit(resource.RLIMIT_CPU, (CPU_SECONDS, CPU_SECONDS))
    except (ImportError, ValueError, OSError):
        pass
    sys.stdout.write(json.dumps(read(kind, sys.stdin.buffer.read(), cap)))


if __name__ == "__main__":
    main()
