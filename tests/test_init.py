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

"""The integration in Home Assistant: flows, entities, the check and the button."""

from collections.abc import Generator
from datetime import date, timedelta
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.inbw_water.advance import Rates, period_cost
from custom_components.inbw_water.api import (
    InbwAuthError,
    InbwConnectionError,
    InbwReadingError,
    InbwSignInError,
)
from custom_components.inbw_water.const import (
    CONF_CONNECTIONS,
    CONF_METER,
    CONF_PRICE_ENTRY,
    DOMAIN,
)
from custom_components.inbw_water.coordinator import BELGIUM
from custom_components.inbw_water.diagnostics import async_get_config_entry_diagnostics
from custom_components.inbw_water.portal import (
    Advances,
    Connection,
    Invoice,
    ReadingForm,
)
from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.util import dt as dt_util

from .bill_pdf import yearly_bill

EMAIL = "someone@example.com"
CONNECTION = Connection(id="4242", number="ZZ00010002", meter="999000111")
PREFIX = "inbw_999000111"


class FakeClient:
    """Stands in for the portal client, counting what it is asked."""

    instances: list[FakeClient] = []
    login_error: Exception | None = None
    connections: list[Connection] = [CONNECTION]
    requested = False
    read_error: Exception | None = None
    submit_refused = False

    def __init__(self, session: Any, email: str, password: str) -> None:
        self.email = email
        self.password = password
        self.refused = False
        self.pdfs = 0
        self.invoice_reads = 0
        self.readings: list[tuple[str, date, int]] = []
        FakeClient.instances.append(self)

    async def async_login(self) -> None:
        if FakeClient.login_error is not None:
            if isinstance(FakeClient.login_error, InbwAuthError):
                self.refused = True
            raise FakeClient.login_error

    async def async_connections(self) -> list[Connection]:
        return list(FakeClient.connections)

    async def async_invoices(self, connection: str) -> list[Invoice]:
        self.invoice_reads += 1
        if FakeClient.read_error is not None:
            raise FakeClient.read_error
        return [
            Invoice(
                "226000001",
                date(2026, 11, 23),
                "Facture annuelle",
                265.9,
                0.0,
                None,
                "Payée",
                "/client/mes_factures/226000001/pdf",
            ),
            Invoice(
                "226000002",
                date(2026, 5, 27),
                "Facture intermédiaire",
                246.83,
                0.0,
                None,
                "Payée",
                "/client/mes_factures/226000002/pdf",
            ),
        ]

    async def async_pdf(self, path: str) -> bytes:
        self.pdfs += 1
        assert path.endswith("226000001/pdf")
        return yearly_bill()

    async def async_advances(self, connection: str) -> Advances:
        return Advances("Trimestriel", 251.6, date(2027, 2, 23), 0.0, 3)

    async def async_reading_form(self, connection: str) -> ReadingForm:
        return ReadingForm(FakeClient.requested, 1162, date(2026, 11, 18), ())

    async def async_submit_reading(
        self, connection: str, day: date, index: int
    ) -> None:
        if FakeClient.submit_refused:
            self.refused = True
            raise InbwAuthError("the portal refused the password")
        if not FakeClient.requested:
            raise InbwReadingError("not_requested")
        self.readings.append((connection, day, index))


@pytest.fixture(autouse=True)
def fake_client() -> Generator[type[FakeClient]]:
    """Use the stand-in everywhere the integration makes a client."""
    FakeClient.instances = []
    FakeClient.login_error = None
    FakeClient.connections = [CONNECTION]
    FakeClient.requested = False
    FakeClient.read_error = None
    FakeClient.submit_refused = False
    with (
        patch("custom_components.inbw_water.InbwClient", FakeClient),
        patch("custom_components.inbw_water.config_flow.InbwClient", FakeClient),
    ):
        yield FakeClient


async def _setup(
    hass: HomeAssistant, options: dict[str, Any] | None = None
) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=EMAIL,
        title="s•••@e•••.com",
        data={CONF_EMAIL: EMAIL, CONF_PASSWORD: "pw"},
        options=options or {},
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    return entry


def _price_entry(
    hass: HomeAssistant, answers: list[dict[str, Any]], fail_window: bool = False
) -> MockConfigEntry:
    """Add a loaded be_water_prices entry whose bill_cost records its calls.

    With ``fail_window`` it refuses to price any span of more than a day.
    """
    entry = MockConfigEntry(domain="be_water_prices", data={"utility": "inbw"})
    entry.add_to_hass(hass)
    entry.mock_state(hass, ConfigEntryState.LOADED)

    async def bill_cost(call: ServiceCall) -> ServiceResponse:
        answers.append(dict(call.data))
        if fail_window and call.data["start"] != call.data["end"]:
            raise HomeAssistantError("archive unreachable")
        # A day of its own is asked for the card in force: a newer one.
        cvd = 3.0 if call.data["start"] == call.data["end"] else 2.6
        return {
            "region": "wallonia",
            "months_on_stand_in_card": ["2025-11", "2025-12"],
            "periods": [
                {
                    "start": "2025-11-20",
                    "end": "2026-11-17",
                    "stand_in": False,
                    "valid_from": "2026-01-01",
                    "vat_rate": 0.06,
                    "cvd_eur_per_m3": cvd,
                    "cva_eur_per_m3": 2.748,
                    "fse_eur_per_m3": 0.0339,
                    "fixed": 133.7,
                    "volumetric": 864.62,
                }
            ],
        }

    hass.services.async_register(
        "be_water_prices",
        "bill_cost",
        bill_cost,
        supports_response=SupportsResponse.ONLY,
    )
    return entry


async def test_user_flow_creates_a_masked_entry(hass: HomeAssistant) -> None:
    """The login is titled without the address in it."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    with patch("custom_components.inbw_water.async_setup_entry", return_value=True):
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {CONF_EMAIL: f" {EMAIL} ", CONF_PASSWORD: "pw"}
        )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "s•••@e•••.com"
    assert result["result"].unique_id == EMAIL
    assert result["data"][CONF_EMAIL] == EMAIL
    assert FakeClient.instances[-1].email == EMAIL


@pytest.mark.parametrize(
    ("error", "connections", "expected"),
    [
        (InbwAuthError("no"), [CONNECTION], "invalid_auth"),
        (InbwConnectionError("down"), [CONNECTION], "cannot_connect"),
        (InbwSignInError("held"), [CONNECTION], "sign_in_failed"),
        (None, [], "no_connections"),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant,
    error: Exception | None,
    connections: list[Connection],
    expected: str,
) -> None:
    """Each failure comes back as its own error on the form."""
    FakeClient.login_error = error
    FakeClient.connections = connections
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: EMAIL, CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}


async def test_a_login_set_up_twice_is_refused(hass: HomeAssistant) -> None:
    """The same email, however written, is one login."""
    await _setup(hass)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: " Someone@Example.com ", CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reconfigure_keeps_to_the_same_connections(hass: HomeAssistant) -> None:
    """A login reaching other connections is refused; the same ones are taken."""
    entry = await _setup(hass)
    result = await entry.start_reconfigure_flow(hass)
    FakeClient.connections = [Connection(id="1", number="YY00000001", meter="1")]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: "other@example.com", CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "other_connections"}
    FakeClient.connections = [CONNECTION]
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: "other@example.com", CONF_PASSWORD: "pw2"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.unique_id == "other@example.com"
    assert entry.data[CONF_PASSWORD] == "pw2"


async def test_two_logins_of_one_connection_each_have_its_entities(
    hass: HomeAssistant,
) -> None:
    """Unique ids belong to the entry, so a second login is not left empty."""
    first = await _setup(hass)
    second = MockConfigEntry(
        domain=DOMAIN,
        unique_id="other@example.com",
        data={CONF_EMAIL: "other@example.com", CONF_PASSWORD: "pw"},
    )
    second.add_to_hass(hass)
    assert await hass.config_entries.async_setup(second.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    registry = er.async_get(hass)
    for entry in (first, second):
        assert len(er.async_entries_for_config_entry(registry, entry.entry_id)) == 7


async def test_entities_show_the_bill_and_the_advances(hass: HomeAssistant) -> None:
    """After the first read the bill, the advance and the request are shown."""
    await _setup(hass)
    bill = hass.states.get(f"sensor.{PREFIX}_last_yearly_bill")
    assert bill is not None
    assert float(bill.state) == 1006.39
    assert bill.attributes["balance"] == 265.9
    assert bill.attributes["period_end"] == "2026-11-18"
    assert len(bill.attributes["lines"]) == 9
    advance = hass.states.get(f"sensor.{PREFIX}_current_advance")
    assert advance is not None
    assert float(advance.state) == 251.6
    needed = hass.states.get(f"sensor.{PREFIX}_advance_needed")
    assert needed is not None
    assert needed.attributes["rates_from"] == "bill"
    assert float(needed.state) == pytest.approx(
        needed.attributes["expected_bill"] / 3, abs=0.01
    )
    requested = hass.states.get(f"binary_sensor.{PREFIX}_reading_requested")
    assert requested is not None
    assert requested.state == "off"
    difference = hass.states.get(f"sensor.{PREFIX}_bill_difference")
    assert difference is not None
    assert difference.state == "unknown"
    assert "no price entry" in difference.attributes["last_error"]


async def test_no_connection_listed_keeps_the_devices(hass: HomeAssistant) -> None:
    """The portal listing none on a reload retries rather than empties the entry."""
    entry = await _setup(hass)
    FakeClient.connections = []
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_RETRY
    devices = dr.async_entries_for_config_entry(dr.async_get(hass), entry.entry_id)
    assert len(devices) == 1


async def test_a_bill_is_downloaded_once(hass: HomeAssistant) -> None:
    """Later reads and a restart list the invoices only."""
    entry = await _setup(hass)
    assert FakeClient.instances[-1].pdfs == 1
    await entry.runtime_data.async_refresh_now()
    assert FakeClient.instances[-1].pdfs == 1
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert FakeClient.instances[-1].pdfs == 0
    bill = hass.states.get(f"sensor.{PREFIX}_last_yearly_bill")
    assert bill is not None
    assert float(bill.state) == 1006.39


async def test_a_stored_bill_that_no_longer_loads_is_read_again(
    hass: HomeAssistant, hass_storage: dict[str, Any]
) -> None:
    """A bill kept in another shape is downloaded again, not passed over."""
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=EMAIL, data={CONF_EMAIL: EMAIL, CONF_PASSWORD: "pw"}
    )
    entry.add_to_hass(hass)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1,
        "key": f"{DOMAIN}.{entry.entry_id}",
        "data": {"bills": {"4242": {"226000001": {"number": "226000001"}}}},
    }
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert FakeClient.instances[-1].pdfs == 1
    bill = hass.states.get(f"sensor.{PREFIX}_last_yearly_bill")
    assert bill is not None
    assert float(bill.state) == 1006.39


@pytest.mark.parametrize(("same", "downloads"), [(True, 0), (False, 1)])
async def test_a_refusal_holds_for_the_version_that_made_it(
    hass: HomeAssistant, hass_storage: dict[str, Any], same: bool, downloads: int
) -> None:
    """A bill refused is not fetched again, until another version may read it."""
    manifest = Path(__file__).parents[1] / "custom_components/inbw_water/manifest.json"
    version = json.loads(manifest.read_text())["version"] if same else "0.0.1"
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=EMAIL, data={CONF_EMAIL: EMAIL, CONF_PASSWORD: "pw"}
    )
    entry.add_to_hass(hass)
    hass_storage[f"{DOMAIN}.{entry.entry_id}"] = {
        "version": 1,
        "key": f"{DOMAIN}.{entry.entry_id}",
        "data": {
            "bills": {},
            "refused": {"4242": {"226000001": "unknown row"}},
            "version": version,
        },
    }
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done(wait_background_tasks=True)
    assert FakeClient.instances[-1].pdfs == downloads


async def test_the_bill_is_checked_against_the_price_entry(hass: HomeAssistant) -> None:
    """bill_cost is asked for the bill's days and volume, and the result shown."""
    calls: list[dict[str, Any]] = []
    price = _price_entry(hass, calls)
    await _setup(hass, {CONF_CONNECTIONS: {"4242": {CONF_PRICE_ENTRY: price.entry_id}}})
    yesterday = (dt_util.now(BELGIUM).date() - timedelta(days=1)).isoformat()
    assert calls == [
        {
            "entry_id": price.entry_id,
            "start": "2025-11-20",
            "end": "2026-11-17",
            "volume": 174.0,
        },
        {
            "entry_id": price.entry_id,
            "start": yesterday,
            "end": yesterday,
            "volume": 1.0,
        },
    ]
    difference = hass.states.get(f"sensor.{PREFIX}_bill_difference")
    assert difference is not None
    # 864.62 for the volume and the bill's own fees, 142.51 with VAT.
    assert float(difference.state) == round(1006.39 - (864.62 + 142.51), 2)
    assert difference.attributes["months_on_stand_in_card"] == ["2025-11", "2025-12"]
    disagrees = hass.states.get(f"binary_sensor.{PREFIX}_bill_disagrees")
    assert disagrees is not None
    assert disagrees.state == "off"
    needed = hass.states.get(f"sensor.{PREFIX}_advance_needed")
    assert needed is not None
    assert needed.attributes["rates_from"] == "price_entry"
    # Priced on the card in force now, not the last one of the bill's days.
    days = (
        date.fromisoformat(needed.attributes["period_end"])
        - date.fromisoformat(needed.attributes["period_start"])
    ).days
    rates = Rates(cvd=3.0, cva=2.748, fse=0.0339, vat=0.06, source="price_entry")
    assert needed.attributes["expected_bill"] == pytest.approx(
        period_cost(needed.attributes["volume"], days, rates), abs=1.0
    )


async def test_the_card_prices_the_advance_when_the_bill_cannot_be_checked(
    hass: HomeAssistant,
) -> None:
    """A bill the price entry fails to price still has its advance on the card."""
    price = _price_entry(hass, [], fail_window=True)
    await _setup(hass, {CONF_CONNECTIONS: {"4242": {CONF_PRICE_ENTRY: price.entry_id}}})
    difference = hass.states.get(f"sensor.{PREFIX}_bill_difference")
    assert difference is not None
    assert "archive unreachable" in difference.attributes["last_error"]
    needed = hass.states.get(f"sensor.{PREFIX}_advance_needed")
    assert needed is not None
    assert needed.attributes["rates_from"] == "price_entry"


async def test_a_price_entry_for_another_utility_is_not_asked(
    hass: HomeAssistant,
) -> None:
    """Only an inBW entry prices an inBW bill."""
    calls: list[dict[str, Any]] = []
    price = _price_entry(hass, calls)
    hass.config_entries.async_update_entry(price, data={"utility": "swde"})
    await _setup(hass, {CONF_CONNECTIONS: {"4242": {CONF_PRICE_ENTRY: price.entry_id}}})
    assert calls == []
    difference = hass.states.get(f"sensor.{PREFIX}_bill_difference")
    assert difference is not None
    assert "not for inBW" in difference.attributes["last_error"]


async def test_an_unconfigured_connection_takes_the_only_price_entry(
    hass: HomeAssistant,
) -> None:
    """Without options the bill is checked against the one inBW entry."""
    calls: list[dict[str, Any]] = []
    price = _price_entry(hass, calls)
    await _setup(hass)
    assert calls[0]["entry_id"] == price.entry_id
    difference = hass.states.get(f"sensor.{PREFIX}_bill_difference")
    assert difference is not None
    assert difference.state != "unknown"
    assert difference.attributes["price_entry"] == price.entry_id
    disagrees = hass.states.get(f"binary_sensor.{PREFIX}_bill_disagrees")
    assert disagrees is not None
    assert disagrees.state == "off"


@pytest.mark.parametrize(
    ("options", "entries"),
    [
        ({CONF_CONNECTIONS: {"4242": {CONF_METER: "sensor.water"}}}, 1),
        (None, 2),
    ],
)
async def test_no_price_entry_is_taken_when_it_is_not_plain(
    hass: HomeAssistant, options: dict[str, Any] | None, entries: int
) -> None:
    """A price entry cleared in the options, or two to pick from, check nothing."""
    calls: list[dict[str, Any]] = []
    for _ in range(entries):
        _price_entry(hass, calls)
    await _setup(hass, options)
    assert calls == []
    difference = hass.states.get(f"sensor.{PREFIX}_bill_difference")
    assert difference is not None
    assert difference.attributes["price_entry"] is None
    assert "no price entry" in difference.attributes["last_error"]


async def test_the_button_sends_only_when_asked(hass: HomeAssistant) -> None:
    """No meter, or no request, fails with why; a request sends whole m³."""
    entry = await _setup(hass)
    button = f"button.{PREFIX}_submit_reading"
    with pytest.raises(HomeAssistantError, match="No water meter sensor"):
        await hass.services.async_call(
            "button", "press", {"entity_id": button}, blocking=True
        )

    hass.states.async_set("sensor.water", "1203.987", {"unit_of_measurement": "m³"})
    hass.config_entries.async_update_entry(
        entry, options={CONF_CONNECTIONS: {"4242": {CONF_METER: "sensor.water"}}}
    )
    await hass.async_block_till_done(wait_background_tasks=True)
    # The client refuses outside a request (see test_api); the press says why.
    with pytest.raises(HomeAssistantError, match="not asking for a reading"):
        await hass.services.async_call(
            "button", "press", {"entity_id": button}, blocking=True
        )

    FakeClient.requested = True
    await hass.services.async_call(
        "button", "press", {"entity_id": button}, blocking=True
    )
    assert FakeClient.instances[-1].readings[0][2] == 1203

    # Litres shown without their unit are far past what the bill's pace allows.
    hass.states.async_set("sensor.water", "1203987", {})
    with pytest.raises(HomeAssistantError, match="far more than the use"):
        await hass.services.async_call(
            "button", "press", {"entity_id": button}, blocking=True
        )
    assert len(FakeClient.instances[-1].readings) == 1

    hass.states.async_set("sensor.water", "1204500", {"unit_of_measurement": "L"})
    await hass.services.async_call(
        "button", "press", {"entity_id": button}, blocking=True
    )
    assert FakeClient.instances[-1].readings[1][2] == 1204


async def test_a_password_refused_on_a_press_asks_for_a_new_one(
    hass: HomeAssistant,
) -> None:
    """Reauthentication starts at the press, not at the next read."""
    hass.states.async_set("sensor.water", "1203", {"unit_of_measurement": "m³"})
    await _setup(hass, {CONF_CONNECTIONS: {"4242": {CONF_METER: "sensor.water"}}})
    FakeClient.submit_refused = True
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(
            "button",
            "press",
            {"entity_id": f"button.{PREFIX}_submit_reading"},
            blocking=True,
        )
    await hass.async_block_till_done()
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]


async def test_options_set_the_meter_and_price_entry(hass: HomeAssistant) -> None:
    """The only inBW price entry is suggested, and both are stored."""
    price = _price_entry(hass, [])
    entry = await _setup(hass)
    result = await hass.config_entries.options.async_init(entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "connection"
    schema = result["data_schema"]
    assert schema is not None
    suggested = {
        str(key): (key.description or {}).get("suggested_value")
        for key in schema.schema
    }
    assert suggested[CONF_PRICE_ENTRY] == price.entry_id
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_METER: "sensor.water", CONF_PRICE_ENTRY: price.entry_id},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_CONNECTIONS] == {
        "4242": {CONF_METER: "sensor.water", CONF_PRICE_ENTRY: price.entry_id}
    }


async def test_a_refused_password_asks_for_a_new_one(hass: HomeAssistant) -> None:
    """Setup refused by the portal starts reauthentication, which stores the new one."""
    FakeClient.login_error = InbwAuthError("refused")
    entry = MockConfigEntry(
        domain=DOMAIN, unique_id=EMAIL, data={CONF_EMAIL: EMAIL, CONF_PASSWORD: "old"}
    )
    entry.add_to_hass(hass)
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert [flow["context"]["source"] for flow in flows] == ["reauth"]
    FakeClient.login_error = None
    result = await hass.config_entries.flow.async_configure(
        flows[0]["flow_id"], {CONF_PASSWORD: "new"}
    )
    await hass.async_block_till_done()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_PASSWORD] == "new"


async def test_a_session_the_portal_drops_is_not_a_refusal(
    hass: HomeAssistant,
) -> None:
    """Only a refused password asks for a new one; other failures read again."""
    entry = await _setup(hass)
    coordinator = entry.runtime_data
    FakeClient.read_error = InbwAuthError("the portal keeps asking to sign in")
    await coordinator.async_refresh_now()
    await hass.async_block_till_done()
    assert hass.config_entries.flow.async_progress() == []
    bill = hass.states.get(f"sensor.{PREFIX}_last_yearly_bill")
    assert bill is not None
    assert bill.state == "unavailable"
    # The next read, even within the hold, goes to the portal again.
    FakeClient.read_error = None
    reads = FakeClient.instances[-1].invoice_reads
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    assert FakeClient.instances[-1].invoice_reads == reads + 1
    bill = hass.states.get(f"sensor.{PREFIX}_last_yearly_bill")
    assert bill is not None
    assert float(bill.state) == 1006.39


async def test_diagnostics_leave_out_who_it_is(hass: HomeAssistant) -> None:
    """No email, password, meter or connection number in diagnostics."""
    entry = await _setup(hass)
    found = await async_get_config_entry_diagnostics(hass, entry)
    text = str(found)
    for secret in (EMAIL, "pw", "999000111", "ZZ00010002", "226000001"):
        assert secret not in text
    assert found["connections"][0]["bill"]["cost_incl"] == 1006.39


async def test_diagnostics_scrub_references_from_messages(hass: HomeAssistant) -> None:
    """A refused row quoted in a message does not carry the meter out."""
    entry = await _setup(hass)
    state = entry.runtime_data.data["4242"]
    state.bill_error = "unknown reading row: 999000111 20/11/25 ZZ/0001/0002 4242"
    found = await async_get_config_entry_diagnostics(hass, entry)
    message = found["connections"][0]["bill_error"]
    for secret in ("999000111", "ZZ/0001/0002", "4242"):
        assert secret not in message
    assert message.startswith("unknown reading row: ")
