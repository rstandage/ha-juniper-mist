"""Tests for the poll-interval options flow."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import MockConfigEntry

from .conftest import setup_integration

OPTIONS = {
    "interval_sites": 7200,
    "interval_devices": 60,
    "interval_alarms": 120,
    "interval_wired": 600,
    "interval_sle": 1800,
}


async def test_options_form_defaults(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    defaults = {
        str(key): key.default() for key in result["data_schema"].schema if hasattr(key, "default")
    }
    assert defaults == {
        "interval_sites": 3600,
        "interval_devices": 90,
        "interval_alarms": 90,
        "interval_wired": 300,
        "interval_sle": 900,
    }


async def test_options_flow_sets_intervals_and_reloads(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], OPTIONS)
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert config_entry.options == OPTIONS
    data = config_entry.runtime_data  # rebuilt by the reload
    assert data.sites.update_interval == timedelta(hours=2)
    assert data.devices.update_interval == timedelta(seconds=60)
    assert data.alarms.update_interval == timedelta(seconds=120)
    assert data.wired.update_interval == timedelta(minutes=10)
    assert data.sle.update_interval == timedelta(minutes=30)


async def test_options_below_minimum_rejected(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    result = await hass.config_entries.options.async_init(config_entry.entry_id)
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(
            result["flow_id"], {**OPTIONS, "interval_devices": 30}
        )
