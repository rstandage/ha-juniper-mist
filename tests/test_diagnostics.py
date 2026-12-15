"""Diagnostics must be safe to paste into a public GitHub issue."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.juniper_mist.diagnostics import async_get_config_entry_diagnostics

from .conftest import setup_integration

FORBIDDEN = (
    "00000000-0000-0000-0000",  # every org/site/device/alarm id in the fixtures
    "aabbcc0000",  # raw MACs
    "aa:bb:cc",  # formatted MACs
    "TEST-SERIAL",
    "192.0.2.",
    "Test Site",
    "test-ap",
    "test-switch",
    "test-gateway",
    "test-token",
    "Test Org",
    "user@example.com",
)


async def test_diagnostics_redacts_everything(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    text = json.dumps(diag, default=str)
    for needle in FORBIDDEN:
        assert needle not in text, needle


async def test_diagnostics_keeps_useful_shape(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    diag = await async_get_config_entry_diagnostics(hass, config_entry)

    assert diag["entry"]["data"]["host"] == "api.eu.mist.com"
    coordinators = diag["coordinators"]
    assert set(coordinators) == {"sites", "devices", "alarms", "wired", "sle"}
    assert all(c["last_update_success"] for c in coordinators.values())

    devices = coordinators["devices"]["data"]
    assert len(devices) == 4
    ap = next(d for d in devices.values() if d["model"] == "AP45")
    assert ap["type"] == "ap"
    assert ap["connected"] is True
    assert ap["num_clients"] == 5
    assert ap["site_id"] == "site_1"  # aliased, consistent with the sle/wired keys

    assert set(coordinators["sle"]["data"]) == {"site_1", "site_2"}
    assert coordinators["sle"]["data"]["site_1"]["coverage"] == 81.2
    assert coordinators["wired"]["data"] == {"site_1": 7}
    assert len(coordinators["alarms"]["data"]) == 5
    assert {a["group"] for a in coordinators["alarms"]["data"]} == {
        "marvis",
        "infrastructure",
        "security",
    }


async def test_diagnostics_after_failures_still_redacted(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    from custom_components.juniper_mist.api import MistClient

    await setup_integration(hass, config_entry)
    # Real client error messages, raised as the real client would build them.
    org_path = "/api/v1/orgs/00000000-0000-0000-0000-000000000001/alarms/search"
    mock_client.search_alarms.side_effect = MistClient.error_for_status(500, org_path)
    mock_client.get_sites_sle.side_effect = MistClient.error_for_status(403, org_path)
    await config_entry.runtime_data.alarms.async_refresh()
    await config_entry.runtime_data.sle.async_refresh()

    diag = await async_get_config_entry_diagnostics(hass, config_entry)
    text = json.dumps(diag, default=str)
    assert diag["coordinators"]["alarms"]["last_exception"] is not None
    for needle in FORBIDDEN:
        assert needle not in text, needle
