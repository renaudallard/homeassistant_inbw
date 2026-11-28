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

"""Read inBW water bills and advances, and hold the bills against be_water_prices."""

import logging

from homeassistant.const import CONF_EMAIL, CONF_PASSWORD, Platform
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_create_clientsession
from homeassistant.helpers.start import async_at_started

from .api import InbwAuthError, InbwClient, InbwConnectionError
from .const import DOMAIN
from .coordinator import InbwConfigEntry, InbwCoordinator
from .entity import device_key

_LOGGER = logging.getLogger(__name__)

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.BUTTON, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: InbwConfigEntry) -> bool:
    """Sign in, list the connections and start reading them."""
    # A session of its own: the portal's cookie has no business in the
    # session every integration shares.
    session = async_create_clientsession(hass)
    client = InbwClient(session, entry.data[CONF_EMAIL], entry.data[CONF_PASSWORD])
    try:
        await client.async_login()
        connections = await client.async_connections()
    except InbwAuthError as err:
        if client.refused:
            raise ConfigEntryAuthFailed(str(err)) from err
        raise ConfigEntryNotReady(str(err)) from err
    except InbwConnectionError as err:
        raise ConfigEntryNotReady(str(err)) from err
    if not connections:
        # An account set up with connections listing none is the portal
        # failing: taking every device away would lose their settings.
        raise ConfigEntryNotReady("the portal lists no connection")

    coordinator = InbwCoordinator(hass, entry, client, connections)
    await coordinator.async_load()
    entry.runtime_data = coordinator
    _remove_gone_connections(
        hass, entry, {connection.number for connection in connections}
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Not in the way of setup, and not before the sensors it reads have
    # had a chance to come up: the bills already read are shown meanwhile.
    @callback
    def _first_read(_hass: HomeAssistant) -> None:
        entry.async_create_background_task(
            hass, coordinator.async_refresh_now(), f"{DOMAIN} first read"
        )

    entry.async_on_unload(async_at_started(hass, _first_read))
    entry.async_on_unload(entry.add_update_listener(_async_entry_updated))
    return True


@callback
def _remove_gone_connections(
    hass: HomeAssistant, entry: InbwConfigEntry, numbers: set[str]
) -> None:
    """Take away the device of a connection the portal no longer lists."""
    registry = dr.async_get(hass)
    wanted = {device_key(entry.entry_id, number) for number in numbers}
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        if not any(
            domain == DOMAIN and key in wanted for domain, key in device.identifiers
        ):
            registry.async_remove_device(device.id)


async def _async_entry_updated(hass: HomeAssistant, entry: InbwConfigEntry) -> None:
    """Set the entry up again on new credentials or options."""
    hass.config_entries.async_schedule_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: InbwConfigEntry) -> bool:
    """Unload the platforms."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: InbwConfigEntry) -> None:
    """Drop the bills kept for the entry."""
    await InbwCoordinator.async_remove_store(hass, entry.entry_id)
