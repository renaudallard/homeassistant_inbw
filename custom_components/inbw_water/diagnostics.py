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

"""Diagnostics: what was read and why the rest was not, without who it is."""

from dataclasses import asdict
import re
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant

from .coordinator import ConnectionState, InbwConfigEntry

TO_REDACT = {CONF_EMAIL, CONF_PASSWORD, "meter", "number", "connection", "id"}
REDACTED = "**REDACTED**"
# What looks like a meter, invoice or connection number in a message: a
# row of a bill that was refused is quoted in it.
_REFERENCE = re.compile(r"\d{6,}|[A-Z]{2}/\d{4}/\d{4}")


def _scrub(state: ConnectionState, text: str | None) -> str | None:
    """Return a message without the references of the connection in it."""
    if text is None:
        return None
    connection = state.connection
    for secret in (connection.number, connection.meter, connection.id):
        if secret:
            text = text.replace(secret, REDACTED)
    return _REFERENCE.sub(REDACTED, text)


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: InbwConfigEntry
) -> dict[str, Any]:
    """Return what each connection shows and why."""
    coordinator = entry.runtime_data
    connections: list[dict[str, Any]] = []
    for state in (coordinator.data or {}).values():
        bill = state.bill
        connections.append(
            {
                "bill": None
                if bill is None
                else {
                    "kind": bill.kind,
                    "issued": bill.issued,
                    "period_start": bill.start,
                    "period_end": bill.end,
                    "days": bill.days,
                    "volume": bill.volume,
                    "cost_incl": bill.cost_incl,
                    "balance": bill.total_incl,
                    "lines": len(bill.lines),
                    "next_reading_month": bill.next_reading_month,
                },
                "bill_error": _scrub(state, state.bill_error),
                "advances": asdict(state.advances) if state.advances else None,
                "advances_error": _scrub(state, state.advances_error),
                "reading_requested": state.reading.requested if state.reading else None,
                "reading_error": _scrub(state, state.reading_error),
                "check": None
                if state.check is None
                else {
                    "expected": state.check.expected,
                    "difference": state.check.difference,
                    "lines_off": state.check.lines_off,
                    "unchecked": state.check.unchecked,
                    "stand_in_months": state.check.stand_in_months,
                },
                "check_error": _scrub(state, state.check_error),
                "advance_needed": state.advance.needed if state.advance else None,
                "advance_error": _scrub(state, state.advance_error),
                "options": coordinator.options(state.connection.id),
            }
        )
    return {
        "entry": async_redact_data(dict(entry.data), TO_REDACT),
        "connections": connections,
    }
