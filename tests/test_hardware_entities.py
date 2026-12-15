"""Tests for Mist hardware devices (APs, switches, gateways) and their entities."""

from __future__ import annotations

import copy

import pytest
from unittest.mock import AsyncMock

from custom_components.juniper_mist.api import MistForbiddenError
from homeassistant.const import STATE_OFF, STATE_ON, STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.juniper_mist.api import MistConnectionError
from custom_components.juniper_mist.const import DOMAIN

from .conftest import SITE_1, SITE_2, all_devices, load_fixture, setup_integration


def _entity_id(hass: HomeAssistant, platform: str, unique_id: str) -> str | None:
    return er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)


def _hw(hass: HomeAssistant, mac: str) -> dr.DeviceEntry | None:
    return next(iter(dr.async_get(hass).async_get_devices(identifiers={(DOMAIN, mac)})), None)


def _site(hass: HomeAssistant, site_id: str) -> dr.DeviceEntry | None:
    return next(
        iter(dr.async_get(hass).async_get_devices(identifiers={(DOMAIN, f"site_{site_id}")})),
        None,
    )


async def test_hardware_entities_created_per_type(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    unique_ids = {
        e.unique_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), config_entry.entry_id)
    }
    # AP: connectivity, clients, last seen
    assert {"aabbcc000001_connectivity", "aabbcc000001_clients", "aabbcc000001_last_seen"} <= unique_ids
    # switch / gateway: no clients sensor
    assert {"aabbcc000002_connectivity", "aabbcc000002_last_seen"} <= unique_ids
    assert "aabbcc000002_clients" not in unique_ids
    assert "aabbcc000003_clients" not in unique_ids
    # mxedge and type-less devices get nothing
    assert not any(u.startswith(("aabbcc000005", "aabbcc000006")) for u in unique_ids)
    assert _hw(hass, "aabbcc000005") is None


async def test_connectivity_states(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    ap = _entity_id(hass, "binary_sensor", "aabbcc000001_connectivity")
    gw = _entity_id(hass, "binary_sensor", "aabbcc000003_connectivity")
    assert hass.states.get(ap).state == STATE_ON
    assert hass.states.get(gw).state == STATE_OFF
    assert hass.states.get(ap).attributes["device_class"] == "connectivity"


async def _enable_last_seen(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    ent_reg = er.async_get(hass)
    for e in er.async_entries_for_config_entry(ent_reg, entry.entry_id):
        if e.unique_id.endswith("_last_seen"):
            ent_reg.async_update_entity(e.entity_id, disabled_by=None)
    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()


async def test_last_seen_disabled_by_default(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    entry = er.async_get(hass).async_get(_entity_id(hass, "sensor", "aabbcc000001_last_seen"))
    assert entry.disabled_by is er.RegistryEntryDisabler.INTEGRATION
    assert entry.entity_category == "diagnostic"


async def test_ap_clients_and_last_seen(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    await _enable_last_seen(hass, config_entry)
    clients = hass.states.get(_entity_id(hass, "sensor", "aabbcc000001_clients"))
    assert clients.state == "5"
    assert clients.attributes["state_class"] == "measurement"
    seen = hass.states.get(_entity_id(hass, "sensor", "aabbcc000001_last_seen"))
    assert seen.state == "2025-12-15T09:13:20+00:00"
    assert seen.attributes["device_class"] == "timestamp"


async def test_missing_fields_are_unknown(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    await _enable_last_seen(hass, config_entry)
    assert hass.states.get(_entity_id(hass, "sensor", "aabbcc000004_last_seen")).state == STATE_UNKNOWN


async def test_device_info_fields(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    site = _site(hass, SITE_1)
    assert site is not None
    assert site.name == "Test Site 1"
    assert site.manufacturer == "Juniper Mist"
    assert site.model == "Site"
    assert site.entry_type is dr.DeviceEntryType.SERVICE

    ap = _hw(hass, "aabbcc000001")
    assert ap.name == "test-ap-1"
    assert ap.manufacturer == "Juniper"
    assert ap.model == "AP45"
    assert ap.sw_version == "0.14.29000"
    assert ap.serial_number == "TEST-SERIAL-01"
    assert (dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:00:00:01") in ap.connections
    assert ap.via_device_id == site.id


async def test_new_device_added_without_reload(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    devices = all_devices()
    new_ap = copy.deepcopy(devices[0])
    new_ap.update(mac="aabbcc000007", name="test-ap-7", serial="TEST-SERIAL-07")
    mock_client.get_device_stats.return_value = [*devices, new_ap]

    await config_entry.runtime_data.devices.async_refresh()
    await hass.async_block_till_done()

    assert _entity_id(hass, "binary_sensor", "aabbcc000007_connectivity") is not None
    assert _hw(hass, "aabbcc000007") is not None


async def test_removed_device_removed_from_registry(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    assert _hw(hass, "aabbcc000001") is not None
    mock_client.get_device_stats.return_value = [
        d for d in all_devices() if d["mac"] != "aabbcc000001"
    ]
    mock_client.get_inventory.return_value = [
        d for d in load_fixture("inventory") if d["mac"] != "aabbcc000001"
    ]

    await config_entry.runtime_data.devices.async_refresh()
    await hass.async_block_till_done()

    assert _hw(hass, "aabbcc000001") is None
    assert _entity_id(hass, "binary_sensor", "aabbcc000001_connectivity") is None
    assert _hw(hass, "aabbcc000002") is not None


async def test_failed_refresh_keeps_devices_and_goes_unavailable(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    mock_client.get_device_stats.side_effect = MistConnectionError("down")

    await config_entry.runtime_data.devices.async_refresh()
    await hass.async_block_till_done()

    assert _hw(hass, "aabbcc000001") is not None
    ap = _entity_id(hass, "binary_sensor", "aabbcc000001_connectivity")
    assert hass.states.get(ap).state == STATE_UNAVAILABLE

    mock_client.get_device_stats.side_effect = None
    await config_entry.runtime_data.devices.async_refresh()
    await hass.async_block_till_done()
    assert hass.states.get(ap).state == STATE_ON


async def test_device_moves_site_updates_via_device(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    devices = all_devices()
    devices[0]["site_id"] = SITE_2
    mock_client.get_device_stats.return_value = devices

    await config_entry.runtime_data.devices.async_refresh()
    await hass.async_block_till_done()

    assert _hw(hass, "aabbcc000001").via_device_id == _site(hass, SITE_2).id
    assert len(dr.async_entries_for_config_entry(dr.async_get(hass), config_entry.entry_id)) == 6


async def test_site_rename_updates_device_name(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    sites = load_fixture("sites")
    sites[0]["name"] = "Renamed Site"
    mock_client.get_sites.return_value = sites

    await config_entry.runtime_data.sites.async_refresh()
    await hass.async_block_till_done()

    assert _site(hass, SITE_1).name == "Renamed Site"


async def test_removed_site_device_removed(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    mock_client.get_sites.return_value = load_fixture("sites")[:1]

    await config_entry.runtime_data.sites.async_refresh()
    await hass.async_block_till_done()

    assert _site(hass, SITE_2) is None
    assert _site(hass, SITE_1) is not None


async def test_device_missing_from_stats_but_in_inventory_is_kept(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    inventory = load_fixture("inventory")
    inventory[2]["connected"] = False
    mock_client.get_device_stats.return_value = [
        d for d in all_devices() if d["mac"] != "aabbcc000003"
    ]
    mock_client.get_inventory.return_value = inventory

    await config_entry.runtime_data.devices.async_refresh()
    await hass.async_block_till_done()

    assert _hw(hass, "aabbcc000003") is not None
    gw = _entity_id(hass, "binary_sensor", "aabbcc000003_connectivity")
    assert hass.states.get(gw).state == STATE_OFF


async def test_device_returning_after_removal_is_re_added(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    devices = config_entry.runtime_data.devices
    mock_client.get_device_stats.return_value = [
        d for d in all_devices() if d["mac"] != "aabbcc000001"
    ]
    mock_client.get_inventory.return_value = load_fixture("inventory")[1:]
    await devices.async_refresh()
    await hass.async_block_till_done()
    assert _hw(hass, "aabbcc000001") is None

    mock_client.get_device_stats.return_value = all_devices()
    mock_client.get_inventory.return_value = load_fixture("inventory")
    await devices.async_refresh()
    await hass.async_block_till_done()
    ap = _entity_id(hass, "binary_sensor", "aabbcc000001_connectivity")
    assert ap is not None
    assert hass.states.get(ap).state == STATE_ON


async def test_no_via_device_deprecation_warning(
    hass: HomeAssistant,
    mock_client: AsyncMock,
    config_entry: MockConfigEntry,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await setup_integration(hass, config_entry)
    assert "via_device" not in caplog.text
    assert _hw(hass, "aabbcc000001").via_device_id == _site(hass, SITE_1).id


async def test_ap_clients_come_from_the_site_client_list(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    # Connected AP with nobody on it: 0, not unknown.
    assert hass.states.get(_entity_id(hass, "sensor", "aabbcc000004_clients")).state == "0"
    called = sorted(c.args[0] for c in mock_client.get_site_wireless_clients.call_args_list)
    assert called == [SITE_1, SITE_2]  # one call per site with a connected AP


async def test_disconnected_ap_clients_unknown_and_site_skipped(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    stats = all_devices()
    for d in stats:
        if d["mac"] == "aabbcc000004":
            d["status"] = "disconnected"
    mock_client.get_device_stats.return_value = stats
    await setup_integration(hass, config_entry)
    assert hass.states.get(_entity_id(hass, "sensor", "aabbcc000004_clients")).state == STATE_UNKNOWN
    called = [c.args[0] for c in mock_client.get_site_wireless_clients.call_args_list]
    assert SITE_2 not in called


async def test_forbidden_client_list_leaves_counts_unknown(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_client.get_site_wireless_clients.side_effect = MistForbiddenError("no")
    await setup_integration(hass, config_entry)
    assert hass.states.get(_entity_id(hass, "sensor", "aabbcc000001_clients")).state == STATE_UNKNOWN
    ap = _entity_id(hass, "binary_sensor", "aabbcc000001_connectivity")
    assert hass.states.get(ap).state == STATE_ON  # the rest of the device data still loads
