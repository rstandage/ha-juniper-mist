"""Tests for setup, the per-data-set coordinators and their repair issues."""

from __future__ import annotations

from datetime import timedelta
from unittest.mock import AsyncMock

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.juniper_mist.api import (
    MistAuthError,
    MistConnectionError,
    MistForbiddenError,
    MistRateLimitError,
)
from custom_components.juniper_mist.const import DOMAIN

from .conftest import ORG_ID, SITE_1, SITE_2, setup_integration


def _issue(hass: HomeAssistant, issue_id: str) -> ir.IssueEntry | None:
    return ir.async_get(hass).async_get_issue(DOMAIN, issue_id)


def _reauth_flows(hass: HomeAssistant) -> list:
    return [
        f
        for f in hass.config_entries.flow.async_progress()
        if f["context"]["source"] == SOURCE_REAUTH
    ]


async def test_setup_and_unload(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED

    data = config_entry.runtime_data
    assert data.org_id == ORG_ID
    assert set(data.sites.data) == {SITE_1, SITE_2}
    assert set(data.devices.data) == {
        "aabbcc000001",
        "aabbcc000002",
        "aabbcc000003",
        "aabbcc000004",
    }
    assert len(data.alarms.data) == 5
    assert data.wired.data == {SITE_1: 7}
    assert data.sle.data[SITE_1]["switch-health"] == 100.0
    assert data.sle.data[SITE_2]["application_health"] == 82.5
    assert data.sle.data[SITE_1]["time-to-connect"] == 97.9

    assert await hass.config_entries.async_unload(config_entry.entry_id)
    assert config_entry.state is ConfigEntryState.NOT_LOADED


async def test_intervals_match_defaults(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    data = config_entry.runtime_data
    assert data.sites.update_interval == timedelta(minutes=60)
    assert data.devices.update_interval == timedelta(seconds=90)
    assert data.alarms.update_interval == timedelta(seconds=90)
    assert data.wired.update_interval == timedelta(minutes=5)
    assert data.sle.update_interval == timedelta(minutes=15)


async def test_setup_auth_error_starts_reauth(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_client.get_self.side_effect = MistAuthError("bad")
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert _reauth_flows(hass)


async def test_setup_lost_org_access_starts_reauth(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_client.get_self.return_value = {"privileges": []}
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_ERROR
    assert _reauth_flows(hass)


async def test_setup_unreachable_retries(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_client.get_self.side_effect = MistConnectionError("down")
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_required_coordinator_failure_retries_setup(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_client.get_device_stats.side_effect = MistConnectionError("down")
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_optional_coordinator_failure_does_not_block_setup(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_client.search_alarms.side_effect = MistConnectionError("down")
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    assert config_entry.runtime_data.alarms.last_update_success is False
    assert config_entry.runtime_data.devices.last_update_success is True


async def test_401_during_poll_starts_reauth(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    mock_client.search_alarms.side_effect = MistAuthError("bad")
    await config_entry.runtime_data.alarms.async_refresh()
    await hass.async_block_till_done()
    assert _reauth_flows(hass)


async def test_403_only_fails_that_coordinator_and_raises_issue(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    data = config_entry.runtime_data
    issue_id = f"forbidden_alarms_{config_entry.entry_id}"

    mock_client.search_alarms.side_effect = MistForbiddenError("no")
    await data.alarms.async_refresh()
    assert data.alarms.last_update_success is False
    assert data.devices.last_update_success is True
    assert not _reauth_flows(hass)
    issue = _issue(hass, issue_id)
    assert issue is not None
    assert issue.translation_key == "forbidden"

    mock_client.search_alarms.side_effect = None
    await data.alarms.async_refresh()
    assert data.alarms.last_update_success is True
    assert _issue(hass, issue_id) is None


async def test_429_sets_retry_after(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    alarms = config_entry.runtime_data.alarms
    mock_client.search_alarms.side_effect = MistRateLimitError(120)
    await alarms.async_refresh()
    assert alarms.last_update_success is False
    assert alarms.last_exception.retry_after == 120


async def test_sle_partial_forbidden_keeps_others(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    from .conftest import load_fixture

    async def _sle(org_id: str, sle: str) -> list[dict]:
        if sle == "wan":
            raise MistForbiddenError("no wan subscription")
        return load_fixture(f"sle_{sle}")["results"]

    mock_client.get_sites_sle.side_effect = _sle
    await setup_integration(hass, config_entry)
    sle = config_entry.runtime_data.sle
    assert sle.last_update_success is True
    assert "time-to-connect" in sle.data[SITE_1]
    assert "switch-health" in sle.data[SITE_1]
    assert "application_health" not in sle.data.get(SITE_2, {})


async def test_sle_all_forbidden_fails(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_client.get_sites_sle.side_effect = MistForbiddenError("no")
    await setup_integration(hass, config_entry)
    assert config_entry.runtime_data.sle.last_update_success is False
    assert _issue(hass, f"forbidden_sle_{config_entry.entry_id}") is not None


async def test_setup_creates_write_access_issue_for_admin_token(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_client.get_self.return_value = {
        "privileges": [{"scope": "org", "org_id": ORG_ID, "name": "Test Org", "role": "admin"}]
    }
    await setup_integration(hass, config_entry)
    assert config_entry.state is ConfigEntryState.LOADED
    issue = _issue(hass, f"token_has_write_access_{config_entry.entry_id}")
    assert issue is not None
    assert issue.severity is ir.IssueSeverity.WARNING


async def test_read_token_has_no_write_access_issue(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    await setup_integration(hass, config_entry)
    assert _issue(hass, f"token_has_write_access_{config_entry.entry_id}") is None


async def test_repair_issues_carry_no_org_name(
    hass: HomeAssistant, mock_client: AsyncMock, config_entry: MockConfigEntry
) -> None:
    mock_client.get_self.return_value = {
        "privileges": [{"scope": "org", "org_id": ORG_ID, "name": "Test Org", "role": "admin"}]
    }
    mock_client.search_alarms.side_effect = MistForbiddenError("no")
    await setup_integration(hass, config_entry)
    issues = [
        i for (domain, _), i in ir.async_get(hass).issues.items() if domain == DOMAIN
    ]
    assert len(issues) == 2
    for issue in issues:
        assert "Test Org" not in str(issue.to_json())
