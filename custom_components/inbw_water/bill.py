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

"""Read a yearly inBW water bill, line by line.

A yearly bill ("Facture annuelle") prints the readings it settles, then
every billed line: the yearly fees of distribution and sanitation (20 x CVD
and 30 x CVA, billed a year ahead), the volume in its tiers at each tariff
in force during the period, and the social fund. It ends with what the
period cost, the advances already invoiced and what is left to pay.

A bill is taken whole or not at all. Every line has to be its quantity
times its unit price, with its VAT, every block has to add up to the
subtotal printed under it, the blocks to the cost of the period, with and
without VAT, each tier block to the volume billed, and the VAT table to the
total. A row of the table this does not know refuses the bill, naming the
row, rather than leaving a line out.
"""

from dataclasses import asdict, dataclass
from datetime import date
import re
from typing import Any

from .portal import month_of

# What a printed amount may be off by from what its parts give: the bill
# rounds each line to the cent before adding them up. A line is held to its
# unrounded quantity times price, so a half cent rounds either way.
CENT = 0.0051
# Lines with VAT are printed to a tenth of a cent.
MILLI = 0.0011
# Advances in a year at most: monthly.
MAX_ADVANCES = 12

# ASCII digits only, of a bounded length: int() reads any script's digits,
# and a long enough number would overflow, or read as infinity.
_NUMBER = re.compile(r"-?\d{1,3}(?:\.\d{3}){0,3}(?:,\d{1,6})?", re.ASCII)
_INTEGER = re.compile(r"\d{1,3}(?:\.\d{3}){0,3}", re.ASCII)
_CODE = re.compile(r"\((\d)\)", re.ASCII)
_SHORT_DAY = re.compile(r"(\d{2})/(\d{2})/(\d{2})", re.ASCII)
_READING = re.compile(
    r"(?P<meter>\d{4,15}) (?P<start>\d{2} ?/ ?\d{2} ?/ ?\d{2}) \S{1,2} "
    r"(?P<end>\d{2} ?/ ?\d{2} ?/ ?\d{2}) (?P<days>\d{1,4}) "
    r"(?P<first>\d{1,3}(?:\.\d{3}){0,3}) \S{1,2} "
    r"(?P<last>\d{1,3}(?:\.\d{3}){0,3}) "
    r"(?P<how>[^\d].{0,80}?) (?P<volume>\d{1,3}(?:\.\d{3}){0,3})",
    re.ASCII,
)
_TARIFF_DAY = re.compile(r"au tarif du (\d{2})\.(\d{2})\.(\d{4})", re.ASCII)
_TARIFF_YEAR = re.compile(r"au tarif (\d{4})\b", re.ASCII)
_TIER = re.compile(r"\b(CVD|CVA) - tranche (\d)\b", re.ASCII)
_RATE = re.compile(r"(\d{1,2}) %", re.ASCII)

UNITS = {"m³": "m³", "j": "day"}
SECTIONS = (
    ("Distribution", "distribution"),
    ("Assainissement", "sanitation"),
    ("Autres composantes", "other"),
)


class BillFormatError(Exception):
    """The PDF is not a yearly bill this can read whole."""


@dataclass(frozen=True, slots=True)
class BillLine:
    """One billed line, as printed. Money before VAT unless said."""

    section: str  # distribution, sanitation or other
    kind: str  # see _kind
    label: str
    tariff: str | None  # ISO day the tariff of the line took effect
    start: str | None  # the days a yearly fee line covers
    end: str | None
    quantity: float
    unit: str  # m³ or day
    unit_price: float
    total: float
    vat: float
    total_incl: float


@dataclass(frozen=True, slots=True)
class Reading:
    """A meter reading pair the bill settles."""

    meter: str
    start: str
    end: str
    days: int
    first: int
    last: int
    how: str
    volume: int


@dataclass(frozen=True, slots=True)
class YearlyBill:
    """What a yearly bill says, checked to add up."""

    number: str
    kind: str
    issued: str
    meter: str
    connection: str
    start: str  # day of the first reading
    end: str  # day of the last reading
    days: int
    volume: int  # m³ billed
    readings: tuple[Reading, ...]
    lines: tuple[BillLine, ...]
    cost: float  # the period, before VAT
    cost_incl: float  # the period, with VAT
    advances: float  # the advances taken off, with VAT, as a negative
    total_incl: float  # what the bill asked for, negative for a refund
    next_advance: float | None
    advance_frequency: str | None
    advance_count: int | None
    next_advance_month: str | None
    next_reading_month: str | None

    def as_dict(self) -> dict[str, Any]:
        """Return the bill as plain data, for the store."""
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> YearlyBill:
        """Rebuild a bill from what :meth:`as_dict` gave."""
        values = dict(data)
        values["readings"] = tuple(Reading(**item) for item in data["readings"])
        values["lines"] = tuple(BillLine(**item) for item in data["lines"])
        return cls(**values)


def _number(text: str) -> float:
    if _NUMBER.fullmatch(text) is None:
        raise BillFormatError(f"not a number: {text[:20]}")
    return float(text.replace(".", "").replace(",", "."))


def _integer(text: str) -> int:
    if _INTEGER.fullmatch(text) is None:
        raise BillFormatError(f"not a whole number: {text[:20]}")
    return int(text.replace(".", ""))


def _decimals(text: str) -> int:
    return len(text.rpartition(",")[2]) if "," in text else 0


def _short_day(text: str) -> date:
    match = _SHORT_DAY.fullmatch(text.replace(" ", ""))
    if match is None:
        raise BillFormatError(f"not a date: {text[:20]}")
    day, month, year = (int(part) for part in match.groups())
    try:
        return date(2000 + year, month, day)
    except ValueError:
        raise BillFormatError(f"not a date: {text[:20]}") from None


def _kind(label: str) -> str:
    """Name a line by what it bills, refusing one this does not know."""
    if "20xCVD" in label.replace(" ", ""):
        return "fee_distribution"
    if "30xCVA" in label.replace(" ", ""):
        return "fee_sanitation"
    tier = _TIER.search(label)
    if tier is not None:
        part = "distribution" if tier.group(1) == "CVD" else "sanitation"
        return f"{part}_tier{tier.group(2)}"
    if "fonds social" in label.lower():
        return "social_fund"
    raise BillFormatError(f"unknown line in the bill: {label[:80]}")


def _tariff(label: str) -> str | None:
    match = _TARIFF_DAY.search(label)
    if match is not None:
        day, month, year = (int(part) for part in match.groups())
        try:
            return date(year, month, day).isoformat()
        except ValueError:
            return None
    match = _TARIFF_YEAR.search(label)
    if match is None or match.group(1) == "0000":
        return None
    return date(int(match.group(1)), 1, 1).isoformat()


def _line(section: str, cells: list[str], rates: dict[str, float]) -> BillLine:
    """Read a line of the detail table, from its last six cells backwards."""
    qty_text, unit, price_text, total_text, code_text, incl_text = cells[-6:]
    code = _CODE.fullmatch(code_text)
    if code is None or unit not in UNITS or _decimals(total_text) != 2:
        raise BillFormatError(f"unknown row in the bill: {' '.join(cells)[:120]}")
    label_cells = [cell for cell in cells[:-6] if cell != "Consommation :"]
    days = [cell for cell in label_cells if _SHORT_DAY.fullmatch(cell)]
    label = " ".join(
        cell for cell in label_cells if cell != "au" and not _SHORT_DAY.fullmatch(cell)
    )
    start = end = None
    if days:
        if len(days) != 2:
            raise BillFormatError(f"line with an odd period: {label[:80]}")
        start, end = (_short_day(day).isoformat() for day in days)
    line = BillLine(
        section=section,
        kind=_kind(label),
        label=label,
        tariff=_tariff(label),
        start=start,
        end=end,
        quantity=float(_integer(qty_text)),
        unit=UNITS[unit],
        unit_price=_number(price_text),
        total=_number(total_text),
        vat=rates.get(code.group(1), -1.0),
        total_incl=_number(incl_text),
    )
    if abs(line.quantity * line.unit_price - line.total) > CENT:
        raise BillFormatError(f"line does not add up: {label[:80]}")
    return line


def _rows(pages: list[list[list[str]]]) -> list[list[str]]:
    """Return the rows of the page holding the bill's detail."""
    for rows in pages:
        if any(row[:1] == ["Détail de la facture"] for row in rows):
            return rows
    raise BillFormatError("no detail of the bill")


def _after(rows: list[list[str]], first: str) -> int:
    for index, row in enumerate(rows):
        if row and row[0].startswith(first):
            return index
    raise BillFormatError(f"no {first} in the bill")


def _vat_table(rows: list[list[str]]) -> list[tuple[str, float, float, float]]:
    """Return the code, rate, base and VAT of each row of the VAT table."""
    table = [
        (row[0], int(rate.group(1)) / 100, _number(row[2]), _number(row[3]))
        for row in rows[_after(rows, "Code") :]
        if len(row) == 4 and row[0].isdigit() and (rate := _RATE.fullmatch(row[1]))
    ]
    if not table:
        raise BillFormatError("no VAT rate in the bill")
    return table


def _readings(rows: list[list[str]]) -> tuple[list[Reading], int, int]:
    """Read the readings, the days and the volume the bill settles."""
    first = _after(rows, "Votre consommation") + 1
    last = _after(rows, "Nombre de jours de la période")
    readings: list[Reading] = []
    for row in rows[first:last]:
        if row[0] == "Compteur":
            continue
        match = _READING.fullmatch(" ".join(row))
        if match is None:
            raise BillFormatError(f"unknown reading row: {' '.join(row)[:120]}")
        readings.append(
            Reading(
                meter=match.group("meter"),
                start=_short_day(match.group("start")).isoformat(),
                end=_short_day(match.group("end")).isoformat(),
                days=int(match.group("days")),
                first=_integer(match.group("first")),
                last=_integer(match.group("last")),
                how=match.group("how"),
                volume=_integer(match.group("volume")),
            )
        )
    totals = rows[last]
    if len(totals) != 4 or not readings:
        raise BillFormatError("no days or volume to bill")
    return readings, _integer(totals[1]), _integer(totals[3])


def _next_advance(rows: list[list[str]]) -> dict[str, Any]:
    found: dict[str, Any] = {
        "next_advance": None,
        "advance_frequency": None,
        "advance_count": None,
        "next_advance_month": None,
    }
    for row in rows:
        if row[0].startswith("Montant TVAC des prochains acomptes") and len(row) > 1:
            found["next_advance"] = _number(row[1])
        elif row[0].startswith("Fréquence") and len(row) > 1:
            found["advance_frequency"] = row[1]
        elif row[0].startswith("Nombre d'acomptes prévus") and len(row) > 1:
            found["advance_count"] = _integer(row[1])
        elif row[0].startswith("Mois du prochain acompte") and len(row) > 1:
            month = month_of(row[1])
            found["next_advance_month"] = month.isoformat()[:7] if month else None
    return found


def _next_reading(pages: list[list[list[str]]]) -> str | None:
    # It shares a row with the delivery address, which comes first.
    for rows in pages:
        for row in rows:
            for cell in row:
                if cell.startswith("Prochain relevé"):
                    month = month_of(cell)
                    return month.isoformat()[:7] if month else None
    return None


def _header(rows: list[list[str]]) -> tuple[str, str, str, str]:
    """Return the kind of bill, the connection, the meter and the number."""
    index = _after(rows, "Client n°")
    values = rows[index + 1] if index + 1 < len(rows) else []
    if len(values) != 5:
        raise BillFormatError("no references in the bill")
    kind = next((row[0] for row in rows[:index] if row[0].startswith("Facture")), "")
    return kind, values[1].replace("/", ""), values[2], values[3] + "|" + values[4]


def _check(lines: list[BillLine], subtotals: dict[str, tuple[float, float]]) -> None:
    for section, (excl, incl) in subtotals.items():
        own = [line for line in lines if line.section == section]
        if abs(sum(line.total for line in own) - excl) > CENT:
            raise BillFormatError(
                f"the {section} lines do not add up to their subtotal"
            )
        if abs(sum(line.total_incl for line in own) - incl) > MILLI * max(1, len(own)):
            raise BillFormatError(f"the {section} lines with VAT do not add up")
    for line in lines:
        if line.vat < 0:
            raise BillFormatError(f"line with an unknown VAT code: {line.label[:80]}")
        if abs(line.total * (1 + line.vat) - line.total_incl) > MILLI:
            raise BillFormatError(f"line VAT does not add up: {line.label[:80]}")
    if set(subtotals) != {line.section for line in lines}:
        raise BillFormatError("a block of lines has no subtotal")


def _check_volume(lines: list[BillLine], volume: int) -> None:
    """Each block billing the volume has to bill all of it, no more."""
    for prefix in ("distribution_tier", "sanitation_tier", "social_fund"):
        billed = sum(line.quantity for line in lines if line.kind.startswith(prefix))
        if billed != volume:
            raise BillFormatError(
                f"{prefix.removesuffix('_tier')} bills {billed:g} m³ of {volume}"
            )


def parse_bill(pages: list[list[list[str]]]) -> YearlyBill:
    """Read a yearly bill from the rows of its pages."""
    rows = _rows(pages)
    kind, connection, meter, reference = _header(rows)
    number, _, issued_text = reference.partition("|")
    readings, days, volume = _readings(rows)
    table = _vat_table(rows)
    rates = {code: rate for code, rate, _, _ in table}

    lines: list[BillLine] = []
    subtotals: dict[str, tuple[float, float]] = {}
    section = ""
    first = _after(rows, "Détail de la facture") + 1
    last = _after(rows, "Coût pour la période")
    for row in rows[first:last]:
        if row[0] == "Période":
            continue
        if row[0] == "§" and len(row) == 2:
            section = next((key for word, key in SECTIONS if word in row[1]), "")
            if not section:
                raise BillFormatError(f"unknown block in the bill: {row[1][:80]}")
            continue
        if row[0].startswith("Sous-total") and len(row) == 3:
            subtotals[section] = (_number(row[1]), _number(row[2]))
            continue
        if not section or len(row) < 7:
            raise BillFormatError(f"unknown row in the bill: {' '.join(row)[:120]}")
        lines.append(_line(section, row, rates))
    _check(lines, subtotals)
    _check_volume(lines, volume)

    cost_row = rows[last]
    if len(cost_row) != 3:
        raise BillFormatError("no cost for the period")
    cost, cost_incl = _number(cost_row[1]), _number(cost_row[2])
    if abs(sum(excl for excl, _ in subtotals.values()) - cost) > CENT:
        raise BillFormatError("the blocks do not add up to the cost of the period")
    # inBW prints the cost with VAT as the total with VAT less the advances,
    # each advance rounded to the cent without VAT and the total's VAT once:
    # it is off the lines with their VAT by a cent with VAT per rounding.
    exact = sum(line.total * (1 + line.vat) for line in lines)
    slack = CENT * (1 + max(rates.values())) * (MAX_ADVANCES + 1)
    if abs(exact - cost_incl) > slack:
        raise BillFormatError("the cost with VAT is not the lines with their VAT")

    advances_excl = advances = 0.0
    total_excl = total_incl = None
    for row in rows[last + 1 :]:
        if row[0].startswith("- acompte") and len(row) >= 3:
            advances_excl, advances = _number(row[1]), _number(row[-1])
        elif row[0].startswith("TOTAL FACTURE") and len(row) == 3:
            total_excl, total_incl = _number(row[1]), _number(row[2])
    if total_excl is None or total_incl is None:
        raise BillFormatError("no total in the bill")
    if abs(cost + advances_excl - total_excl) > CENT:
        raise BillFormatError("the total is not the cost less the advances")
    if abs(total_incl - advances - cost_incl) > CENT:
        raise BillFormatError("the cost with VAT is not the total plus the advances")
    # The VAT table taxes what is left once the advances are taken off.
    if abs(sum(base for _, _, base, _ in table) - total_excl) > CENT or any(
        abs(base * rate - vat) > CENT for _, rate, base, vat in table
    ):
        raise BillFormatError("the VAT table does not tax the total")
    if abs(total_excl + sum(vat for _, _, _, vat in table) - total_incl) > CENT:
        raise BillFormatError("the total with VAT is not the total plus its VAT")
    if sum(reading.volume for reading in readings) != volume:
        raise BillFormatError("the readings do not add up to the volume billed")
    for reading in readings:
        if reading.last - reading.first != reading.volume:
            raise BillFormatError("a reading pair does not give its volume")
        span = date.fromisoformat(reading.end) - date.fromisoformat(reading.start)
        if span.days != reading.days:
            raise BillFormatError("a reading pair does not give its days")

    start = min(reading.start for reading in readings)
    end = max(reading.end for reading in readings)
    if (date.fromisoformat(end) - date.fromisoformat(start)).days != days:
        raise BillFormatError("the days billed are not those between the readings")
    return YearlyBill(
        number=number,
        kind=kind,
        issued=_short_day(issued_text).isoformat(),
        meter=meter,
        connection=connection,
        start=start,
        end=end,
        days=days,
        volume=volume,
        readings=tuple(readings),
        lines=tuple(lines),
        cost=cost,
        cost_incl=cost_incl,
        advances=advances,
        total_incl=total_incl,
        next_reading_month=_next_reading(pages),
        **_next_advance(rows),
    )
