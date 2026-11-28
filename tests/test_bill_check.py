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

"""Holding a bill against what be_water_prices prices it at."""

import math
from typing import Any

import pytest

from custom_components.inbw_water.bill import YearlyBill, parse_bill
from custom_components.inbw_water.bill_check import BillCheckError, check_bill
from custom_components.inbw_water.bill_pdf import pdf_rows

from .bill_pdf import yearly_bill


def _bill(**changes: Any) -> YearlyBill:
    return parse_bill(pdf_rows(yearly_bill(**changes)))


def period(
    start: str, end: str, *, stand_in: bool = False, **rates: float
) -> dict[str, Any]:
    """Return a period of a bill_cost answer, on the 2026 card unless told."""
    card = {"cvd_eur_per_m3": 2.6, "cva_eur_per_m3": 2.748, "fse_eur_per_m3": 0.0339}
    card.update(rates)
    return {
        "start": start,
        "end": end,
        "stand_in": stand_in,
        "valid_from": "2026-01-01",
        "vat_rate": 0.06,
        "fixed": 0.0,
        "volumetric": 0.0,
        **card,
    }


def answer(
    periods: list[dict[str, Any]], volumetric: float, **extra: Any
) -> dict[str, Any]:
    """Return a bill_cost answer whose volume costs ``volumetric``."""
    periods[-1]["volumetric"] = volumetric
    return {
        "region": "wallonia",
        "periods": periods,
        "months_on_stand_in_card": [],
        **extra,
    }


# What be_water_prices bills 174 m³ over 363 days at on the 2026 card:
# 30 * 363/365 m³ at half the CVD and the fund, the rest at all three.
VOLUMETRIC = round(
    (30 * 363 / 365 * (1.3 + 0.0339) + (174 - 30 * 363 / 365) * (2.6 + 2.748 + 0.0339))
    * 1.06,
    2,
)


def test_a_bill_on_the_card_agrees() -> None:
    """Every line at the card's rates, the total off by the tier rounding only."""
    bill = _bill()
    found = check_bill(
        bill,
        answer(
            [
                period("2025-11-20", "2025-12-31", stand_in=True),
                period("2026-01-01", "2026-11-17"),
            ],
            VOLUMETRIC,
            months_on_stand_in_card=["2025-11", "2025-12"],
        ),
    )
    # The 2025 fund is in force on days only a stand-in card prices: not judged.
    assert found.unchecked == ["Contribution fonds social de l'eau au tarif 2025"]
    assert found.lines_off == []
    # The fees are the bill's own 365 days on the card in force on 1 November.
    fees = round((52 + 82.44) * 1.06, 2)
    assert found.expected == pytest.approx(VOLUMETRIC + fees, abs=0.01)
    assert abs(found.difference) < 1.0
    assert found.threshold == 10.06
    assert found.stand_in_months == ["2025-11", "2025-12"]
    assert not found.disagrees


def year(**rates: float) -> list[dict[str, Any]]:
    """Return the bill's days: 2025 standing in on the 2026 card, then that card."""
    days = [
        period("2025-11-20", "2025-12-31", stand_in=True),
        period("2026-01-01", "2026-11-17"),
    ]
    for found in days:
        found.update(rates)
    return days


def test_a_line_off_is_weighed() -> None:
    """A rate no card has, at a tariff a card covers, is weighed in EUR."""
    bill = _bill()
    found = check_bill(bill, answer(year(cva_eur_per_m3=2.70), VOLUMETRIC))
    off = {line["kind"]: line for line in found.lines_off}
    assert set(off) == {"sanitation_tier2", "fee_sanitation"}
    assert off["sanitation_tier2"]["eur"] == round(0.048 * 144 * 1.06, 2)
    assert off["sanitation_tier2"]["expected"] == 2.7


def test_a_tariff_from_before_the_card_year_is_judged_on_it() -> None:
    """The CVD of 1 February 2025 is still the one in force on the 2026 card."""
    bill = _bill()
    found = check_bill(bill, answer(year(cvd_eur_per_m3=2.5), VOLUMETRIC))
    off = {line["kind"] for line in found.lines_off}
    assert {"distribution_tier1", "distribution_tier2", "fee_distribution"} <= off
    assert found.lines_off_eur > found.threshold
    assert found.disagrees


def test_an_earlier_tariff_is_judged_on_its_own_card() -> None:
    """With a card of 2025 held, the 2025 fund is checked too, and agrees."""
    bill = _bill()
    periods = [
        period("2025-11-20", "2025-12-31", fse_eur_per_m3=0.0332, cva_eur_per_m3=2.615),
        period("2026-01-01", "2026-11-17"),
    ]
    found = check_bill(bill, answer(periods, VOLUMETRIC))
    assert found.unchecked == []
    assert found.lines_off == []


def test_a_difference_past_the_threshold_disagrees() -> None:
    """The total alone is enough."""
    bill = _bill()
    found = check_bill(bill, answer(year(), VOLUMETRIC - 20))
    assert found.lines_off == []
    assert found.difference > found.threshold
    assert found.disagrees


def test_a_fee_billed_past_the_days_takes_the_newest_card() -> None:
    """A fee starting after the last day priced is held to the last card."""
    bill = _bill()
    found = check_bill(
        bill,
        answer(
            [
                period("2025-11-20", "2026-06-30"),
                period("2026-07-01", "2026-10-15", cvd_eur_per_m3=3),
            ],
            VOLUMETRIC,
        ),
    )
    off = {line["kind"] for line in found.lines_off}
    assert "fee_distribution" in off


def test_a_fee_on_a_stand_in_card_is_not_judged() -> None:
    """Days priced on a card not their own judge no line, fees included."""
    bill = _bill()
    periods = [
        period("2025-11-20", "2025-12-31", fse_eur_per_m3=0.0332, cva_eur_per_m3=2.615),
        period(
            "2026-01-01",
            "2026-11-17",
            stand_in=True,
            fse_eur_per_m3=0.0332,
            cva_eur_per_m3=2.615,
        ),
    ]
    found = check_bill(bill, answer(periods, VOLUMETRIC))
    assert found.lines_off == []
    assert {"Redevance annuelle (30xCVA / 365j)"} <= set(found.unchecked)


@pytest.mark.parametrize(
    "bad",
    [
        {"region": "flanders", "periods": [period("2025-11-20", "2026-11-17")]},
        {"region": "wallonia", "periods": []},
        {"region": "wallonia", "periods": [{"start": "2025-11-20"}]},
        {
            "region": "wallonia",
            "periods": [period("2025-11-20", "2026-11-17", cvd_eur_per_m3=True)],
        },
        {
            "region": "wallonia",
            "periods": [period("2025-11-20", "2026-11-17", cva_eur_per_m3=math.nan)],
        },
        {
            "region": "wallonia",
            "periods": [period("2025-11-20", "2026-11-17")],
            "months_on_stand_in_card": 3,
        },
        {
            "region": "wallonia",
            "periods": [period("2025-11-20", "2026-11-17", cvd_eur_per_m3=10**400)],
        },
        {
            "region": "wallonia",
            "periods": [period("2025-11-20", "2026-11-17", cvd_eur_per_m3=1e308)],
        },
    ],
)
def test_an_answer_of_another_shape_is_refused(bad: dict[str, Any]) -> None:
    """Nothing is checked against an answer that cannot be read."""
    with pytest.raises(BillCheckError):
        check_bill(_bill(), bad)
