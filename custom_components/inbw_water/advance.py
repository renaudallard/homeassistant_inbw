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

"""What each advance left should be, for the next yearly bill to settle near 0.

The next yearly bill settles the period from the last reading to the next
one, the month the last bill names for it, and bills the yearly fees of
the year after it ahead, as every yearly bill does. Its cost is worked out
the way inBW bills:

* **The volume.** What the meter in Home Assistant shows above the last
  reading billed, when one is set and reads plausibly, plus the last
  period's daily volume over the days left. Without one, the last period's
  daily volume over the whole period.
* **The price.** The rates of the card the price entry prices yesterday on,
  when one is set, else the newest rates the last bill printed: the first tier,
  pro rata of 30 m³ a year, at half the CVD and the social fund, the rest
  at the CVD, the CVA and the social fund, and 20 x CVD and 30 x CVA of
  yearly fees, all with VAT.

What the advances invoiced since the last bill already paid is taken off,
and the rest shared over the advances left before the reading. inBW sets
its own advance otherwise: the year's cost shared over the advances and
the yearly bill, which it counts as one more payment, so that bill asks
for about one advance. What is left shared that way is given too, as
``even_share``.
"""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

from .bill import YearlyBill
from .bill_check import Card
from .portal import Advances

# A meter showing more than this many times the last period's pace above
# the last reading, plus some room, is not the meter billed.
PLAUSIBLE_PACE = 3.0
PLAUSIBLE_ROOM_M3 = 50.0
# The longest a period between two readings is taken to run.
MAX_PERIOD_DAYS = 731


@dataclass(frozen=True, slots=True)
class Rates:
    """What a m³ and a year of fees cost, before VAT."""

    cvd: float
    cva: float
    fse: float
    vat: float
    source: str  # price_entry or bill


@dataclass(frozen=True, slots=True)
class AdvanceEstimate:
    """The advance needed, and what it rests on."""

    needed: float | None
    period_start: date
    period_end: date
    volume: float
    volume_so_far: float | None
    expected_bill: float
    invoiced: float
    remaining: int
    current: float
    expected_regularisation: float
    even_share: float
    rates: Rates


def bill_rates(bill: YearlyBill) -> Rates | None:
    """Return the newest rates a bill printed, None if it lacks one.

    A bill of little water has no second tier: its CVD is then twice the
    first tier's, and either rate can be read back from the yearly fees.
    """

    def newest(kind: str, times: float = 1.0) -> float | None:
        lines = [line for line in bill.lines if line.kind == kind]
        if not lines:
            return None
        return max(lines, key=lambda line: line.tariff or "").unit_price * times

    cvd = next(
        (
            rate
            for rate in (
                newest("distribution_tier2"),
                newest("distribution_tier1", 2.0),
                newest("fee_distribution", 365 / 20),
            )
            if rate is not None
        ),
        None,
    )
    cva = newest("sanitation_tier2")
    if cva is None:
        cva = newest("fee_sanitation", 365 / 30)
    fse = newest("social_fund")
    if cvd is None or cva is None or fse is None or not bill.lines:
        return None
    return Rates(cvd=cvd, cva=cva, fse=fse, vat=bill.lines[0].vat, source="bill")


def card_rates(card: Card) -> Rates:
    """Return the rates of a card of the price entry."""
    return Rates(
        cvd=card.cvd, cva=card.cva, fse=card.fse, vat=card.vat, source="price_entry"
    )


def next_reading(bill: YearlyBill) -> date:
    """Return the day the next reading is expected.

    The bill names the month; the day is the one of the last reading,
    within that month. Without a month, or with one not within two years
    after the last reading, a year after the last reading.
    """
    last = date.fromisoformat(bill.end)
    if bill.next_reading_month:
        year, month = (int(part) for part in bill.next_reading_month.split("-"))
        day = min(last.day, calendar.monthrange(year, month)[1])
        candidate = date(year, month, day)
        if last < candidate <= last + timedelta(days=MAX_PERIOD_DAYS):
            return candidate
    return last + timedelta(days=365)


def fee_days(reading: date) -> int:
    """Return the days of fees a yearly bill read on that day bills ahead.

    They run from the first of the month of the reading for a year: 366
    days when that year holds a 29 February.
    """
    start = reading.replace(day=1)
    return (start.replace(year=start.year + 1) - start).days


def most_used(bill: YearlyBill, elapsed: int) -> float:
    """Return the most m³ the meter can plausibly show above the last index.

    A meter past it reads in another unit, or is not the meter billed.
    """
    daily = bill.volume / bill.days if bill.days > 0 else 0.0
    return daily * elapsed * PLAUSIBLE_PACE + PLAUSIBLE_ROOM_M3


def period_cost(volume: float, days: int, rates: Rates, fees: int = 365) -> float:
    """Return what a yearly bill for that volume over those days costs.

    ``fees`` is the days of yearly fees it bills, at a 365th of a year each.
    """
    tier1 = min(volume, 30 * days / 365)
    tier3 = max(0.0, volume - 5000 * days / 365)
    tier2 = volume - tier1 - tier3
    excl = (
        (20 * rates.cvd + 30 * rates.cva) * fees / 365
        + tier1 * (0.5 * rates.cvd + rates.fse)
        + tier2 * (rates.cvd + rates.cva + rates.fse)
        + tier3 * (0.9 * rates.cvd + rates.cva + rates.fse)
    )
    return excl * (1 + rates.vat)


def estimate(
    bill: YearlyBill,
    advances: Advances,
    rates: Rates,
    meter_m3: float | None,
    today: date,
) -> AdvanceEstimate:
    """Work out the advance needed until the next reading."""
    start = date.fromisoformat(bill.end)
    end = next_reading(bill)
    days = (end - start).days
    daily = bill.volume / bill.days if bill.days > 0 else 0.0
    elapsed = min(days, max(0, (today - start).days))
    last_index = bill.readings[-1].last
    so_far: float | None = None
    if meter_m3 is not None:
        above = meter_m3 - last_index
        if 0 <= above <= most_used(bill, elapsed):
            so_far = above
    if so_far is None:
        volume = daily * days
    else:
        volume = so_far + daily * (days - elapsed)
    cost = period_cost(volume, days, rates, fee_days(end))
    due = cost - advances.invoiced
    needed = max(0.0, due) / advances.remaining if advances.remaining > 0 else None
    return AdvanceEstimate(
        needed=round(needed, 2) if needed is not None else None,
        period_start=start,
        period_end=end,
        volume=round(volume, 1),
        volume_so_far=round(so_far, 3) if so_far is not None else None,
        expected_bill=round(cost, 2),
        invoiced=advances.invoiced,
        remaining=advances.remaining,
        current=advances.amount,
        expected_regularisation=round(due - advances.amount * advances.remaining, 2),
        even_share=round(max(0.0, due) / (advances.remaining + 1), 2),
        rates=rates,
    )
