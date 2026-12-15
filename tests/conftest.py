"""Shared fixtures for Juniper Mist tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> Any:
    """Load a synthetic API response from tests/fixtures/<name>.json."""
    return json.loads((FIXTURES / f"{name}.json").read_text())


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load custom_components/ in every test."""
    yield


# --- integration-level fixtures -------------------------------------------

from collections.abc import Generator  # noqa: E402
from unittest.mock import AsyncMock, patch  # noqa: E402

from homeassistant.const import CONF_API_TOKEN, CONF_HOST  # noqa: E402
from homeassistant.core import HomeAssistant  # noqa: E402
from pytest_homeassistant_custom_component.common import MockConfigEntry  # noqa: E402

from custom_components.juniper_mist.const import CONF_ORG_ID, DOMAIN  # noqa: E402

ORG_ID = "00000000-0000-0000-0000-000000000001"
SITE_1 = "00000000-0000-0000-0000-000000000011"
SITE_2 = "00000000-0000-0000-0000-000000000012"


def all_devices() -> list[dict]:
    return load_fixture("device_stats_p1") + load_fixture("device_stats_p2")


def all_alarms() -> list[dict]:
    return load_fixture("alarms_p1")["results"] + load_fixture("alarms_p2")["results"]


@pytest.fixture
def mock_client() -> Generator[AsyncMock]:
    """Patch the MistClient the integration builds, returning fixture data."""
    with patch("custom_components.juniper_mist.MistClient", autospec=True) as cls:
        client = cls.return_value
        client.get_self.return_value = load_fixture("self_user")
        client.get_sites.return_value = load_fixture("sites")
        client.get_device_stats.return_value = all_devices()
        client.get_inventory.return_value = load_fixture("inventory")

        async def _site_clients(site_id: str) -> list[dict]:
            return load_fixture("site_clients_1") if site_id == SITE_1 else []

        client.get_site_wireless_clients.side_effect = _site_clients
        client.search_alarms.return_value = all_alarms()
        client.count_wired_clients_by_site.return_value = load_fixture("wired_count")["results"]

        async def _sle(org_id: str, sle: str) -> list[dict]:
            return load_fixture(f"sle_{sle}")["results"]

        client.get_sites_sle.side_effect = _sle
        yield client


@pytest.fixture
def config_entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Test Org",
        unique_id=ORG_ID,
        data={CONF_HOST: "api.eu.mist.com", CONF_API_TOKEN: "test-token", CONF_ORG_ID: ORG_ID},
    )
    entry.add_to_hass(hass)
    return entry


async def setup_integration(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
