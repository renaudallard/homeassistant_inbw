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

"""Read the portal for every connection of a login, every few hours.

For each connection it lists the invoices, reads the newest yearly bill it
has not read yet, the advances and the index form, holds the bill against
the price entry set for the connection, and works out the advance needed.

A bill is downloaded once: what was read, and what was refused, is kept in
a store, so the regular reads only list the invoices again, and a day the
portal is down still shows the last bill, with the reason in last_error.
"""

from dataclasses import dataclass
from datetime import date, datetime, timedelta
import logging
import math
from typing import Any, override
from zoneinfo import ZoneInfo

from homeassistant.config_entries import ConfigEntry, ConfigEntryState
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN, UnitOfVolume
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError
from homeassistant.helpers.storage import Store
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.loader import async_get_integration
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import VolumeConverter

from .advance import AdvanceEstimate, bill_rates, card_rates, estimate, most_used
from .api import (
    InbwAuthError,
    InbwClient,
    InbwConnectionError,
    InbwReadingError,
    InbwSignInError,
)
from .bill import BillFormatError, YearlyBill, parse_bill
from .bill_check import BillCheck, BillCheckError, Card, cards, check_bill
from .bill_pdf import BillPdfError, pdf_rows
from .const import (
    CONF_CONNECTIONS,
    CONF_METER,
    CONF_PRICE_ENTRY,
    DOMAIN,
    MIN_FETCH_INTERVAL,
    PRICE_DOMAIN,
    PRICE_SERVICE,
    PRICE_UTILITY,
    STORE_VERSION,
    UPDATE_INTERVAL,
)
from .portal import Advances, Connection, Invoice, ReadingForm

_LOGGER = logging.getLogger(__name__)

# Bills downloaded in one read at most: one is all a year needs, a few
# more cover one that is refused and the first read of an account.
MAX_DOWNLOADS = 3
# How long an answer of the price entry is used before it is asked again.
CHECK_FOR = timedelta(hours=24)
# What an error kept for an attribute is cut to.
ERROR_CHARS = 300
# The portal dates readings, and be_water_prices prices days, in Belgium.
BELGIUM = ZoneInfo("Europe/Brussels")


def default_price_entry(hass: HomeAssistant) -> str | None:
    """Return the only be_water_prices entry for inBW, if there is one."""
    found = [
        entry.entry_id
        for entry in hass.config_entries.async_entries(PRICE_DOMAIN)
        if entry.data.get("utility") == PRICE_UTILITY
    ]
    return found[0] if len(found) == 1 else None


@dataclass(slots=True)
class ConnectionState:
    """What is known of one connection, and why the rest is not."""

    connection: Connection
    bill: YearlyBill | None = None
    bill_error: str | None = None
    advances: Advances | None = None
    advances_error: str | None = None
    reading: ReadingForm | None = None
    reading_error: str | None = None
    check: BillCheck | None = None
    check_error: str | None = None
    card: Card | None = None
    advance: AdvanceEstimate | None = None
    advance_error: str | None = None


type InbwConfigEntry = ConfigEntry[InbwCoordinator]


def _cut(text: str) -> str:
    return text[:ERROR_CHARS]


def _is_advance(invoice: Invoice) -> bool:
    """Tell an advance invoice, which holds no reading, from a bill."""
    return "interm" in invoice.kind.lower()


def _loads(data: Any) -> bool:
    """Tell whether a stored bill still rebuilds into one."""
    try:
        YearlyBill.from_dict(data)
    except KeyError, TypeError, ValueError:
        return False
    return True


def _read_bill(data: bytes) -> YearlyBill:
    """Read a bill from its PDF. Blocking."""
    return parse_bill(pdf_rows(data))


def meter_volume(hass: HomeAssistant, entity_id: str | None) -> float | None:
    """Return what a water meter sensor shows, in m³, or None."""
    if not entity_id:
        return None
    state = hass.states.get(entity_id)
    if state is None or state.state in (STATE_UNKNOWN, STATE_UNAVAILABLE):
        return None
    try:
        value = float(state.state)
    except ValueError:
        return None
    if not math.isfinite(value):
        return None
    unit = state.attributes.get("unit_of_measurement")
    if unit in (None, "", "m3", UnitOfVolume.CUBIC_METERS):
        return value
    if unit not in VolumeConverter.VALID_UNITS:
        return None
    return VolumeConverter.convert(value, unit, UnitOfVolume.CUBIC_METERS)


class InbwCoordinator(DataUpdateCoordinator[dict[str, ConnectionState]]):
    """Read every connection of a login."""

    config_entry: InbwConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: InbwConfigEntry,
        client: InbwClient,
        connections: list[Connection],
    ) -> None:
        """Set the coordinator up for the connections the portal lists."""
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=UPDATE_INTERVAL,
        )
        self.client = client
        self.connections = {connection.id: connection for connection in connections}
        self._store: Store[dict[str, Any]] = Store(
            hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}"
        )
        self._bills: dict[str, dict[str, dict[str, Any]]] = {}
        self._refused: dict[str, dict[str, str]] = {}
        self._version = ""
        self._answers: dict[str, tuple[tuple[str, str], datetime, dict[str, Any]]] = {}
        self._cards: dict[str, tuple[tuple[str, date], Card]] = {}
        self._last_fetch: datetime | None = None
        self._force = False

    @staticmethod
    async def async_remove_store(hass: HomeAssistant, entry_id: str) -> None:
        """Remove what was kept for an entry."""
        await Store[dict[str, Any]](
            hass, STORE_VERSION, f"{DOMAIN}.{entry_id}"
        ).async_remove()

    async def async_load(self) -> None:
        """Restore the bills read before, for the connections there still are.

        A stored bill that no longer rebuilds, kept by another version, is
        dropped, so it is read again from the portal rather than passed over.
        So are the bills another version refused: this one may read them.
        """
        self._version = str((await async_get_integration(self.hass, DOMAIN)).version)
        stored = await self._store.async_load() or {}
        bills = stored.get("bills", {})
        refused = (
            stored.get("refused", {}) if stored.get("version") == self._version else {}
        )
        self._bills = {
            key: {
                number: data
                for number, data in bills.get(key, {}).items()
                if _loads(data)
            }
            for key in self.connections
        }
        self._refused = {key: dict(refused.get(key, {})) for key in self.connections}
        self.data = {
            key: ConnectionState(connection, bill=self._newest(key))
            for key, connection in self.connections.items()
        }

    def options(self, connection: str) -> dict[str, Any]:
        """Return the options set for a connection."""
        found: dict[str, Any] = self.config_entry.options.get(CONF_CONNECTIONS, {}).get(
            connection, {}
        )
        return found

    def price_entry(self, connection: str) -> str | None:
        """Return the price entry a connection's bill is checked against.

        A connection never configured takes the only be_water_prices entry
        for inBW, as the options flow suggests it; a configured one keeps
        what was picked there, nothing included.
        """
        stored = self.config_entry.options.get(CONF_CONNECTIONS, {})
        if connection not in stored:
            return default_price_entry(self.hass)
        found: str | None = stored[connection].get(CONF_PRICE_ENTRY)
        return found

    def _newest(self, connection: str) -> YearlyBill | None:
        """Return the newest bill read of a connection."""
        bills = [
            YearlyBill.from_dict(data)
            for data in self._bills.get(connection, {}).values()
        ]
        return max(bills, key=lambda bill: (bill.end, bill.issued), default=None)

    async def _async_save(self) -> None:
        await self._store.async_save(
            {"bills": self._bills, "refused": self._refused, "version": self._version}
        )

    async def async_refresh_now(self) -> None:
        """Read the portal now, past the hold on repeated refreshes."""
        self._force = True
        await self.async_refresh()

    @override
    async def _async_update_data(self) -> dict[str, ConnectionState]:
        """Read every connection, keeping what a failed read cannot replace."""
        now = dt_util.utcnow()
        # Held only after a read that went through: a failed one is not
        # shown as recovered by a refresh asked for soon after it.
        if (
            not self._force
            and self.last_update_success
            and self._last_fetch is not None
            and now - self._last_fetch < MIN_FETCH_INTERVAL
        ):
            return self.data
        self._force = False
        self._last_fetch = now
        states: dict[str, ConnectionState] = {}
        try:
            for key, connection in self.connections.items():
                states[key] = await self._async_connection(connection)
        except InbwAuthError as err:
            # Only a refused password is for the user to change; the portal
            # failing to keep a session is tried again at the next read.
            if self.client.refused:
                raise ConfigEntryAuthFailed(str(err)) from err
            raise UpdateFailed(str(err)) from err
        finally:
            await self._async_save()
        return states

    async def _async_connection(self, connection: Connection) -> ConnectionState:
        previous = self.data.get(connection.id) if self.data else None
        state = ConnectionState(connection)
        try:
            invoices = await self.client.async_invoices(connection.id)
        except InbwConnectionError as err:
            state.bill = self._newest(connection.id)
            state.bill_error = _cut(f"invoices not read: {err}")
        else:
            state.bill_error = await self._async_bills(connection, invoices)
            state.bill = self._newest(connection.id)
        try:
            state.advances = await self.client.async_advances(connection.id)
        except InbwConnectionError as err:
            state.advances = previous.advances if previous else None
            state.advances_error = _cut(str(err))
        try:
            state.reading = await self.client.async_reading_form(connection.id)
        except InbwConnectionError as err:
            state.reading = previous.reading if previous else None
            state.reading_error = _cut(str(err))
        await self._async_check(state)
        self._estimate(state)
        return state

    async def _async_bills(
        self, connection: Connection, invoices: list[Invoice]
    ) -> str | None:
        """Read the newest bill not read yet, and say what was passed over."""
        stored = self._bills.setdefault(connection.id, {})
        refused = self._refused.setdefault(connection.id, {})
        notes: list[str] = []
        downloads = 0
        candidates = sorted(
            (
                invoice
                for invoice in invoices
                if invoice.pdf and not _is_advance(invoice)
            ),
            key=lambda invoice: invoice.issued,
            reverse=True,
        )
        for invoice in candidates:
            if invoice.number in stored:
                break
            if invoice.number in refused:
                notes.append(
                    f"bill of {invoice.issued} refused: {refused[invoice.number]}"
                )
                continue
            if downloads >= MAX_DOWNLOADS or invoice.pdf is None:
                notes.append(f"bill of {invoice.issued} not read yet")
                continue
            downloads += 1
            try:
                data = await self.client.async_pdf(invoice.pdf)
            except InbwConnectionError as err:
                notes.append(f"bill of {invoice.issued} not downloaded: {err}")
                continue
            try:
                bill = await self.hass.async_add_executor_job(_read_bill, data)
            except (BillPdfError, BillFormatError) as err:
                refused[invoice.number] = _cut(str(err))
                notes.append(f"bill of {invoice.issued} refused: {err}")
                continue
            if bill.connection != connection.number or bill.number != invoice.number:
                refused[invoice.number] = "the bill is not this connection's"
                notes.append(f"bill of {invoice.issued} refused: not this connection's")
                continue
            stored[invoice.number] = bill.as_dict()
            break
        if not stored and not notes:
            notes.append("no yearly bill yet")
        return _cut("; ".join(notes)) if notes else None

    def _price_entry(self, entry_id: str) -> ConfigEntry:
        """Return the price entry set for a connection, if it can price it."""
        entry = self.hass.config_entries.async_get_entry(entry_id)
        if entry is None or entry.domain != PRICE_DOMAIN:
            raise BillCheckError("the price entry set is gone")
        if entry.state is not ConfigEntryState.LOADED:
            raise BillCheckError("the price entry set is not loaded")
        if entry.data.get("utility") != PRICE_UTILITY:
            raise BillCheckError("the price entry set is not for inBW")
        if not self.hass.services.has_service(PRICE_DOMAIN, PRICE_SERVICE):
            raise BillCheckError("be_water_prices is too old to price a bill")
        return entry

    async def _async_bill_cost(
        self, entry_id: str, start: date, end: date, volume: float
    ) -> dict[str, Any]:
        """Ask the price entry what a volume costs over some days."""
        try:
            response = await self.hass.services.async_call(
                PRICE_DOMAIN,
                PRICE_SERVICE,
                {
                    "entry_id": entry_id,
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "volume": volume,
                },
                blocking=True,
                return_response=True,
            )
        except HomeAssistantError as err:
            raise BillCheckError(
                f"the price entry did not price the bill: {err}"
            ) from None
        if not isinstance(response, dict):
            raise BillCheckError("the price entry answered nothing")
        return dict(response)

    async def _async_answer(
        self, key: str, bill: YearlyBill, entry_id: str
    ) -> dict[str, Any]:
        """Ask the price entry what the bill's volume costs over its days."""
        now = dt_util.utcnow()
        cached = self._answers.get(key)
        if (
            cached is not None
            and cached[0] == (bill.number, entry_id)
            and now - cached[1] < CHECK_FOR
        ):
            return cached[2]
        # The bill counts its days from one reading to the next, the day of
        # the last reading being the first of the next bill.
        end = date.fromisoformat(bill.end) - timedelta(days=1)
        answer = await self._async_bill_cost(
            entry_id, date.fromisoformat(bill.start), end, float(bill.volume)
        )
        self._answers[key] = ((bill.number, entry_id), now, answer)
        return answer

    async def _async_card(self, key: str, entry_id: str) -> Card:
        """Return the card the price entry prices yesterday on, once a day.

        The next yearly bill is priced on it: the newest card the entry
        holds, or the one standing in until it holds a newer one.
        """
        day = dt_util.now(BELGIUM).date() - timedelta(days=1)
        cached = self._cards.get(key)
        if cached is not None and cached[0] == (entry_id, day):
            return cached[1]
        card = cards(await self._async_bill_cost(entry_id, day, day, 1.0))[-1]
        self._cards[key] = ((entry_id, day), card)
        return card

    async def _async_check(self, state: ConnectionState) -> None:
        bill = state.bill
        entry_id = self.price_entry(state.connection.id)
        if bill is None:
            state.check_error = "no bill to check"
            return
        if not entry_id:
            state.check_error = "no price entry set to check the bill"
            return
        try:
            self._price_entry(entry_id)
        except BillCheckError as err:
            state.check_error = _cut(str(err))
            return
        try:
            answer = await self._async_answer(state.connection.id, bill, entry_id)
            state.check = check_bill(bill, answer)
        except BillCheckError as err:
            state.check_error = _cut(str(err))
        # Whether the bill could be checked or not, the next one is priced
        # on the card in force now.
        try:
            state.card = await self._async_card(state.connection.id, entry_id)
        except BillCheckError as err:
            # The advance is then priced on the bill's own rates.
            _LOGGER.debug("No card of the price entry for the advance: %s", err)

    async def async_submit_reading(self, connection: str) -> None:
        """Send what the connection's meter sensor shows, as a reading."""
        meter = self.options(connection).get(CONF_METER)
        if not meter:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="no_meter"
            )
        volume = meter_volume(self.hass, meter)
        if volume is None or volume < 0:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="meter_unreadable"
            )
        today = dt_util.now(BELGIUM).date()
        state = self.data.get(connection) if self.data else None
        if state is not None and state.bill is not None:
            bill = state.bill
            elapsed = max(0, (today - date.fromisoformat(bill.end)).days)
            if volume - bill.readings[-1].last > most_used(bill, elapsed):
                # Litres shown without a unit, or a spike: the portal would
                # take it as the index.
                raise HomeAssistantError(
                    translation_domain=DOMAIN,
                    translation_key="meter_implausible",
                    translation_placeholders={"index": str(math.floor(volume))},
                )
        try:
            # The portal takes whole m³, the black digits of the meter.
            await self.client.async_submit_reading(
                connection, today, math.floor(volume)
            )
        except InbwReadingError as err:
            self._reauth_if_refused()
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key=f"reading_{err.reason}",
                translation_placeholders={"detail": err.detail},
            ) from None
        except InbwAuthError, InbwSignInError:
            self._reauth_if_refused()
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="sign_in_failed"
            ) from None
        except InbwConnectionError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from None
        await self.async_refresh_now()

    def _reauth_if_refused(self) -> None:
        """Ask for a new password now when a press found the old one refused."""
        if self.client.refused:
            self.config_entry.async_start_reauth(self.hass)

    def _estimate(self, state: ConnectionState) -> None:
        bill, advances = state.bill, state.advances
        if bill is None or advances is None:
            state.advance_error = "no bill" if bill is None else "advances not read"
            return
        rates = card_rates(state.card) if state.card is not None else bill_rates(bill)
        if rates is None:
            state.advance_error = "the bill has no rate to price the next one"
            return
        meter = self.options(state.connection.id).get(CONF_METER)
        state.advance = estimate(
            bill,
            advances,
            rates,
            meter_volume(self.hass, meter),
            dt_util.now(BELGIUM).date(),
        )
        if advances.remaining <= 0:
            state.advance_error = "no advance left before the reading"
