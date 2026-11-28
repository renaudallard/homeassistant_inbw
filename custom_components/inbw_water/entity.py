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

"""The device and base entity of a connection."""

from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import ConnectionState, InbwCoordinator


def device_key(entry_id: str, number: str) -> str:
    """Return the device identifier of a connection of an entry."""
    return f"{entry_id}_{number}"


class InbwEntity(CoordinatorEntity[InbwCoordinator]):
    """An entity of one connection, named after its meter."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: InbwCoordinator, connection: str, key: str) -> None:
        """Attach the entity to the connection's device."""
        super().__init__(coordinator)
        self._connection = connection
        found = coordinator.connections[connection]
        self._attr_translation_key = key
        # Of the entry, as the device is: two logins can reach one connection.
        device = device_key(coordinator.config_entry.entry_id, found.number)
        self._attr_unique_id = f"{device}_{key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, device)},
            name=f"inBW {found.meter}",
            manufacturer="inBW",
            model="Water connection",
            entry_type=DeviceEntryType.SERVICE,
        )

    @property
    def state_data(self) -> ConnectionState:
        """Return what is known of the connection."""
        return self.coordinator.data[self._connection]
