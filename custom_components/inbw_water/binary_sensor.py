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

"""Binary sensors of a connection: the bill check and the reading request."""

from collections.abc import Mapping
from typing import Any, override

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import InbwConfigEntry, InbwCoordinator
from .entity import InbwEntity

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: InbwConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the binary sensors of every connection."""
    coordinator = entry.runtime_data
    async_add_entities(
        entity
        for connection in coordinator.connections
        for entity in (
            BillDisagrees(coordinator, connection),
            ReadingRequested(coordinator, connection),
        )
    )


class BillDisagrees(InbwEntity, BinarySensorEntity):
    """On when the last yearly bill disagrees with the price entry."""

    _attr_device_class = BinarySensorDeviceClass.PROBLEM

    def __init__(self, coordinator: InbwCoordinator, connection: str) -> None:
        """Attach to the connection."""
        super().__init__(coordinator, connection, "bill_disagrees")

    @property
    @override
    def is_on(self) -> bool | None:
        """Return whether the bill disagrees, None while it cannot be told."""
        check = self.state_data.check
        return check.disagrees if check is not None else None

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any]:
        """Return the lines off and the figures held to the threshold."""
        state = self.state_data
        check = state.check
        if check is None:
            return {"last_error": state.check_error}
        return {
            "lines_off": check.lines_off,
            "lines_off_eur": check.lines_off_eur,
            "difference": check.difference,
            "threshold": check.threshold,
            "unchecked_lines": check.unchecked,
            "last_error": None,
        }


class ReadingRequested(InbwEntity, BinarySensorEntity):
    """On while the portal asks for a meter reading."""

    def __init__(self, coordinator: InbwCoordinator, connection: str) -> None:
        """Attach to the connection."""
        super().__init__(coordinator, connection, "reading_requested")

    @property
    @override
    def is_on(self) -> bool | None:
        """Return whether a reading is asked for."""
        reading = self.state_data.reading
        return reading.requested if reading is not None else None

    @property
    @override
    def extra_state_attributes(self) -> Mapping[str, Any]:
        """Return the last reading billed."""
        state = self.state_data
        reading = state.reading
        return {
            "last_index": reading.last_index if reading else None,
            "last_reading": reading.last_date.isoformat()
            if reading and reading.last_date
            else None,
            "last_error": state.reading_error,
        }
