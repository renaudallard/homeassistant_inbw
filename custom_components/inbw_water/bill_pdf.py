# Copyright (c) 2026 Renaud Allard <renaud@allard.it>
#
# Redistribution and use in source and binary forms, with or without
# modification, are permitted provided that the following conditions are met:
#
# 1. Redistributions of source code must retain the above copyright notice,
#    this list of conditions and the following disclaimer.
#
# 2. Redistributions in binary form must reproduce the above copyright notice,
#    this list of conditions and the following disclaimer in the documentation
#    and/or other materials provided with the distribution.
#
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS "AS IS"
# AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO, THE
# IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
# ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE
# LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR
# CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF
# SUBSTITUTE GOODS OR SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS
# INTERRUPTION) HOWEVER CAUSED AND ON ANY THEORY OF LIABILITY, WHETHER IN
# CONTRACT, STRICT LIABILITY, OR TORT (INCLUDING NEGLIGENCE OR OTHERWISE)
# ARISING IN ANY WAY OUT OF THE USE OF THIS SOFTWARE, EVEN IF ADVISED OF THE
# POSSIBILITY OF SUCH DAMAGE.

"""Lay the text of an inBW bill out in rows, as it is printed.

pypdf's own text output runs the columns of a bill into each other, and its
layout mode gives nothing for these files. Their text is simple though: each
cell is set with a text matrix or a move, then shown. So the position of
every string is read straight off the content stream, and strings sharing a
baseline make a row, left to right.

Only the operators that place and show text are followed. A string shown
right after another, with no move in between, continues it.

The work is bounded whatever the file: each form is read once per page, and
the bytes a stream unpacks to, the operations and the characters of the
whole file are counted against a cap, the bytes before a stream is parsed.
"""

from collections.abc import Iterator
from dataclasses import dataclass, field
import io
from typing import Any

from pypdf import PdfReader
from pypdf.generic import ContentStream, IndirectObject

# A bill is four pages and under 300 kB. Anything far past either is not
# one, and is refused before pypdf spends time on it.
MAX_PDF_BYTES = 4 * 1024 * 1024
MAX_PAGES = 12
# Form XObjects inside form XObjects: the bills nest one level.
MAX_DEPTH = 3
# Strings in one stream: a bill page holds about 300.
MAX_PIECES = 5000
# Unpacked stream bytes, operations and characters in the whole file: a
# bill unpacks to about 170 kB, with about 15000 operations and 20000
# characters.
MAX_STREAM_BYTES = 2 * 1024 * 1024
MAX_OPERATIONS = 200_000
MAX_CHARS = 200_000
# Two strings belong to the same row when their baselines are this close,
# in the units of the stream. The bills set text in hundredths of a point:
# rows are 234 apart, and the cells of one row up to 8 off each other.
ROW_TOLERANCE = 40.0


class BillPdfError(Exception):
    """The file is not a PDF that can be read as a bill."""


@dataclass(frozen=True, slots=True)
class Cell:
    """A string, and where it starts."""

    x: float
    y: float
    text: str


@dataclass(slots=True)
class _Budget:
    """What is left to spend on one file, and the forms read on a page."""

    stream_bytes: int = MAX_STREAM_BYTES
    operations: int = MAX_OPERATIONS
    chars: int = MAX_CHARS
    drawn: set[int] = field(default_factory=set)

    def spend(self, operations: int = 0, chars: int = 0, stream: int = 0) -> None:
        self.operations -= operations
        self.chars -= chars
        self.stream_bytes -= stream
        if self.operations < 0 or self.chars < 0 or self.stream_bytes < 0:
            raise BillPdfError("too much text for a bill")


def _text(operand: Any) -> str:
    """Return the string of a Tj operand, or of the strings of a TJ array."""
    if isinstance(operand, list):
        return "".join(
            _text(item) for item in operand if isinstance(item, (str, bytes))
        )
    if isinstance(operand, bytes):
        return operand.decode("latin-1")
    return str(operand)


def _move(line: list[float], tx: float, ty: float) -> None:
    """Start the next line of text at an offset from the current one."""
    line[4] += tx * line[0] + ty * line[2]
    line[5] += tx * line[1] + ty * line[3]


def _cells(
    stream: Any, reader: PdfReader, resources: Any, depth: int, budget: _Budget
) -> Iterator[list[Cell]]:
    """Yield the strings of a content stream, then of the forms it draws.

    Each stream is placed in its own coordinates, so its cells come as one
    list and are never mixed with another stream's.
    """
    # Tokenizing costs far more than the bytes: they are counted first.
    budget.spend(stream=len(stream.get_data()))
    content = ContentStream(stream, reader)
    operations = content.operations
    budget.spend(len(operations))
    # Each cell as its position and the parts of its string.
    pieces: list[tuple[float, float, list[str]]] = []
    forms: list[Any] = []
    line = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
    leading = 0.0
    joined = False
    for operands, operator in operations:
        if operator == b"BT":
            line = [1.0, 0.0, 0.0, 1.0, 0.0, 0.0]
            joined = False
        elif operator == b"Tm" and len(operands) == 6:
            line = [float(value) for value in operands]
            joined = False
        elif operator in (b"Td", b"TD") and len(operands) == 2:
            tx, ty = float(operands[0]), float(operands[1])
            if operator == b"TD":
                leading = -ty
            _move(line, tx, ty)
            joined = False
        elif operator == b"TL" and len(operands) == 1:
            leading = float(operands[0])
        elif operator in (b"T*", b"'", b'"'):
            # The two quote operators move to the next line, then show.
            _move(line, 0.0, -leading)
            joined = False
        if operator in (b"Tj", b"TJ", b"'", b'"') and operands:
            text = _text(operands[-1])
            budget.spend(chars=len(text))
            if joined and pieces:
                pieces[-1][2].append(text)
            else:
                pieces.append((line[4], line[5], [text]))
                joined = True
            if len(pieces) > MAX_PIECES:
                raise BillPdfError("too many strings in a stream")
        elif operator == b"Do" and operands and depth < MAX_DEPTH:
            forms.append(operands[0])
    yield [Cell(x, y, "".join(parts)) for x, y, parts in pieces]
    xobjects = resources.get("/XObject") if resources is not None else None
    if xobjects is None:
        return
    xobjects = xobjects.get_object()
    for name in forms:
        form = xobjects.get(name)
        if isinstance(form, IndirectObject):
            form = form.get_object()
        if form is None or form.get("/Subtype") != "/Form":
            continue
        # A form drawn again would only repeat its text, at no new place
        # this reads, and could make the work grow with every draw.
        if id(form) in budget.drawn:
            continue
        budget.drawn.add(id(form))
        inner = form.get("/Resources")
        yield from _cells(
            form,
            reader,
            inner.get_object() if inner is not None else resources,
            depth + 1,
            budget,
        )


def _rows(cells: list[Cell]) -> list[list[str]]:
    """Group cells on one baseline, top of the page first, each left to right.

    The bills flip the y axis, so a larger y is further down; the order of
    the rows follows the sign of the text matrix through the y value itself.
    """
    ordered = sorted(cells, key=lambda cell: (cell.y, cell.x))
    rows: list[list[Cell]] = []
    for cell in ordered:
        if rows and abs(rows[-1][0].y - cell.y) <= ROW_TOLERANCE:
            rows[-1].append(cell)
        else:
            rows.append([cell])
    return [
        [text for cell in sorted(row, key=lambda c: c.x) if (text := cell.text.strip())]
        for row in rows
    ]


def pdf_rows(data: bytes) -> list[list[list[str]]]:
    """Return each page of a bill as rows of cells.

    Blocking: run it in an executor. Raises :class:`BillPdfError` on a file
    that is not a PDF, too large, or that pypdf cannot read.
    """
    if len(data) > MAX_PDF_BYTES:
        raise BillPdfError("file too large for a bill")
    if not data.startswith(b"%PDF-"):
        raise BillPdfError("not a PDF")
    try:
        return _pages(PdfReader(io.BytesIO(data)))
    except BillPdfError:
        raise
    except Exception as err:  # noqa: BLE001
        # pypdf raises about any type on a damaged file, its own errors,
        # assertions and missing dependencies among them: a bill it cannot
        # read is refused, never left to fail the whole read.
        raise BillPdfError(f"unreadable PDF ({type(err).__name__})") from None


def _pages(reader: PdfReader) -> list[list[list[str]]]:
    """Return the rows of every page a reader holds."""
    if len(reader.pages) > MAX_PAGES:
        raise BillPdfError("too many pages for a bill")
    pages: list[list[list[str]]] = []
    budget = _Budget()
    for page in reader.pages:
        resources = page.get("/Resources")
        resources = resources.get_object() if resources is not None else None
        contents = page.get_contents()
        rows: list[list[str]] = []
        budget.drawn = set()
        if contents is not None:
            for cells in _cells(contents, reader, resources, 0, budget):
                rows.extend(row for row in _rows(cells) if row)
        pages.append(rows)
    return pages
