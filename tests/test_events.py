"""Tests for juniper_mist_alarm events."""

from __future__ import annotations

import dataclasses
from datetime import UTC, datetime
from unittest.mock import AsyncMock

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events

from custom_components.juniper_mist.api import MistConnectionError
from custom_components.juniper_mist.const import EVENT_ALARM
from custom_components.juniper_mist.events import diff_alarms
from custom_components.juniper_mist.models import Alarm

from .conftest import SITE_1, all_alarms, setup_integration


def _alarm(alarm_id: str = "a1", status: str = "open") -> Alarm:
    return Alarm(
        id=alarm_id,
        group="marvis",
        type="bad_cable",
        severity="warn",
        site_id=SITE_1,
        status=status,
        timestamp=datetime(2026, 12, 15, tzinfo=UTC),
        last_seen=None,
        devices=["aabbcc000002"],
    )


def test_first_poll_fires_nothing() -> None:
    assert diff_alarms(None, {"a1": _alarm()}) == []


def test_new_open_alarm_fires_opened() -> None:
    new = _alarm("a2")
    assert diff_alarms({"a1": _alarm()}, {"a1": _alarm(), "a2": new}) == [("opened", new)]


def test_new_alarm_already_resolved_fires_nothing() -> None:
    assert diff_alarms({}, {"a1": _alarm(status="resolved")}) == []


def test_status_flip_fires_resolved() -> None:
    resolved = _alarm(status="resolved")
    assert diff_alarms({"a1": _alarm()}, {"a1": resolved}) == [("resolved", resolved)]


def test_reopen_fires_opened() -> None:
    reopened = _alarm()
    assert diff_alarms({"a1": _alarm(status="resolved")}, {"a1": reopened}) == [
        ("opened", reopened)
    ]


def test_aged_out_alarm_fires_nothing() -> None:
    assert diff_alarms({"a1": _alarm()}, {}) == []


def test_unchanged_fires_nothing() -> None:
    assert diff_alarms({"a1": _alarm()}, {"a1": _alarm()}) == []


async def test_startup_fires_no_events(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    events = async_capture_events(hass, EVENT_ALARM)
    await setup_integration(hass, config_entry)
    assert events == []


async def test_event_payload_keys(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    events = async_capture_events(hass, EVENT_ALARM)
    alarms = all_alarms()
    alarms[0]["status"] = "resolved"  # b1, a Marvis bad_cable on site 1
    alarms[0]["resolved_time"] = 1765795000
    mock_client.search_alarms.return_value = alarms

    await config_entry.runtime_data.alarms.async_refresh()
    await hass.async_block_till_done()

    assert len(events) == 1
    assert events[0].data == {
        "action": "resolved",
        "alarm_id": "00000000-0000-0000-0000-0000000000b1",
        "group": "marvis",
        "type": "bad_cable",
        "severity": "warn",
        "site_id": SITE_1,
        "site_name": "Test Site 1",
        "devices": ["aabbcc000002"],
    }


async def test_new_alarm_fires_opened_event(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    events = async_capture_events(hass, EVENT_ALARM)
    new = dict(all_alarms()[0], id="00000000-0000-0000-0000-0000000000c1", type="missing_vlan")
    mock_client.search_alarms.return_value = [*all_alarms(), new]

    await config_entry.runtime_data.alarms.async_refresh()
    await hass.async_block_till_done()

    assert [(e.data["action"], e.data["type"]) for e in events] == [("opened", "missing_vlan")]


async def test_failed_poll_keeps_baseline_no_burst(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    events = async_capture_events(hass, EVENT_ALARM)
    alarms_coordinator = config_entry.runtime_data.alarms

    mock_client.search_alarms.side_effect = MistConnectionError("down")
    await alarms_coordinator.async_refresh()
    mock_client.search_alarms.side_effect = None
    await alarms_coordinator.async_refresh()
    await hass.async_block_till_done()

    assert events == []


async def test_alarms_failing_at_setup_then_recovering_fires_nothing(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_client.search_alarms.side_effect = MistConnectionError("down")
    await setup_integration(hass, config_entry)
    events = async_capture_events(hass, EVENT_ALARM)

    mock_client.search_alarms.side_effect = None
    await config_entry.runtime_data.alarms.async_refresh()
    await hass.async_block_till_done()

    assert events == []  # first successful poll is the baseline


def test_alarm_dataclass_is_comparable() -> None:
    a = _alarm()
    assert a == dataclasses.replace(a)
