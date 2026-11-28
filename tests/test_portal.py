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

"""Reading the portal's pages, cut down to what is read, references made up."""

from datetime import date
import time

import pytest

from custom_components.inbw_water import portal

CONNECTIONS = """
<div class="delivery-points">
 <div class="delivery-point">
  <h2>Rue Inventée 1<br>1400 NIVELLES</h2>
  <div class="data-list">
   <div class="data-list__element"><span class="data-list__label">N° de compteur :</span>
    <span class="data-list__data">999000111</span></div>
   <div class="data-list__element"><span class="data-list__label">N° de raccordement :</span>
    <span class="data-list__data">ZZ00010002</span></div>
  </div>
  <a href="/client/mes_factures/4242" class="icon">Factures</a>
  <a href="/client/consommation/4242">Consommation</a>
 </div>
</div>
"""

INVOICES = """
<table id="invoices"><thead><tr><th>Date facture</th></tr></thead><tbody>
<tr><td data-sort="202611231900">23/11/2026</td><td>Facture annuelle</td>
<td>1.265,90&nbsp;€</td><td>0,00&nbsp;€</td><td>13/12/2026</td><td>226000001</td><td>Payée</td>
<td><a href="/client/mes_factures/226000001/pdf"><svg><path d="M1"/></svg></a></td></tr>
<tr><td>27/05/2026</td><td>Facture intermédiaire</td><td>246,83 €</td><td>246,83 €</td>
<td>16/06/2026</td><td>226000002</td><td>Ouverte</td><td></td></tr>
</tbody></table>
"""

ADVANCES = """
<div class="data-list">
<div class="data-list__element"><span class="data-list__label">Fréquence des acomptes :</span>
<span class="data-list__data">Trimestriel</span></div>
<div class="data-list__element"><span class="data-list__label">Montant de l’acompte (TVAC) :</span>
<span class="data-list__data">251.6 €</span></div>
<div class="data-list__element"><span class="data-list__label">Date du prochain acompte :</span>
<span class="data-list__data">23/02/2027</span></div>
<div class="data-list__element"><span class="data-list__label">Somme des acomptes déjà facturés (TVAC) :</span>
<span class="data-list__data">0 €</span></div>
<div class="data-list__element"><span class="data-list__label">Nombre d'acomptes restant à facturer :</span>
<span class="data-list__data">3</span></div>
</div>
"""


def reading_page(waiting: bool) -> str:
    """Return an index page, asking for a reading or not."""
    flag = "true" if waiting else "false"
    return f"""
<script type="module">const INDXLASTFAC = Number("1162"),
    IS_WAITING_INDEX = {flag};</script>
<div class="data-list"><div class="data-list__element">
<span class="data-list__label">Dernier index facturé :</span>
<span class="data-list__data">1162 m³ <span class="fw-normal">(daté du 18 novembre 2026)</span></span>
</div></div>
<form name="index_reading" method="post">
<input type="text" id="index_reading_date" name="index_reading[date]" />
<input type="text" name="index_reading[new_index]" />
<input type="text" name="index_reading[new_index_part2]" />
<select name="index_reading[subject]"><option value="s1" selected="selected">Relevé</option></select>
<textarea name="index_reading[comment]"></textarea>
<input type="hidden" name="index_reading[seqrac]" value="4242" />
<button type="submit" name="index_reading[submit]">Envoyer</button>
<input type="hidden" name="index_reading[_token]" value="tok" />
</form>
"""


def test_connections() -> None:
    """Each delivery point gives its portal id, number and meter."""
    assert portal.connections(CONNECTIONS) == [
        portal.Connection(id="4242", number="ZZ00010002", meter="999000111")
    ]


def test_connections_page_of_another_shape_is_refused() -> None:
    """A page without delivery points is not an empty account."""
    with pytest.raises(portal.PortalFormatError):
        portal.connections("<html><body>Maintenance</body></html>")


def test_invoices() -> None:
    """Rows give their kind, amounts with thousands and the PDF link."""
    found = portal.invoices(INVOICES)
    assert [(i.number, i.kind, i.amount, i.open_amount, i.pdf) for i in found] == [
        (
            "226000001",
            "Facture annuelle",
            1265.9,
            0.0,
            "/client/mes_factures/226000001/pdf",
        ),
        ("226000002", "Facture intermédiaire", 246.83, 246.83, None),
    ]
    assert found[0].issued == date(2026, 11, 23)
    assert found[0].due == date(2026, 12, 13)


def test_invoice_list_missing_is_refused() -> None:
    """No table is a page of another shape, not an empty list."""
    with pytest.raises(portal.PortalFormatError):
        portal.invoices("<p>nothing</p>")


def test_advances() -> None:
    """The advances page reads its point decimal amount."""
    assert portal.advances(ADVANCES) == portal.Advances(
        frequency="Trimestriel",
        amount=251.6,
        next_date=date(2027, 2, 23),
        invoiced=0.0,
        remaining=3,
    )


@pytest.mark.parametrize("text", ["1234567890,00 €", "1.234.567.890,12", "12.34567"])
def test_amounts_past_their_bounds_are_refused(text: str) -> None:
    """A number longer than any amount is refused rather than cut down."""
    with pytest.raises(portal.PortalFormatError):
        portal.amount(text)


def test_an_index_past_its_bound_is_not_cut_down() -> None:
    """An index longer than a meter shows is no index, not its last digits."""
    page = reading_page(True).replace("1162 m³", "1234567890 m³")
    assert portal.reading_form(page).last_index is None


@pytest.mark.parametrize("count", ["1" + "0" * 400, "\u0663", "-1"])
def test_advances_left_of_no_plausible_count_are_refused(count: str) -> None:
    """A count no page prints is a page of another shape, not a huge number."""
    page = ADVANCES.replace(
        '<span class="data-list__data">3</span>',
        f'<span class="data-list__data">{count}</span>',
    )
    with pytest.raises(portal.PortalFormatError):
        portal.advances(page)


@pytest.mark.parametrize("waiting", [True, False])
def test_reading_form(waiting: bool) -> None:
    """The page's own flag says whether a reading is asked for."""
    form = portal.reading_form(reading_page(waiting))
    assert form.requested is waiting
    assert (form.last_index, form.last_date) == (1162, date(2026, 11, 18))
    assert dict(form.fields) == {
        "index_reading[date]": "",
        "index_reading[new_index]": "",
        "index_reading[new_index_part2]": "",
        "index_reading[subject]": "s1",
        "index_reading[comment]": "",
        "index_reading[seqrac]": "4242",
        "index_reading[submit]": "",
        "index_reading[_token]": "tok",
    }


def test_reading_form_without_its_flag_is_refused() -> None:
    """Without the page's flag nothing can say a reading is asked for."""
    with pytest.raises(portal.PortalFormatError):
        portal.reading_form(reading_page(True).replace("IS_WAITING_INDEX", "OTHER"))


def test_login_pages() -> None:
    """The sign in form is told apart from other pages."""
    login = (
        '<form><input name="_password"><input name="_csrf_token" value="abc"></form>'
    )
    assert portal.is_login_page(login)
    assert portal.csrf_token(login) == "abc"
    assert not portal.is_login_page(INVOICES)


@pytest.mark.parametrize(
    ("text", "value"),
    [("1.006,39 €", 1006.39), ("251.6 €", 251.6), ("-740,49", -740.49), ("0 €", 0.0)],
)
def test_amounts(text: str, value: float) -> None:
    """Amounts read with a decimal comma or point."""
    assert portal.amount(text) == value


def test_form_errors() -> None:
    """Errors a posted form comes back with are read out."""
    page = '<div class="invalid-feedback">Index trop bas</div><div class="alert-danger"> </div>'
    assert portal.form_errors(page) == ["Index trop bas"]


def test_months() -> None:
    """A month written out is its first day; a year 0000 is no month."""
    assert portal.month_of("Prochain relevé : novembre 2027") == date(2027, 11, 1)
    assert portal.month_of("février 0000") is None
    assert portal.month_of("brumaire 2027") is None
    assert portal.month_of("février \u0660\u0660\u0660\u0660") is None


def test_a_month_is_looked_for_in_linear_time() -> None:
    """A long run of letters is read once, not from each of its letters."""
    started = time.perf_counter()
    assert portal.month_of("a" * 50_000) is None
    assert portal.month_of("a" * 50_000 + " 2027") is None
    assert portal.month_of("a" * 50_000 + " novembre 2027") == date(2027, 11, 1)
    # A quadratic search takes over ten seconds on that many.
    assert time.perf_counter() - started < 2
