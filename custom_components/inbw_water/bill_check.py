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

"""Hold a yearly bill against what be_water_prices prices it at.

be_water_prices answers its bill_cost action with what the volume billed
costs over the bill's days, card by card, each card's rates included. Two
checks come out of it:

* **Line by line.** Each line's unit price is held against the rate the
  regional rules give it on a card in force during the bill: half the CVD
  for the first tier, the CVD above it, 90 % of it past 5000 m³, the CVA
  past the first tier and nothing in it, the social fund, and 20 x CVD and
  30 x CVA over 365 days for the yearly fees. A fee line is held to the card
  in force on its first day. Any other line is held to the cards of the
  days its tariff covers: from the day the line says it took effect, or the
  bill's first, to the day before the next tariff of the same block. A line
  whose days the price entry has no card of its own for, only one standing
  in, cannot be judged, and is listed as unchecked rather than off.
* **The total.** The volume of the bill as be_water_prices bills it, plus
  the yearly fees of the bill's own fee lines on their cards. The fees are
  taken from the lines because inBW bills them a year ahead, from the first
  of the month of the last reading for a year, 366 days when that year holds
  a 29 February, whatever days the readings cover.

A line off is weighed by its gap in unit price times its quantity, with
VAT. The bill disagrees when the lines off, or the difference in total,
come to more than 5 EUR or 1 % of the bill, whichever is more.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta
import math
from typing import Any

from .bill import BillLine, YearlyBill
from .const import DISAGREE_EUR, DISAGREE_SHARE

# The bill prints unit prices to five decimals.
PRICE_SLACK = 0.0000051
# Past any rate or cost of a household bill, in EUR.
MAX_FIGURE = 1_000_000.0


class BillCheckError(Exception):
    """The answer of the price entry cannot be held against the bill."""


@dataclass(frozen=True, slots=True)
class Card:
    """The rates of one card, before VAT, and the days it priced."""

    start: date
    end: date
    stand_in: bool
    valid_from: date | None
    cvd: float
    cva: float
    fse: float
    vat: float


@dataclass(slots=True)
class BillCheck:
    """What the check found."""

    expected: float
    difference: float
    threshold: float
    lines_off: list[dict[str, Any]] = field(default_factory=list)
    unchecked: list[str] = field(default_factory=list)
    stand_in_months: list[str] = field(default_factory=list)

    @property
    def lines_off_eur(self) -> float:
        """Return what the lines off move the bill by, with VAT."""
        return round(sum(float(line["eur"]) for line in self.lines_off), 2)

    @property
    def disagrees(self) -> bool:
        """Tell whether the bill is off by more than the threshold."""
        return (
            self.lines_off_eur > self.threshold or abs(self.difference) > self.threshold
        )


def _float(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BillCheckError("the price entry answered without a figure")
    try:
        number = float(value)
    except OverflowError:
        raise BillCheckError("the price entry answered without a figure") from None
    # A NaN fails every comparison, so a line priced on one would never be
    # off; one past any price would add up to infinity or NaN.
    if not math.isfinite(number) or abs(number) > MAX_FIGURE:
        raise BillCheckError("the price entry answered without a figure")
    return number


def cards(answer: dict[str, Any]) -> list[Card]:
    """Read the cards of a bill_cost answer."""
    if answer.get("region") != "wallonia":
        raise BillCheckError("the price entry is not priced as a Walloon utility")
    periods = answer.get("periods")
    if not isinstance(periods, list) or not periods:
        raise BillCheckError("the price entry answered without its cards")
    found: list[Card] = []
    try:
        for period in periods:
            valid_from = period.get("valid_from")
            found.append(
                Card(
                    start=date.fromisoformat(period["start"]),
                    end=date.fromisoformat(period["end"]),
                    stand_in=bool(period["stand_in"]),
                    valid_from=date.fromisoformat(valid_from) if valid_from else None,
                    cvd=_float(period["cvd_eur_per_m3"]),
                    cva=_float(period["cva_eur_per_m3"]),
                    fse=_float(period["fse_eur_per_m3"]),
                    vat=_float(period["vat_rate"]),
                )
            )
    except KeyError, TypeError, ValueError, AttributeError:
        raise BillCheckError("the price entry answered in an unknown shape") from None
    return found


def rate(kind: str, card: Card) -> float | None:
    """Return the unit price a line of that kind has on a card, before VAT."""
    return {
        "fee_distribution": 20 * card.cvd / 365,
        "fee_sanitation": 30 * card.cva / 365,
        "distribution_tier1": 0.5 * card.cvd,
        "distribution_tier2": card.cvd,
        "distribution_tier3": 0.9 * card.cvd,
        "sanitation_tier1": 0.0,
        "sanitation_tier2": card.cva,
        "sanitation_tier3": card.cva,
        "social_fund": card.fse,
    }.get(kind)


def _fee_card(line: BillLine, found: list[Card]) -> Card | None:
    """Return the card in force on the first day of a fee line.

    None when there is none, or only one standing in for that day.
    """
    if line.start is None:
        return None
    first = date.fromisoformat(line.start)
    card = next((card for card in found if card.start <= first <= card.end), None)
    if card is None and first > found[-1].end:
        # Billed ahead past the bill's days: the newest card is the one in force.
        card = found[-1]
    return card if card is not None and not card.stand_in else None


def _tariff_days(
    line: BillLine, bill: YearlyBill, found: list[Card]
) -> tuple[date, date]:
    """Return the days of the bill a line's tariff is in force on.

    A line names the day its tariff took effect, which can be long before
    the bill. It is in force from then, or the bill's first day, until the
    day before the next tariff the same block of the bill names.
    """
    first, last = found[0].start, found[-1].end
    if line.tariff is None:
        return first, last
    own = date.fromisoformat(line.tariff)
    later = sorted(
        day
        for other in bill.lines
        if other.section == line.section
        and other.tariff is not None
        and not other.kind.startswith("fee_")
        and (day := date.fromisoformat(other.tariff)) > own
    )
    end = min(later[0] - timedelta(days=1), last) if later else last
    return max(own, first), end


def _off(line: BillLine, expected: float) -> dict[str, Any]:
    return {
        "label": line.label,
        "kind": line.kind,
        "billed": line.unit_price,
        "expected": round(expected, 6),
        "quantity": line.quantity,
        "eur": round(
            abs(line.unit_price - expected) * line.quantity * (1 + line.vat), 2
        ),
    }


def check_bill(bill: YearlyBill, answer: dict[str, Any]) -> BillCheck:
    """Hold the bill against a bill_cost answer for its days and volume."""
    found = cards(answer)
    try:
        volumetric = sum(_float(period["volumetric"]) for period in answer["periods"])
    except KeyError, TypeError:
        raise BillCheckError("the price entry answered in an unknown shape") from None

    lines_off: list[dict[str, Any]] = []
    unchecked: list[str] = []
    fees = 0.0
    for line in bill.lines:
        if line.kind.startswith("fee_"):
            card = _fee_card(line, found)
            expected = rate(line.kind, card) if card is not None else None
            if card is None or expected is None:
                unchecked.append(line.label)
                fees += line.total_incl
                continue
            fees += expected * line.quantity * (1 + card.vat)
            if abs(line.unit_price - expected) > PRICE_SLACK:
                lines_off.append(_off(line, expected))
            continue
        first, last = _tariff_days(line, bill, found)
        candidates = [
            value
            for card in found
            if not card.stand_in
            and card.start <= last
            and first <= card.end
            and (value := rate(line.kind, card)) is not None
        ]
        if not candidates:
            # Only days the price entry has no card of its own for.
            unchecked.append(line.label)
            continue
        nearest = min(candidates, key=lambda value: abs(line.unit_price - value))
        if abs(line.unit_price - nearest) > PRICE_SLACK:
            lines_off.append(_off(line, nearest))

    expected = round(volumetric + fees, 2)
    stand_in = answer.get("months_on_stand_in_card") or []
    if not isinstance(stand_in, list):
        raise BillCheckError("the price entry answered in an unknown shape")
    return BillCheck(
        expected=expected,
        difference=round(bill.cost_incl - expected, 2),
        threshold=round(max(DISAGREE_EUR, DISAGREE_SHARE * bill.cost_incl), 2),
        lines_off=lines_off,
        unchecked=unchecked,
        stand_in_months=[str(month) for month in stand_in],
    )
