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

"""The advance needed until the next reading."""

from dataclasses import replace
from datetime import date

import pytest

from custom_components.inbw_water.advance import (
    Rates,
    bill_rates,
    estimate,
    fee_days,
    next_reading,
    period_cost,
)
from custom_components.inbw_water.bill import YearlyBill, parse_bill
from custom_components.inbw_water.bill_pdf import pdf_rows
from custom_components.inbw_water.portal import Advances

from .bill_pdf import yearly_bill

ADVANCES = Advances(
    frequency="Trimestriel",
    amount=251.6,
    next_date=date(2027, 2, 23),
    invoiced=0.0,
    remaining=3,
)


def _bill() -> YearlyBill:
    return parse_bill(pdf_rows(yearly_bill()))


def test_rates_are_the_newest_the_bill_printed() -> None:
    """The tier 2 CVD and CVA, and the 2026 fund rather than 2025's."""
    assert bill_rates(_bill()) == Rates(
        cvd=2.6, cva=2.748, fse=0.0339, vat=0.06, source="bill"
    )


def test_rates_of_a_bill_without_a_second_tier() -> None:
    """Without tier 2 lines, the CVD and CVA come from tier 1 and the fees."""
    bill = _bill()
    lines = tuple(line for line in bill.lines if not line.kind.endswith("_tier2"))
    rates = bill_rates(replace(bill, lines=lines))
    assert rates is not None
    assert rates.cvd == pytest.approx(2.6, abs=1e-4)
    assert rates.cva == pytest.approx(2.748, abs=1e-4)
    assert rates.fse == 0.0339


def test_fees_cover_the_days_of_their_year() -> None:
    """From the first of the reading's month, 366 days across a 29 February."""
    assert fee_days(date(2026, 11, 18)) == 365
    assert fee_days(date(2027, 11, 18)) == 366
    assert fee_days(date(2028, 2, 29)) == 366
    assert fee_days(date(2028, 3, 2)) == 365
    rates = Rates(cvd=2.6, cva=2.748, fse=0.0339, vat=0.06, source="bill")
    extra = period_cost(100, 365, rates, 366) - period_cost(100, 365, rates)
    assert extra == pytest.approx((20 * 2.6 + 30 * 2.748) / 365 * 1.06)


def test_next_reading_is_the_day_of_the_last_in_the_month_named() -> None:
    """November 2027, on the 18th as the last reading was."""
    assert next_reading(_bill()) == date(2027, 11, 18)


@pytest.mark.parametrize("month", ["9999-11", "2030-11", "2026-10"])
def test_a_next_reading_month_out_of_reach_is_a_year_on(month: str) -> None:
    """A month past two years, or not after the last reading, is not used."""
    bill = replace(_bill(), next_reading_month=month)
    assert next_reading(bill) == date(2027, 11, 18)
    rates = bill_rates(bill)
    assert rates is not None
    assert estimate(bill, ADVANCES, rates, None, date(2026, 12, 1)).needed


def test_a_year_like_the_last_costs_what_the_last_did() -> None:
    """The last year's volume over a year, at its rates, is about its bill."""
    rates = bill_rates(_bill())
    assert rates is not None
    assert period_cost(174 * 365 / 363, 365, rates) == pytest.approx(1011.9, abs=0.1)


def test_without_a_meter_the_last_pace_runs_the_whole_period() -> None:
    """The bill is shared over the three advances left, none invoiced yet."""
    bill = _bill()
    rates = bill_rates(bill)
    assert rates is not None
    found = estimate(bill, ADVANCES, rates, None, date(2026, 11, 28))
    assert found.volume_so_far is None
    assert found.volume == pytest.approx(174 / 363 * 365, abs=0.1)
    # The next bill bills its fees from 1 November 2027, across 29 February.
    assert found.expected_bill == round(
        period_cost(174 / 363 * 365, 365, rates, 366), 2
    )
    assert found.needed == pytest.approx(found.expected_bill / 3, abs=0.01)
    assert found.even_share == pytest.approx(found.expected_bill / 4, abs=0.01)
    assert found.expected_regularisation == pytest.approx(
        found.expected_bill - 3 * 251.6, abs=0.01
    )


def test_a_meter_counts_what_was_used_so_far() -> None:
    """Twice the pace so far shows in the volume and the advance."""
    bill = _bill()
    rates = bill_rates(bill)
    assert rates is not None
    today = date(2027, 5, 18)
    elapsed = (today - date(2026, 11, 18)).days
    pace = 174 / 363
    meter = 1162 + 2 * pace * elapsed
    found = estimate(bill, ADVANCES, rates, meter, today)
    assert found.volume_so_far == pytest.approx(2 * pace * elapsed, abs=0.01)
    assert found.volume == pytest.approx(pace * (365 + elapsed), abs=0.1)


@pytest.mark.parametrize("meter", [1000.0, 9999.0])
def test_a_meter_not_reading_like_the_bill_is_passed_over(meter: float) -> None:
    """Below the last index, or far past any pace, is not the meter billed."""
    bill = _bill()
    rates = bill_rates(bill)
    assert rates is not None
    assert (
        estimate(bill, ADVANCES, rates, meter, date(2026, 12, 1)).volume_so_far is None
    )


def test_advances_invoiced_are_taken_off() -> None:
    """What was paid already is not asked again."""
    bill = _bill()
    rates = bill_rates(bill)
    assert rates is not None
    paid = Advances("Trimestriel", 251.6, None, invoiced=503.2, remaining=1)
    found = estimate(bill, paid, rates, None, date(2027, 6, 1))
    assert found.needed == pytest.approx(found.expected_bill - 503.2, abs=0.01)


def test_no_advance_left_gives_none() -> None:
    """With no advance before the reading there is nothing to set."""
    bill = _bill()
    rates = bill_rates(bill)
    assert rates is not None
    none_left = Advances("Trimestriel", 251.6, None, invoiced=754.8, remaining=0)
    found = estimate(bill, none_left, rates, None, date(2027, 9, 1))
    assert found.needed is None
    assert found.expected_regularisation == pytest.approx(
        found.expected_bill - 754.8, abs=0.01
    )
