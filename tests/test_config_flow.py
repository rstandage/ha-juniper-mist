"""Tests for the Juniper Mist config flow."""

from __future__ import annotations

from collections.abc import Generator
from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.const import CONF_API_TOKEN, CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.juniper_mist.api import (
    MistAuthError,
    MistConnectionError,
    MistForbiddenError,
)
from custom_components.juniper_mist.const import CONF_ORG_ID, DOMAIN

from .conftest import load_fixture

ORG = "00000000-0000-0000-0000-000000000001"
ORG2 = "00000000-0000-0000-0000-000000000002"
HOST = "api.eu.mist.com"
TOKEN = "test-token-abcdef"

TWO_ORGS = {
    "privileges": [
        {"scope": "org", "org_id": ORG, "name": "Test Org", "role": "read"},
        {"scope": "org", "org_id": ORG2, "name": "Second Org", "role": "read"},
    ]
}


@pytest.fixture
def mock_get_self() -> Generator[AsyncMock]:
    with patch(
        "custom_components.juniper_mist.config_flow.MistClient.get_self",
        new_callable=AsyncMock,
        return_value=load_fixture("self_user"),
    ) as mock:
        yield mock


@pytest.fixture(autouse=True)
def mock_setup_entry() -> Generator[AsyncMock]:
    with patch(
        "custom_components.juniper_mist.async_setup_entry", return_value=True
    ) as mock:
        yield mock


async def _start(hass: HomeAssistant) -> dict:
    return await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )


async def test_user_flow_single_org_creates_entry(
    hass: HomeAssistant, mock_get_self: AsyncMock
) -> None:
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_API_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Test Org"
    assert result["data"] == {CONF_HOST: HOST, CONF_API_TOKEN: TOKEN, CONF_ORG_ID: ORG}
    assert result["result"].unique_id == ORG


async def test_user_form_offers_every_region(hass: HomeAssistant) -> None:
    result = await _start(hass)
    schema = result["data_schema"].schema
    host_selector = next(v for k, v in schema.items() if k == CONF_HOST)
    options = host_selector.config["options"]
    assert len(options) == 12
    assert {"value": "api.mist.com", "label": "Global 01 (api.mist.com)"} in options
    assert {"value": "api.gc7.mist.com", "label": "APAC 03 (api.gc7.mist.com)"} in options


async def test_user_flow_multi_org_shows_org_step(
    hass: HomeAssistant, mock_get_self: AsyncMock
) -> None:
    mock_get_self.return_value = TWO_ORGS
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_API_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "org"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_ORG_ID: ORG2}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Second Org"
    assert result["data"][CONF_ORG_ID] == ORG2


@pytest.mark.parametrize(
    ("side_effect", "error"),
    [
        (MistAuthError("bad"), "invalid_auth"),
        (MistForbiddenError("no"), "invalid_auth"),
        (MistConnectionError("down"), "cannot_connect"),
        (RuntimeError("boom"), "unknown"),
    ],
)
async def test_user_flow_errors_then_recovers(
    hass: HomeAssistant, mock_get_self: AsyncMock, side_effect: Exception, error: str
) -> None:
    mock_get_self.side_effect = side_effect
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_API_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    mock_get_self.side_effect = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_API_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_site_only_token_no_org_access(
    hass: HomeAssistant, mock_get_self: AsyncMock
) -> None:
    mock_get_self.return_value = {
        "privileges": [{"scope": "site", "org_id": ORG, "site_id": "s", "role": "read"}]
    }
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_API_TOKEN: TOKEN}
    )
    assert result["errors"] == {"base": "no_org_access"}


async def test_duplicate_org_aborts(hass: HomeAssistant, mock_get_self: AsyncMock) -> None:
    MockConfigEntry(domain=DOMAIN, unique_id=ORG, data={}).add_to_hass(hass)
    result = await _start(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_HOST: HOST, CONF_API_TOKEN: TOKEN}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


def _entry(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=ORG,
        title="Test Org",
        data={CONF_HOST: HOST, CONF_API_TOKEN: "old-token", CONF_ORG_ID: ORG},
    )
    entry.add_to_hass(hass)
    return entry


async def test_reauth_success(hass: HomeAssistant, mock_get_self: AsyncMock) -> None:
    entry = _entry(hass)
    result = await entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "new-token"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert entry.data[CONF_API_TOKEN] == "new-token"
    assert entry.data[CONF_HOST] == HOST


async def test_reauth_wrong_org(hass: HomeAssistant, mock_get_self: AsyncMock) -> None:
    entry = _entry(hass)
    mock_get_self.return_value = {
        "privileges": [{"scope": "org", "org_id": ORG2, "name": "Other", "role": "read"}]
    }
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "new-token"}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": "wrong_org"}
    assert entry.data[CONF_API_TOKEN] == "old-token"


async def test_reauth_invalid_token(hass: HomeAssistant, mock_get_self: AsyncMock) -> None:
    entry = _entry(hass)
    mock_get_self.side_effect = MistAuthError("bad")
    result = await entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_API_TOKEN: "new-token"}
    )
    assert result["errors"] == {"base": "invalid_auth"}
