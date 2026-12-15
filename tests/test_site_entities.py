"""Tests for the per-site sensors: SLEs, client counts, alerts, Marvis actions."""

from __future__ import annotations

from unittest.mock import AsyncMock

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.juniper_mist.api import MistConnectionError
from custom_components.juniper_mist.const import DOMAIN

from .conftest import ORG_ID, SITE_1, SITE_2, all_alarms, load_fixture, setup_integration

SITE_3 = "00000000-0000-0000-0000-000000000013"


def _uid(site_id: str, key: str) -> str:
    return f"{ORG_ID}_{site_id}_{key}"


def _state(hass: HomeAssistant, site_id: str, key: str):
    entity_id = er.async_get(hass).async_get_entity_id("sensor", DOMAIN, _uid(site_id, key))
    return hass.states.get(entity_id) if entity_id else None


async def test_sle_sensor_per_metric_present(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    ttc = _state(hass, SITE_1, "sle_time-to-connect")
    assert ttc.state == "97.9"
    assert ttc.attributes["unit_of_measurement"] == "%"
    assert ttc.attributes["state_class"] == "measurement"
    assert ttc.attributes["friendly_name"] == "Test Site 1 Wi-Fi time to connect"
    assert _state(hass, SITE_1, "sle_switch-health").state == "100.0"
    assert _state(hass, SITE_2, "sle_application_health").attributes["friendly_name"] == (
        "Test Site 2 WAN application health"
    )
    # site 2 has no switches -> no wired SLE sensors; site 1 has no WAN
    assert _state(hass, SITE_2, "sle_switch-health") is None
    assert _state(hass, SITE_1, "sle_gateway-health") is None


async def test_sle_null_is_unknown(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    assert _state(hass, SITE_2, "sle_coverage").state == STATE_UNKNOWN


async def test_unknown_sle_metric_gets_sensor(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    state = _state(hass, SITE_1, "sle_new-metric")
    assert state.state == "50.0"
    assert state.attributes["friendly_name"] == "Test Site 1 SLE new metric"


async def test_sle_metric_appearing_later_is_added(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    wan = load_fixture("sle_wan")["results"]
    wan.append({"site_id": SITE_1, "gateway-health": 0.5})

    async def _sle(org_id: str, sle: str) -> list[dict]:
        return wan if sle == "wan" else load_fixture(f"sle_{sle}")["results"]

    mock_client.get_sites_sle.side_effect = _sle
    await config_entry.runtime_data.sle.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, SITE_1, "sle_gateway-health").state == "50.0"


async def test_site_entities_on_site_device(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    ent_reg = er.async_get(hass)
    entry = ent_reg.async_get(
        ent_reg.async_get_entity_id("sensor", DOMAIN, _uid(SITE_1, "wireless_clients"))
    )
    device = dr.async_get(hass).async_get(entry.device_id)
    assert (DOMAIN, f"site_{SITE_1}") in device.identifiers


async def test_wireless_clients_sum_and_none(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    sites = load_fixture("sites")
    sites.append({"id": SITE_3, "name": "Empty Site"})
    mock_client.get_sites.return_value = sites
    await setup_integration(hass, config_entry)
    assert _state(hass, SITE_1, "wireless_clients").state == "5"
    assert _state(hass, SITE_2, "wireless_clients").state == "0"  # connected AP, nobody on it
    assert _state(hass, SITE_3, "wireless_clients").state == STATE_UNKNOWN  # no APs


async def test_wired_clients_default_zero(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    assert _state(hass, SITE_1, "wired_clients").state == "7"
    assert _state(hass, SITE_2, "wired_clients").state == "0"


async def test_active_alerts_excludes_marvis_and_resolved(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    assert _state(hass, SITE_1, "active_alerts").state == "0"
    site2 = _state(hass, SITE_2, "active_alerts")
    assert site2.state == "2"
    alerts = site2.attributes["alerts"]
    assert [a["type"] for a in alerts] == ["device_down", "switch_offline"]  # newest first
    assert alerts[0] == {
        "type": "device_down",
        "severity": "critical",
        "group": "infrastructure",
        "devices": ["aabbcc000003"],
        "timestamp": "2025-12-15T07:50:00+00:00",
    }


async def test_marvis_actions_count_and_attrs(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    site1 = _state(hass, SITE_1, "marvis_actions")
    assert site1.state == "1"
    assert [a["type"] for a in site1.attributes["actions"]] == ["bad_cable"]
    assert _state(hass, SITE_2, "marvis_actions").state == "0"


async def test_alert_attribute_cap_20(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    many = [
        {
            "id": f"00000000-0000-0000-0000-0000000001{i:02d}",
            "site_id": SITE_1,
            "group": "infrastructure",
            "type": f"alarm_{i}",
            "severity": "warn",
            "status": "open",
            "timestamp": 1765700000 + i,
        }
        for i in range(25)
    ]
    mock_client.search_alarms.return_value = all_alarms() + many
    await setup_integration(hass, config_entry)
    state = _state(hass, SITE_1, "active_alerts")
    assert state.state == "25"
    alerts = state.attributes["alerts"]
    assert len(alerts) == 20
    assert alerts[0]["type"] == "alarm_24"


async def test_sle_unavailable_when_sle_coordinator_fails_but_devices_ok(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    mock_client.get_sites_sle.side_effect = MistConnectionError("down")
    await config_entry.runtime_data.sle.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, SITE_1, "sle_time-to-connect").state == STATE_UNAVAILABLE
    assert _state(hass, SITE_1, "wireless_clients").state == "5"
    assert _state(hass, SITE_1, "active_alerts").state == "0"


async def test_alerts_unavailable_when_alarms_fail_at_setup(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_client.search_alarms.side_effect = MistConnectionError("down")
    await setup_integration(hass, config_entry)
    assert _state(hass, SITE_1, "active_alerts").state == STATE_UNAVAILABLE
    assert _state(hass, SITE_1, "marvis_actions").state == STATE_UNAVAILABLE


async def test_acked_infrastructure_alarm_not_active(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    alarms = all_alarms()
    for a in alarms:
        if a["id"].endswith("b5"):
            a["acked"] = True
    mock_client.search_alarms.return_value = alarms
    await setup_integration(hass, config_entry)
    assert _state(hass, SITE_2, "active_alerts").state == "1"


def test_alarm_lists_are_not_recorded() -> None:
    from custom_components.juniper_mist.sensor import MistAlarmCountSensor

    assert {"alerts", "actions"} <= MistAlarmCountSensor._unrecorded_attributes


async def test_sle_for_unknown_site_waits_for_site(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    wifi = load_fixture("sle_wifi")["results"]
    wifi.append({"site_id": SITE_3, "coverage": 0.9})

    async def _sle(org_id: str, sle: str) -> list[dict]:
        return wifi if sle == "wifi" else load_fixture(f"sle_{sle}")["results"]

    mock_client.get_sites_sle.side_effect = _sle
    await setup_integration(hass, config_entry)
    assert _state(hass, SITE_3, "sle_coverage") is None

    sites = load_fixture("sites")
    sites.append({"id": SITE_3, "name": "New Site"})
    mock_client.get_sites.return_value = sites
    await config_entry.runtime_data.sites.async_refresh()
    await hass.async_block_till_done()

    state = _state(hass, SITE_3, "sle_coverage")
    assert state.state == "90.0"
    assert state.attributes["friendly_name"] == "New Site Wi-Fi coverage"


async def test_site_returning_gets_its_sensors_back(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    sites = config_entry.runtime_data.sites
    mock_client.get_sites.return_value = load_fixture("sites")[:1]
    await sites.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, SITE_2, "wired_clients") is None

    mock_client.get_sites.return_value = load_fixture("sites")
    await sites.async_refresh()
    await config_entry.runtime_data.sle.async_refresh()
    await hass.async_block_till_done()
    assert _state(hass, SITE_2, "wired_clients").state == "0"
    assert _state(hass, SITE_2, "sle_time-to-connect") is not None


async def test_wireless_clients_unknown_when_client_list_forbidden(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    from custom_components.juniper_mist.api import MistForbiddenError

    mock_client.get_site_wireless_clients.side_effect = MistForbiddenError("no")
    await setup_integration(hass, config_entry)
    assert _state(hass, SITE_1, "wireless_clients").state == STATE_UNKNOWN


async def test_newer_sle_metric_names(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    async def _sle(org_id: str, sle: str) -> list[dict]:
        if sle == "wifi":
            return [{"site_id": SITE_1, "ap-redundancy": 0.75}]
        if sle == "wired":
            return [{"site_id": SITE_1, "switch-health-v2": 1.0}]
        return []

    mock_client.get_sites_sle.side_effect = _sle
    await setup_integration(hass, config_entry)
    red = _state(hass, SITE_1, "sle_ap-redundancy")
    assert red.attributes["friendly_name"] == "Test Site 1 Wi-Fi AP redundancy"
    sw = _state(hass, SITE_1, "sle_switch-health-v2")
    assert sw.attributes["friendly_name"] == "Test Site 1 Wired switch health"


async def test_active_alerts_count_only_warn_and_critical(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    def _alarm(n: int, severity: str | None, group: str = "infrastructure") -> dict:
        alarm = {
            "id": f"00000000-0000-0000-0000-0000000002{n:02d}",
            "site_id": SITE_1,
            "group": group,
            "type": f"alarm_{n}",
            "timestamp": 1765700000 + n,
        }
        if severity is not None:
            alarm["severity"] = severity
        return alarm

    extra = [
        _alarm(1, "info"),  # e.g. device_restarted: not an alert
        _alarm(2, None),  # no severity: not counted
        _alarm(3, "warn"),
        _alarm(4, "critical", group="security"),
        _alarm(5, "info", group="marvis"),  # Marvis count is not filtered
    ]
    extra[4]["status"] = "open"
    mock_client.search_alarms.return_value = all_alarms() + extra
    await setup_integration(hass, config_entry)
    state = _state(hass, SITE_1, "active_alerts")
    assert state.state == "2"
    assert [a["type"] for a in state.attributes["alerts"]] == ["alarm_4", "alarm_3"]
    assert _state(hass, SITE_1, "marvis_actions").state == "2"  # fixture b1 + alarm_5
