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

"""Sensors of a connection: the last yearly bill, its check and the advances."""

from collections.abc import Callable, Mapping
from dataclasses import asdict, dataclass
from typing import Any, override

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import CONF_PRICE_ENTRY
from .coordinator import ConnectionState, InbwConfigEntry, InbwCoordinator
from .entity import InbwEntity

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class InbwSensorDescription(SensorEntityDescription):
    """A sensor, what it shows and what it tells about it."""

    value: Callable[[ConnectionState], float | None]
    attributes: Callable[[ConnectionState, InbwCoordinator], dict[str, Any]]


def _bill_attributes(state: ConnectionState, _: InbwCoordinator) -> dict[str, Any]:
    bill = state.bill
    if bill is None:
        return {"last_error": state.bill_error}
    return {
        "kind": bill.kind,
        "issued": bill.issued,
        "period_start": bill.start,
        "period_end": bill.end,
        "days": bill.days,
        "volume": bill.volume,
        "advances": bill.advances,
        "balance": bill.total_incl,
        "next_reading_month": bill.next_reading_month,
        "readings": [asdict(reading) for reading in bill.readings],
        "lines": [asdict(line) for line in bill.lines],
        "last_error": state.bill_error,
    }


def _difference_attributes(
    state: ConnectionState, coordinator: InbwCoordinator
) -> dict[str, Any]:
    check = state.check
    entry = coordinator.options(state.connection.id).get(CONF_PRICE_ENTRY)
    if check is None:
        return {"price_entry": entry, "last_error": state.check_error}
    return {
        "expected": check.expected,
        "price_entry": entry,
        "months_on_stand_in_card": check.stand_in_months,
        "unchecked_lines": check.unchecked,
        "last_error": None,
    }


def _advance_attributes(state: ConnectionState, _: InbwCoordinator) -> dict[str, Any]:
    advances = state.advances
    if advances is None:
        return {"last_error": state.advances_error}
    return {
        "frequency": advances.frequency,
        "next_date": advances.next_date.isoformat() if advances.next_date else None,
        "invoiced": advances.invoiced,
        "remaining": advances.remaining,
        "last_error": state.advances_error,
    }


def _needed_attributes(state: ConnectionState, _: InbwCoordinator) -> dict[str, Any]:
    found = state.advance
    if found is None:
        return {"last_error": state.advance_error}
    return {
        "period_start": found.period_start.isoformat(),
        "period_end": found.period_end.isoformat(),
        "volume": found.volume,
        "volume_so_far": found.volume_so_far,
        "expected_bill": found.expected_bill,
        "invoiced": found.invoiced,
        "remaining": found.remaining,
        "current_advance": found.current,
        "expected_regularisation": found.expected_regularisation,
        "even_share": found.even_share,
        "rates_from": found.rates.source,
        "last_error": state.advance_error,
    }


def _money(**kwargs: Any) -> dict[str, Any]:
    return {
        "device_class": SensorDeviceClass.MONETARY,
        "native_unit_of_measurement": "EUR",
        "suggested_display_precision": 2,
        **kwargs,
    }


SENSORS: tuple[InbwSensorDescription, ...] = (
    InbwSensorDescription(
        key="last_yearly_bill",
        translation_key="last_yearly_bill",
        value=lambda state: state.bill.cost_incl if state.bill else None,
        attributes=_bill_attributes,
        **_money(),
    ),
    InbwSensorDescription(
        key="bill_difference",
        translation_key="bill_difference",
        value=lambda state: state.check.difference if state.check else None,
        attributes=_difference_attributes,
        **_money(),
    ),
    InbwSensorDescription(
        key="current_advance",
        translation_key="current_advance",
        value=lambda state: state.advances.amount if state.advances else None,
        attributes=_advance_attributes,
        **_money(),
    ),
    InbwSensorDescription(
        key="advance_needed",
        translation_key="advance_needed",
        value=lambda state: state.advance.needed if state.advance else None,
        attributes=_needed_attributes,
        **_money(),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: InbwConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of every connection."""
    coordinator = entry.runtime_data
    async_add_entities(
        InbwSensor(coordinator, connection, description)
        for connection in coordinator.connections
        for description in SENSORS
    )


class InbwSensor(InbwEntity, SensorEntity):
    """A figure of one connection."""

    entity_description: InbwSensorDescription
    # Long lists, which have no place in the history of every day.
    _unrecorded_attributes = frozenset({"lines", "readings"})

    def __init__(
        self,
        coordinator: InbwCoordinator,
        connection: str,
        description: InbwSensorDescription,
    ) -> None:
        """Set the sensor up from its description."""
        super().__init__(coordinator, connection, description.key)
        self.entity_description = description

    @property
    @override
    def native_value(self) -> float | None:
        """Return the figure."""
        return self.entity_description.value(self.state_data)

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any]:
        """Return what the figure rests on."""
        return self.entity_description.attributes(self.state_data, self.coordinator)
