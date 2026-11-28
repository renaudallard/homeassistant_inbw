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

"""Reading yearly bills."""

from decimal import ROUND_HALF_UP, Decimal
import zlib

import pytest

from custom_components.inbw_water.bill import (
    BillFormatError,
    YearlyBill,
    _line,
    parse_bill,
)
from custom_components.inbw_water.bill_pdf import BillPdfError, pdf_rows

from .bill_pdf import advance_bill, raw_pdf, yearly_bill


def _parse(data: bytes) -> YearlyBill:
    return parse_bill(pdf_rows(data))


def test_yearly_bill_is_read_whole() -> None:
    """Every figure of the November 2026 bill comes out as printed."""
    bill = _parse(yearly_bill())
    assert (bill.number, bill.issued, bill.meter, bill.connection) == (
        "226000001",
        "2026-11-23",
        "999000111",
        "ZZ00010002",
    )
    assert (bill.start, bill.end, bill.days, bill.volume) == (
        "2025-11-20",
        "2026-11-18",
        363,
        174,
    )
    assert (bill.cost, bill.cost_incl, bill.advances, bill.total_incl) == (
        949.43,
        1006.39,
        -740.49,
        265.9,
    )
    assert bill.readings[0].first == 988
    assert bill.readings[0].last == 1162
    assert (bill.next_advance, bill.advance_frequency, bill.advance_count) == (
        251.6,
        "Trimestrielle",
        3,
    )
    assert (bill.next_advance_month, bill.next_reading_month) == ("2027-02", "2027-11")
    kinds = [line.kind for line in bill.lines]
    assert kinds == [
        "fee_distribution",
        "distribution_tier1",
        "distribution_tier2",
        "fee_sanitation",
        "sanitation_tier1",
        "sanitation_tier1",
        "sanitation_tier2",
        "social_fund",
        "social_fund",
    ]
    fee = bill.lines[0]
    assert (fee.start, fee.end, fee.quantity, fee.unit, fee.unit_price) == (
        "2026-11-01",
        "2027-10-31",
        365.0,
        "day",
        0.14247,
    )
    assert bill.lines[1].tariff == "2025-02-01"
    assert bill.lines[6].tariff == "2026-01-01"
    assert bill.lines[4].tariff is None
    assert {line.vat for line in bill.lines} == {0.06}


def test_bill_survives_the_store() -> None:
    """A bill rebuilt from its plain data is the same bill."""
    bill = _parse(yearly_bill())
    assert YearlyBill.from_dict(bill.as_dict()) == bill


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"374,40": "374,41", "465,40": "465,41"}, "line does not add up"),
        ({"465,40": "466,40"}, "do not add up to their subtotal"),
        ({"396,864": "396,964", "493,324": "493,424"}, "line VAT"),
        ({"396,864": "396,964"}, "with VAT do not add up"),
        ({"174": "175"}, "distribution bills"),
        ({"949,43": "949,53"}, "cost of the period"),
        ({"250,85": "250,95"}, "the total is not"),
        ({"-740,49": "-740,51"}, "the total plus the advances"),
        (
            {"1.006,39": "1.106,39", "265,90": "365,90", "15,05": "115,05"},
            "the lines with their VAT",
        ),
        ({"15,05": "15,15"}, "VAT table"),
        ({"265,90": "265,91", "1.006,39": "1.006,40"}, "the total with VAT"),
        ({"(1)": "(2)"}, "unknown VAT code"),
        ({"m³": "l"}, "unknown row"),
    ],
)
def test_a_bill_that_does_not_add_up_is_refused(
    changes: dict[str, str], message: str
) -> None:
    """One figure off anywhere refuses the whole bill."""
    with pytest.raises(BillFormatError, match=message):
        _parse(yearly_bill(**changes))


def test_an_unknown_row_refuses_the_bill() -> None:
    """A row the table does not know is not passed over."""
    extra = [[(660, "Réduction exceptionnelle"), (4950, "-10,00")]]
    with pytest.raises(BillFormatError, match="unknown row"):
        _parse(yearly_bill(add=extra))


def test_a_line_of_an_unknown_label_refuses_the_bill() -> None:
    """A well formed line billing something this does not know is not kept."""
    with pytest.raises(BillFormatError, match="unknown line"):
        _parse(
            yearly_bill(**{"Redevance annuelle (20xCVD / 365j)": "Redevance spéciale"})
        )


def test_a_reading_not_giving_its_volume_is_refused() -> None:
    """The index pair has to give the volume billed."""
    with pytest.raises(BillFormatError, match="reading pair"):
        _parse(yearly_bill(**{"988": "987"}))


def test_a_reading_not_giving_its_days_is_refused() -> None:
    """The days a reading row prints have to be those between its dates."""
    pages = pdf_rows(yearly_bill())
    for rows in pages:
        for row in rows:
            if "index transmis par indexphone" in row:
                row[row.index("363")] = "12"
    with pytest.raises(BillFormatError, match="does not give its days"):
        parse_bill(pages)


def test_days_billed_not_between_the_readings_are_refused() -> None:
    """The period's days have to be those from the first reading to the last."""
    pages = pdf_rows(yearly_bill())
    for rows in pages:
        for row in rows:
            if row[0].startswith("Nombre de jours"):
                row[1] = "364"
    with pytest.raises(BillFormatError, match="days billed"):
        parse_bill(pages)


def test_an_advance_invoice_is_not_a_yearly_bill() -> None:
    """An advance has no detail table to read."""
    with pytest.raises(BillFormatError, match="no detail"):
        _parse(advance_bill())


@pytest.mark.parametrize(
    "data", [b"not a pdf", b"%PDF-1.4\n" + b"0" * (5 * 1024 * 1024)]
)
def test_what_is_not_a_bill_pdf_is_refused(data: bytes) -> None:
    """Anything but a bill sized PDF is refused before pypdf reads it."""
    with pytest.raises(BillPdfError):
        pdf_rows(data)


def test_a_damaged_pdf_is_refused() -> None:
    """Pypdf failing on a file comes out as one error."""
    with pytest.raises(BillPdfError):
        pdf_rows(
            b"%PDF-1.4\n1 0 obj << /Type /Catalog >> endobj\ntrailer << >>\n%%EOF\n"
        )


def test_lines_set_by_leading_are_rows_of_their_own() -> None:
    """T* and the quote operators move down a line before showing."""
    content = b"BT 0 0 Td 300 TL (one) Tj T* (two) Tj (three) ' 0 0 (four) \" ET"
    assert pdf_rows(raw_pdf(content)) == [[["four"], ["three"], ["two"], ["one"]]]


def test_a_form_drawn_again_is_read_once() -> None:
    """Drawing one form many times does not multiply the work."""
    form = b"BT 0 0 Td (cell) Tj ET"
    content = b" ".join([b"/F1 Do"] * 500)
    assert pdf_rows(raw_pdf(content, {"F1": form})) == [[["cell"]]]


def test_text_past_the_cap_is_refused() -> None:
    """Strings shown one after another cannot grow without end."""
    content = b"BT " + b" ".join([b"(" + b"x" * 1000 + b") Tj"] * 300) + b" ET"
    with pytest.raises(BillPdfError, match="too much text"):
        pdf_rows(raw_pdf(content))


def test_a_stream_unpacking_past_the_cap_is_refused() -> None:
    """A small file of a large stream is refused before the stream is parsed."""
    # A comment: no operation, no text, only bytes to unpack and tokenize.
    body = zlib.compress(b"%" + b"x" * 3_000_000)
    data = raw_pdf(b"").replace(
        b"<< /Length 0 >>\nstream\n\nendstream",
        b"<< /Length %d /Filter /FlateDecode >>\nstream\n%s\nendstream"
        % (len(body), body),
    )
    assert len(data) < 10_000
    with pytest.raises(BillPdfError, match="too much text"):
        pdf_rows(data)


@pytest.mark.parametrize("stream_filter", [b"/Foo", b"/JBIG2Decode"])
def test_a_stream_pypdf_cannot_decode_is_refused(stream_filter: bytes) -> None:
    """A filter pypdf does not know, or cannot use, is a refusal, not a crash."""
    data = raw_pdf(b"BT (x) Tj ET").replace(
        b"<< /Length 12 >>", b"<< /Length 12 /Filter %s >>" % stream_filter
    )
    with pytest.raises(BillPdfError):
        pdf_rows(data)


def test_a_reference_in_a_stream_is_refused() -> None:
    """A token out of place, which pypdf asserts on, is a refusal too."""
    with pytest.raises(BillPdfError):
        pdf_rows(raw_pdf(b"BT 1 0 R Tj ET"))


@pytest.mark.parametrize(
    ("quantity", "price", "total"),
    [
        ("150", "0,03390", "5,08"),
        ("150", "0,03390", "5,09"),
        ("365", "0,14300", "52,20"),
    ],
)
def test_a_line_on_a_half_cent_rounds_either_way(
    quantity: str, price: str, total: str
) -> None:
    """Whichever way the bill rounds a half cent, the line adds up."""
    cells = ["Contribution fonds social", quantity, "m³", price, total, "(1)", "0,000"]
    assert _line("other", cells, {"1": 0.06}).total == float(total.replace(",", "."))


def test_a_bill_cut_after_its_headings_is_refused() -> None:
    """A page ending on the row naming the references holds none."""
    with pytest.raises(BillFormatError, match="no references"):
        parse_bill([[["Détail de la facture"], ["Client n°"]]])


FUND = "Contribution fonds social"


@pytest.mark.parametrize(
    "cells",
    [
        [FUND, "1" + ".000" * 110, "m³", "0,03390", "5,09", "(1)", "0"],
        # Infinity times no m³ is NaN, which no comparison would refuse.
        [FUND, "0", "m³", "9" + ".999" * 110, "0,00", "(1)", "0"],
        [FUND, "\u0661\u0665\u0660", "m³", "0,03390", "5,09", "(1)", "0"],
    ],
)
def test_numbers_too_long_or_not_ascii_are_refused(cells: list[str]) -> None:
    """A number no bill prints is a refusal, never an overflow or infinity."""
    with pytest.raises(BillFormatError):
        _line("other", cells, {"1": 0.06})


def test_a_tariff_of_year_zero_in_other_digits_is_no_tariff() -> None:
    """Digits of another script are not read as a year 0."""
    cells = ["Contribution fonds social au tarif \u0660\u0660\u0660\u0660"]
    cells += ["150", "m³", "0,03390", "5,09", "(1)", "0,000"]
    assert _line("other", cells, {"1": 0.06}).tariff is None


def test_a_tariff_of_year_zero_is_no_tariff() -> None:
    """A year 0000 is read as no tariff rather than raising."""
    cells = ["Contribution fonds social au tarif 0000", "150", "m³"]
    cells += ["0,03390", "5,09", "(1)", "0,000"]
    assert _line("other", cells, {"1": 0.06}).tariff is None


def _money(value: Decimal) -> str:
    return f"{value:.2f}".replace(".", ",")


def test_a_bill_of_few_lines_and_many_advances_is_read() -> None:
    """The cost with VAT carries a rounding per advance, not per line.

    20 m³ over the year, all in the first tier, paid by five advances of
    20,04: the advances round to 18,91 each without VAT, which moves the
    cost with VAT by more than half a cent per line of a five line bill.
    """
    cent = Decimal("0.01")
    cost, advance, count = Decimal("161.10"), Decimal("20.04"), 5
    advances_excl = -count * (advance / Decimal("1.06")).quantize(cent, ROUND_HALF_UP)
    total_excl = cost + advances_excl
    vat = (total_excl * Decimal("0.06")).quantize(cent, ROUND_HALF_UP)
    changes = {
        "1.162": "1.008",
        "174": "20",
        "30": "20",
        "39,00": "26,00",
        "41,340": "27,560",
        "465,40": "78,00",
        "493,324": "82,680",
        "478,15": "82,44",
        "506,839": "87,386",
        "5,88": "0,66",
        "6,233": "0,700",
        "949,43": _money(cost),
        "1.006,39": _money(total_excl + vat + count * advance),
        "-698,58": _money(advances_excl),
        "-740,49": _money(-count * advance),
        "250,85": _money(total_excl),
        "15,05": _money(vat),
        "265,90": _money(total_excl + vat),
    }
    drop = [
        "CVD - tranche 2 au tarif du 01.02.2025",
        "10",
        "CVA - tranche 2 au tarif 2026",
        "Contribution fonds social de l'eau au tarif 2026",
    ]
    bill = _parse(yearly_bill(drop=drop, **changes))
    assert (len(bill.lines), bill.volume, bill.cost) == (5, 20, 161.1)
