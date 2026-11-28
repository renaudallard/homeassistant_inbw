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

"""What the pages of mon-eau.inbw.be say, read off their markup.

Pure functions over the page text, so they can be tested on saved pages.
Each one raises :class:`PortalFormatError` when the page does not have the
shape it reads, rather than guessing.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date
import re

from .page import Element, parse


class PortalFormatError(Exception):
    """A page does not have the shape it is read for."""


type Reader[T] = Callable[[str], T]


@dataclass(frozen=True, slots=True)
class Connection:
    """A water connection of the account, with its meter."""

    id: str  # the portal's own number for it, in its page addresses
    number: str  # the connection number printed on bills, without slashes
    meter: str


@dataclass(frozen=True, slots=True)
class Invoice:
    """A row of the invoice list."""

    number: str
    issued: date
    kind: str  # as the portal words it, "Facture annuelle" for instance
    amount: float
    open_amount: float
    due: date | None
    status: str
    pdf: str | None  # path of the PDF on the portal


@dataclass(frozen=True, slots=True)
class Advances:
    """The advances page: what is billed until the next reading."""

    frequency: str
    amount: float
    next_date: date | None
    invoiced: float
    remaining: int


@dataclass(frozen=True, slots=True)
class ReadingForm:
    """The index form: whether a reading is asked for, and what it posts."""

    requested: bool
    last_index: int | None
    last_date: date | None
    fields: tuple[tuple[str, str], ...]  # every field of the form as it comes


_DAY = re.compile(r"(\d{2})/(\d{2})/(\d{4})", re.ASCII)
# Whole numbers only: one longer than these bounds is refused, not cut.
_AMOUNT = re.compile(r"(?<![\d.])-?\d{1,9}(?:\.\d{1,4})?(?![\d.])", re.ASCII)
_SEQRAC = re.compile(r"/client/mes_factures/(\d{1,12})", re.ASCII)
PDF_PATH = re.compile(r"/client/mes_factures/(\d{1,15})/pdf", re.ASCII)
_WAITING = re.compile(r"IS_WAITING_INDEX\s*=\s*(true|false)\b")
_COUNT = re.compile(r"\d{1,2}", re.ASCII)
_INDEX = re.compile(r"(?<!\d)(\d{1,9})\s*m³", re.ASCII)
_MONTHS = {
    "janvier": 1,
    "février": 2,
    "fevrier": 2,
    "mars": 3,
    "avril": 4,
    "mai": 5,
    "juin": 6,
    "juillet": 7,
    "août": 8,
    "aout": 8,
    "septembre": 9,
    "octobre": 10,
    "novembre": 11,
    "décembre": 12,
    "decembre": 12,
}
_LONG_DAY = re.compile(r"(\d{1,2})\s+([a-zéû]+)\s+(\d{4})", re.ASCII)
# A month's name is nine letters at most. Taken from the start of a word
# only: a long run of letters is then not read again from each of its own.
_MONTH = re.compile(r"(?<![a-zéû])([a-zéû]{3,9})\s+(\d{4})", re.ASCII)


def is_login_page(markup: str) -> bool:
    """Tell whether a page is the sign in form."""
    return 'name="_csrf_token"' in markup and 'name="_password"' in markup


def csrf_token(markup: str) -> str:
    """Return the token of the sign in form."""
    field = parse(markup).find("input", name="_csrf_token")
    if field is None or not field.attrs.get("value"):
        raise PortalFormatError("sign in form without a token")
    return field.attrs["value"]


def _day(text: str) -> date | None:
    match = _DAY.search(text)
    if match is None:
        return None
    day, month, year = (int(part) for part in match.groups())
    try:
        return date(year, month, day)
    except ValueError:
        return None


def long_day(text: str) -> date | None:
    """Read a date written out, such as "18 novembre 2026"."""
    match = _LONG_DAY.search(text.lower())
    if match is None or match.group(2) not in _MONTHS:
        return None
    try:
        return date(int(match.group(3)), _MONTHS[match.group(2)], int(match.group(1)))
    except ValueError:
        return None


def month_of(text: str) -> date | None:
    """Read a month written out, such as "février 2027", as its first day."""
    match = _MONTH.search(text.lower())
    if match is None or match.group(1) not in _MONTHS or match.group(2) == "0000":
        return None
    return date(int(match.group(2)), _MONTHS[match.group(1)], 1)


def amount(text: str) -> float:
    """Read an amount printed with a decimal comma or point.

    With a comma, points are thousands ("1.006,39"); without one, the
    advances page writes its amount with a decimal point ("251.6").
    """
    compact = text.replace("\xa0", "").replace(" ", "")
    if "," in compact:
        compact = compact.replace(".", "").replace(",", ".")
    match = _AMOUNT.search(compact)
    if match is None:
        raise PortalFormatError("no amount where one is expected")
    return float(match.group(0))


def _labelled(root: Element) -> dict[str, str]:
    """Return each "label : data" pair of the page's data lists."""
    pairs: dict[str, str] = {}
    for element in root.find_all(class_="data-list__element"):
        label = element.find(class_="data-list__label")
        data = element.find(class_="data-list__data")
        if label is not None and data is not None:
            pairs[label.text().rstrip(" :").strip()] = data.text()
    return pairs


def connections(markup: str) -> list[Connection]:
    """Read the connections page."""
    root = parse(markup)
    found: list[Connection] = []
    for point in root.find_all(class_="delivery-point"):
        pairs = _labelled(point)
        meter = pairs.get("N° de compteur", "").replace(" ", "")
        number = pairs.get("N° de raccordement", "").replace("/", "").replace(" ", "")
        ids = {
            match.group(1)
            for link in point.find_all("a")
            if (match := _SEQRAC.fullmatch(link.attrs.get("href", ""))) is not None
        }
        if len(ids) != 1 or not number:
            raise PortalFormatError("connection without its number or invoice link")
        found.append(Connection(id=ids.pop(), number=number, meter=meter))
    if not found and "delivery-points" not in markup:
        raise PortalFormatError("not the connections page")
    return found


def invoices(markup: str) -> list[Invoice]:
    """Read the invoice list."""
    root = parse(markup)
    table = root.find("table", id="invoices")
    if table is None:
        raise PortalFormatError("no invoice table")
    body = table.find("tbody")
    found: list[Invoice] = []
    for row in (body or table).find_all("tr"):
        cells = row.find_all("td")
        if not cells:
            continue
        if len(cells) < 7:
            raise PortalFormatError("invoice row with missing cells")
        issued = _day(cells[0].text())
        number = cells[5].text()
        if issued is None or not number.isdigit():
            raise PortalFormatError("invoice row without a date or number")
        link = next(
            (
                href
                for anchor in row.find_all("a")
                if PDF_PATH.fullmatch(href := anchor.attrs.get("href", "")) is not None
            ),
            None,
        )
        found.append(
            Invoice(
                number=number,
                issued=issued,
                kind=cells[1].text(),
                amount=amount(cells[2].text()),
                open_amount=amount(cells[3].text()),
                due=_day(cells[4].text()),
                status=cells[6].text(),
                pdf=link,
            )
        )
    return found


def advances(markup: str) -> Advances:
    """Read the advances page."""
    pairs = _labelled(parse(markup))
    try:
        frequency = pairs["Fréquence des acomptes"]
        value = amount(pairs["Montant de l’acompte (TVAC)"])
        invoiced = amount(pairs["Somme des acomptes déjà facturés (TVAC)"])
        count = _COUNT.fullmatch(pairs["Nombre d'acomptes restant à facturer"])
    except (KeyError, ValueError) as err:
        raise PortalFormatError(f"advances page without {err}") from None
    if count is None:
        raise PortalFormatError("advances page without a count of advances left")
    remaining = int(count.group())
    return Advances(
        frequency=frequency,
        amount=value,
        next_date=_day(pairs.get("Date du prochain acompte", "")),
        invoiced=invoiced,
        remaining=remaining,
    )


def reading_form(markup: str) -> ReadingForm:
    """Read the index form, and whether the page asks for a reading."""
    waiting = _WAITING.search(markup)
    if waiting is None:
        raise PortalFormatError("index page without its reading state")
    root = parse(markup)
    form = root.find("form", name="index_reading")
    if form is None:
        raise PortalFormatError("index page without its form")
    fields: list[tuple[str, str]] = []
    for element in form.iter():
        name = element.attrs.get("name")
        if not name:
            continue
        if element.tag == "input" and element.attrs.get("type") not in (
            "checkbox",
            "radio",
        ):
            fields.append((name, element.attrs.get("value", "")))
        elif element.tag == "button":
            # A Symfony submit field counts as clicked only when it is sent.
            fields.append((name, element.attrs.get("value", "")))
        elif element.tag == "textarea":
            fields.append((name, element.text()))
        elif element.tag == "select":
            options = element.find_all("option")
            chosen = next((o for o in options if "selected" in o.attrs), None)
            chosen = chosen or (options[0] if options else None)
            if chosen is not None:
                fields.append((name, chosen.attrs.get("value", chosen.text())))
    last = _labelled(root).get("Dernier index facturé", "")
    index = _INDEX.search(last)
    return ReadingForm(
        requested=waiting.group(1) == "true",
        last_index=int(index.group(1)) if index else None,
        last_date=long_day(last),
        fields=tuple(fields),
    )


def form_errors(markup: str) -> list[str]:
    """Return the error messages a posted form came back with."""
    root = parse(markup)
    found = [
        text
        for element in root.find_all(class_="invalid-feedback")
        + root.find_all(class_="form-error-message")
        + root.find_all(class_="alert-danger")
        if (text := element.text())
    ]
    return found[:5]
