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

"""Build bills laid out the way inBW's are, with made up references.

The real bills carry the customer's name, address and numbers, so none is
kept here. These set every cell with its own text matrix, the y axis
flipped, inside a form XObject drawn by the page, as inBW's do.
"""

from typing import Any

ROW = 234.0

# The rows of the detail page of a yearly bill, cut from inBW's layout of
# November 2026: (x, text) cells per row.
DETAIL: list[list[tuple[float, str]]] = [
    [(5400, "Page 3 / 4")],
    [(3000, "Facture annuelle")],
    [
        (860, "Client n°"),
        (2000, "Raccordement n°"),
        (3200, "Compteur n°"),
        (4400, "Facture n°"),
        (5340, "Date"),
    ],
    [
        (890, "100000"),
        (2080, "ZZ/0001/0002"),
        (3250, "999000111"),
        (4430, "226000001"),
        (5270, "23/11/26"),
    ],
    [(600, "Votre consommation")],
    [
        (660, "Compteur"),
        (1410, "Période"),
        (2160, "Jours"),
        (2710, "Index"),
        (3230, "Type index"),
        (5000, "Consommation (m³)"),
    ],
    [
        (660, "999000111"),
        (1230, "20/"),
        (1260, "11"),
        (1290, "/25"),
        (1520, "ð"),
        (1590, "18/"),
        (1620, "11"),
        (1650, "/26"),
        (2160, "363"),
        (2400, "988"),
        (2750, "ð"),
        (2820, "1.162"),
        (3230, "index transmis par indexphone"),
        (5570, "174"),
    ],
    [
        (600, "Nombre de jours de la période :"),
        (2160, "363"),
        (4000, "Consommation à facturer :"),
        (5570, "174"),
    ],
    [(610, "Détail de la facture")],
    [
        (3420, "Période"),
        (4100, "Quantité"),
        (4600, "Prix"),
        (5000, "HTVA"),
        (5400, "Code"),
        (5700, "TVAC"),
    ],
    [(610, "§"), (690, "Coût vérité Distribution (CVD)")],
    [
        (660, "Redevance annuelle (20xCVD / 365j)"),
        (3350, "01/11/26"),
        (3550, "au"),
        (3700, "31/10/27"),
        (4130, "365"),
        (4280, "j"),
        (4510, "0,14247"),
        (4950, "52,00"),
        (5300, "(1)"),
        (5700, "55,120"),
    ],
    [
        (660, "Consommation :"),
        (1700, "CVD - tranche 1 au tarif du 01.02.2025"),
        (4170, "30"),
        (4280, "m³"),
        (4510, "1,30000"),
        (4950, "39,00"),
        (5300, "(1)"),
        (5700, "41,340"),
    ],
    [
        (1700, "CVD - tranche 2 au tarif du 01.02.2025"),
        (4130, "144"),
        (4280, "m³"),
        (4510, "2,60000"),
        (4950, "374,40"),
        (5300, "(1)"),
        (5700, "396,864"),
    ],
    [(3600, "Sous-total CVD :"), (4940, "465,40"), (5700, "493,324")],
    [(610, "§"), (690, "Coût vérité Assainissement (CVA)")],
    [
        (660, "Redevance annuelle (30xCVA / 365j)"),
        (3350, "01/11/26"),
        (3550, "au"),
        (3700, "31/10/27"),
        (4130, "365"),
        (4280, "j"),
        (4510, "0,22586"),
        (4950, "82,44"),
        (5300, "(1)"),
        (5700, "87,386"),
    ],
    [
        (660, "Consommation :"),
        (1700, "CVA - tranche 1 - non soumise"),
        (4170, "20"),
        (4280, "m³"),
        (4510, "0,00000"),
        (4950, "0,00"),
        (5300, "(1)"),
        (5700, "0,000"),
    ],
    [
        (1700, "CVA - tranche 1 - non soumise"),
        (4170, "10"),
        (4280, "m³"),
        (4510, "0,00000"),
        (4950, "0,00"),
        (5300, "(1)"),
        (5700, "0,000"),
    ],
    [
        (1700, "CVA - tranche 2 au tarif 2026"),
        (4130, "144"),
        (4280, "m³"),
        (4510, "2,74800"),
        (4950, "395,71"),
        (5300, "(1)"),
        (5700, "419,453"),
    ],
    [(3600, "Sous-total CVA :"), (4940, "478,15"), (5700, "506,839")],
    [(610, "§"), (690, "Autres composantes du prix de l'eau")],
    [
        (660, "Contribution fonds social de l'eau au tarif 2025"),
        (4170, "20"),
        (4280, "m³"),
        (4510, "0,03320"),
        (4950, "0,66"),
        (5300, "(1)"),
        (5700, "0,700"),
    ],
    [
        (660, "Contribution fonds social de l'eau au tarif 2026"),
        (4130, "154"),
        (4280, "m³"),
        (4510, "0,03390"),
        (4950, "5,22"),
        (5300, "(1)"),
        (5700, "5,533"),
    ],
    [(3520, "Sous-total Autres :"), (5020, "5,88"), (5700, "6,233")],
    [(2920, "Coût pour la période"), (4940, "949,43"), (5700, "1.006,39")],
    [(740, "Code"), (1010, "Taux"), (1390, "Base"), (1940, "TVA")],
    [
        (2920, "- acompte(s) déjà facturé(s)"),
        (4900, "-698,58"),
        (5220, "(1)"),
        (5700, "-740,49"),
    ],
    [(740, "1"), (1010, "06 %"), (1390, "250,85"), (1940, "15,05")],
    [(680, "Totaux"), (1390, "250,85"), (1940, "15,05")],
    [(2920, "TOTAL FACTURE (€)"), (4910, "250,85"), (5700, "265,90")],
    [(560, "Vos prochaines factures intermédiaires")],
    [
        (620, "Montant TVAC des prochains acomptes (EUR):"),
        (3010, "251,60"),
        (4370, "Période du prochain relevé"),
    ],
    [(620, "Fréquence :"), (2840, "Trimestrielle"), (4660, "Novembre")],
    [(620, "Nombre d'acomptes prévus :"), (3190, "3")],
    [(620, "Mois du prochain acompte :"), (2850, "février 2027")],
]

FIRST_PAGE: list[list[tuple[float, str]]] = [
    [(5400, "Page 1 / 4")],
    [(3000, "Facture annuelle")],
    [(600, "Rue Inventée"), (1500, ", 1"), (4000, "Prochain relevé : novembre 2027")],
]


def _escape(text: str) -> bytes:
    raw = text.encode("latin-1", "replace")
    return raw.replace(b"\\", b"\\\\").replace(b"(", b"\\(").replace(b")", b"\\)")


def _stream(rows: list[list[tuple[float, str]]], top: float = 1000.0) -> bytes:
    """Return a content stream setting each cell with its own text matrix."""
    parts = [b"BT /F1 900 Tf"]
    for index, row in enumerate(rows):
        y = top + index * ROW
        for x, text in row:
            parts.append(b"1 0 0 -1 %d %d Tm (%s) Tj" % (int(x), int(y), _escape(text)))
    parts.append(b"ET")
    return b"\n".join(parts)


def make_pdf(pages: list[list[list[tuple[float, str]]]]) -> bytes:
    """Return a PDF whose pages each draw their rows from a form XObject."""
    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    font = add(
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>"
    )
    page_ids: list[int] = []
    pages_id = len(objects) + 1 + 3 * len(pages)
    for rows in pages:
        content = _stream(rows)
        form = add(
            b"<< /Type /XObject /Subtype /Form /BBox [0 0 59500 84100] "
            b"/Resources << /Font << /F1 %d 0 R >> >> /Length %d >>\nstream\n%s\nendstream"
            % (font, len(content), content)
        )
        draw = b"q 0.01 0 0 0.01 0 0 cm /Xf1 Do Q"
        page_content = add(
            b"<< /Length %d >>\nstream\n%s\nendstream" % (len(draw), draw)
        )
        page_ids.append(
            add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 595 841] "
                b"/Resources << /XObject << /Xf1 %d 0 R >> >> /Contents %d 0 R >>"
                % (pages_id, form, page_content)
            )
        )
    kids = b" ".join(b"%d 0 R" % number for number in page_ids)
    assert (
        add(b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(page_ids)))
        == pages_id
    )
    catalog = add(b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id)

    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        catalog,
        xref,
    )
    return bytes(out)


def raw_pdf(content: bytes, forms: dict[str, bytes] | None = None) -> bytes:
    """Return a one page PDF drawing ``content``, with forms it may draw."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>", b""]
    names = []
    for name, body in (forms or {}).items():
        objects.append(
            b"<< /Type /XObject /Subtype /Form /BBox [0 0 1000 1000] /Length %d >>"
            b"\nstream\n%s\nendstream" % (len(body), body)
        )
        names.append(b"/%s %d 0 R" % (name.encode(), len(objects)))
    objects.append(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(content), content))
    contents = len(objects)
    objects.append(
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 841] "
        b"/Resources << /XObject << %s >> >> /Contents %d 0 R >>"
        % (b" ".join(names), contents)
    )
    objects[1] = b"<< /Type /Pages /Kids [%d 0 R] /Count 1 >>" % len(objects)
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (number, body)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
    for offset in offsets:
        out += b"%010d 00000 n \n" % offset
    out += b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % (
        len(objects) + 1,
        xref,
    )
    return bytes(out)


def yearly_bill(**changes: Any) -> bytes:
    """Return the November 2026 yearly bill, some cells changed.

    ``changes`` maps an original cell text to its replacement on the detail
    page; ``drop`` names cells whose row goes, ``add`` appends rows to the
    detail table before its first subtotal.
    """
    drop: set[str] = set(changes.pop("drop", ()))
    add: list[list[tuple[float, str]]] = list(changes.pop("add", ()))
    rows: list[list[tuple[float, str]]] = []
    for row in DETAIL:
        if any(text in drop for _, text in row):
            continue
        if add and row[0][1] == "Sous-total CVD :":
            rows.extend(add)
        rows.append([(x, changes.get(text, text)) for x, text in row])
    return make_pdf([FIRST_PAGE, [[(5400, "Page 2 / 4")]], rows])


def advance_bill() -> bytes:
    """Return an advance invoice, which has no detail table."""
    return make_pdf(
        [
            [
                [(3000, "Facture intermédiaire")],
                [
                    (600, "Acompte Trimestriel n° 2 du 25/02/26 au 24/05/26"),
                    (4900, "246,83"),
                ],
            ]
        ]
    )
