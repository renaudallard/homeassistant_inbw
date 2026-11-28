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

"""Config flow of the inBW water integration.

An entry is a login of the portal, and covers every connection it lists.
What is set per connection, the meter sensor and the price entry, is in
the options.
"""

from collections.abc import Mapping
import logging
from typing import Any, override

from aiohttp import ClientSession
import voluptuous as vol

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.config_entries import (
    SOURCE_RECONFIGURE,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, selector
from homeassistant.helpers.aiohttp_client import async_create_clientsession

from .api import InbwAuthError, InbwClient, InbwConnectionError, InbwSignInError
from .const import (
    CONF_CONNECTIONS,
    CONF_METER,
    CONF_PRICE_ENTRY,
    DOMAIN,
    PRICE_DOMAIN,
    PRICE_UTILITY,
)
from .portal import Connection

_LOGGER = logging.getLogger(__name__)

CONF_CONNECTION = "connection"

CREDENTIALS_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_EMAIL): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.EMAIL)
        ),
        vol.Required(CONF_PASSWORD): selector.TextSelector(
            selector.TextSelectorConfig(type=selector.TextSelectorType.PASSWORD)
        ),
    }
)


def login_id(email: str) -> str:
    """Return the unique id of the entry of a login."""
    return email.strip().lower()


def login_title(email: str) -> str:
    """Return the entry title of a login, without the address in it.

    Home Assistant writes entry titles into its own log lines, the ones
    users paste into bug reports, so only enough is kept to tell two
    logins apart.
    """

    def mask(part: str) -> str:
        return f"{part[:1]}•••"

    mailbox, _, domain = email.strip().partition("@")
    name, dot, top = domain.rpartition(".")
    if not domain:
        return mask(mailbox)
    if not dot:
        return f"{mask(mailbox)}@{mask(domain)}"
    return f"{mask(mailbox)}@{mask(name)}.{top}"


def _known_numbers(hass: HomeAssistant, entry: ConfigEntry) -> set[str]:
    """Return the connection numbers an entry has devices for."""
    prefix = f"{entry.entry_id}_"
    return {
        key.removeprefix(prefix)
        for device in dr.async_entries_for_config_entry(
            dr.async_get(hass), entry.entry_id
        )
        for domain, key in device.identifiers
        if domain == DOMAIN and key.startswith(prefix)
    }


async def _async_try(
    hass: HomeAssistant, email: str, password: str
) -> tuple[list[Connection] | None, str | None]:
    """Sign in once on a session of its own; return the connections or an error."""
    session: ClientSession = async_create_clientsession(hass, auto_cleanup=False)
    client = InbwClient(session, email, password)
    try:
        await client.async_login()
        return await client.async_connections(), None
    except InbwAuthError as err:
        _LOGGER.debug("Sign in failed: %s", err)
        # Only a refusal is the password; anything else is the portal's.
        return None, "invalid_auth" if client.refused else "sign_in_failed"
    except InbwSignInError as err:
        # The portal answered, neither with the account nor with a refusal.
        _LOGGER.debug("Sign in not completed: %s", err)
        return None, "sign_in_failed"
    except InbwConnectionError as err:
        _LOGGER.debug("Portal unreachable: %s", err)
        return None, "cannot_connect"
    finally:
        session.detach()


class InbwConfigFlow(ConfigFlow, domain=DOMAIN):
    """Sign in to the portal."""

    VERSION = 1

    @override
    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the credentials and check them."""
        errors: dict[str, str] = {}
        reconfigure = self.source == SOURCE_RECONFIGURE
        if user_input is not None:
            # Sent to the portal as stored: a space typed around it would be
            # taken as a wrong login.
            user_input = {**user_input, CONF_EMAIL: user_input[CONF_EMAIL].strip()}
            await self.async_set_unique_id(login_id(user_input[CONF_EMAIL]))
            if not reconfigure:
                self._abort_if_unique_id_configured()
            connections, error = await _async_try(
                self.hass, user_input[CONF_EMAIL], user_input[CONF_PASSWORD]
            )
            if error is not None:
                errors["base"] = error
            elif not connections:
                errors["base"] = "no_connections"
            elif reconfigure and not _known_numbers(
                self.hass, self._get_reconfigure_entry()
            ) <= {connection.number for connection in connections}:
                # Another account's login would take away the devices.
                errors["base"] = "other_connections"
            elif reconfigure:
                entry = self._get_reconfigure_entry()
                if self.unique_id != entry.unique_id:
                    other = self.hass.config_entries.async_entry_for_domain_unique_id(
                        DOMAIN, self.unique_id or ""
                    )
                    if other is not None:
                        return self.async_abort(reason="login_in_use")
                    return self._async_finish(
                        entry,
                        unique_id=self.unique_id,
                        data=user_input,
                        title=login_title(user_input[CONF_EMAIL]),
                    )
                return self._async_finish(entry, data=user_input)
            else:
                return self.async_create_entry(
                    title=login_title(user_input[CONF_EMAIL]), data=user_input
                )
        suggested = None
        if user_input is not None:
            suggested = {CONF_EMAIL: user_input[CONF_EMAIL]}
        elif reconfigure:
            suggested = {CONF_EMAIL: self._get_reconfigure_entry().data[CONF_EMAIL]}
        return self.async_show_form(
            step_id="reconfigure" if reconfigure else "user",
            data_schema=self.add_suggested_values_to_schema(
                CREDENTIALS_SCHEMA, suggested
            ),
            errors=errors,
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Change the credentials of the login."""
        return await self.async_step_user(user_input)

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Handle a password the portal no longer accepts."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the password again and check it."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            _, error = await _async_try(
                self.hass, entry.data[CONF_EMAIL], user_input[CONF_PASSWORD]
            )
            if error is None:
                return self._async_finish(
                    entry, data={**entry.data, CONF_PASSWORD: user_input[CONF_PASSWORD]}
                )
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PASSWORD): selector.TextSelector(
                        selector.TextSelectorConfig(
                            type=selector.TextSelectorType.PASSWORD
                        )
                    )
                }
            ),
            errors=errors,
        )

    def _async_finish(self, entry: ConfigEntry, **changes: Any) -> ConfigFlowResult:
        """Store the change and get the entry running on it.

        A loaded entry reloads itself from its update listener. One that
        failed to set up has none, and is reloaded from here; so is one
        given the credentials it already had, whose client keeps the
        refusal of them until it is set up again.
        """
        if not entry.update_listeners:
            return self.async_update_reload_and_abort(entry, **changes)
        same = dict(changes.get("data", entry.data)) == dict(entry.data)
        self.hass.config_entries.async_update_entry(entry, **changes)
        if same:
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_update_and_abort(entry)

    @staticmethod
    @callback
    @override
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the flow setting up each connection."""
        return InbwOptionsFlow()


def _default_price_entry(hass: HomeAssistant) -> str | None:
    """Return the only be_water_prices entry for inBW, if there is one."""
    found = [
        entry.entry_id
        for entry in hass.config_entries.async_entries(PRICE_DOMAIN)
        if entry.data.get("utility") == PRICE_UTILITY
    ]
    return found[0] if len(found) == 1 else None


class InbwOptionsFlow(OptionsFlow):
    """Set the meter sensor and the price entry of a connection."""

    def __init__(self) -> None:
        """Start with no connection picked."""
        self._connection: str | None = None

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Pick the connection, when the login has more than one."""
        if self.config_entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="entry_not_loaded")
        connections = self.config_entry.runtime_data.connections
        if len(connections) == 1:
            self._connection = next(iter(connections))
            return await self.async_step_connection()
        if user_input is not None:
            self._connection = user_input[CONF_CONNECTION]
            return await self.async_step_connection()
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_CONNECTION): selector.SelectSelector(
                        selector.SelectSelectorConfig(
                            options=[
                                selector.SelectOptionDict(
                                    value=key, label=f"{found.number} ({found.meter})"
                                )
                                for key, found in connections.items()
                            ]
                        )
                    )
                }
            ),
        )

    async def async_step_connection(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Set the meter sensor and the price entry."""
        if (
            self.config_entry.state is not ConfigEntryState.LOADED
            or self._connection is None
        ):
            return self.async_abort(reason="entry_not_loaded")
        stored = dict(self.config_entry.options.get(CONF_CONNECTIONS, {}))
        if user_input is not None:
            stored[self._connection] = {
                key: user_input[key]
                for key in (CONF_METER, CONF_PRICE_ENTRY)
                if user_input.get(key)
            }
            return self.async_create_entry(
                data={**self.config_entry.options, CONF_CONNECTIONS: stored}
            )
        current = dict(stored.get(self._connection, {}))
        # Suggested only the first time: a price entry cleared on purpose
        # does not come back.
        if self._connection not in stored and (
            default := _default_price_entry(self.hass)
        ):
            current[CONF_PRICE_ENTRY] = default
        found = self.config_entry.runtime_data.connections[self._connection]
        # Optional with a suggested value, not a default: a field cleared in
        # the form would otherwise come back with the default.
        schema = vol.Schema(
            {
                vol.Optional(CONF_METER): selector.EntitySelector(
                    selector.EntitySelectorConfig(
                        domain="sensor", device_class=SensorDeviceClass.WATER
                    )
                ),
                vol.Optional(CONF_PRICE_ENTRY): selector.ConfigEntrySelector(
                    selector.ConfigEntrySelectorConfig(integration=PRICE_DOMAIN)
                ),
            }
        )
        return self.async_show_form(
            step_id="connection",
            data_schema=self.add_suggested_values_to_schema(schema, current),
            description_placeholders={"meter": found.meter},
        )
