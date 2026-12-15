"""Tests for the read-only Mist API client."""

from __future__ import annotations

import asyncio
import inspect
import re
from collections.abc import AsyncIterator

import aiohttp
import pytest
from pytest_homeassistant_custom_component.test_util.aiohttp import (
    AiohttpClientMocker,
)

from custom_components.juniper_mist import api
from custom_components.juniper_mist.api import (
    MistAuthError,
    MistClient,
    MistConnectionError,
    MistForbiddenError,
    MistRateLimitError,
)

from .conftest import load_fixture

HOST = "api.eu.mist.com"
BASE = f"https://{HOST}"
TOKEN = "test-token-abcdef"
ORG = "00000000-0000-0000-0000-000000000001"


@pytest.fixture
async def client(aioclient_mock: AiohttpClientMocker) -> AsyncIterator[MistClient]:
    session = aioclient_mock.create_session(asyncio.get_running_loop())
    yield MistClient(session, HOST, TOKEN)
    await session.close()


async def test_auth_header_and_get_only(
    client: MistClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/api/v1/self", json=load_fixture("self_user"))
    aioclient_mock.get(re.compile(r"/sites\?"), json=[])
    aioclient_mock.get(re.compile(r"/stats/devices\?"), json=[])
    aioclient_mock.get(re.compile(r"/alarms/search\?"), json={"results": []})
    aioclient_mock.get(re.compile(r"/wired_clients/count\?"), json={"results": []})
    aioclient_mock.get(re.compile(r"/insights/sites-sle\?"), json={"results": []})

    await client.get_self()
    await client.get_sites(ORG)
    await client.get_device_stats(ORG)
    await client.search_alarms(ORG)
    await client.count_wired_clients_by_site(ORG)
    await client.get_sites_sle(ORG, "wifi")

    assert aioclient_mock.call_count == 6
    for method, url, _data, headers in aioclient_mock.mock_calls:
        assert method.upper() == "GET"
        assert url.host == HOST
        assert headers["Authorization"] == f"Token {TOKEN}"


@pytest.mark.parametrize(
    ("status", "exc"),
    [(401, MistAuthError), (403, MistForbiddenError)],
)
async def test_auth_status_raises(
    client: MistClient, aioclient_mock: AiohttpClientMocker, status: int, exc: type
) -> None:
    aioclient_mock.get(f"{BASE}/api/v1/self", status=status)
    with pytest.raises(exc):
        await client.get_self()


async def test_429_raises_rate_limit_with_retry_after(
    client: MistClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/api/v1/self", status=429, headers={"Retry-After": "120"})
    with pytest.raises(MistRateLimitError) as err:
        await client.get_self()
    assert err.value.retry_after == 120


async def test_429_without_retry_after(
    client: MistClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/api/v1/self", status=429)
    with pytest.raises(MistRateLimitError) as err:
        await client.get_self()
    assert err.value.retry_after is None


async def test_500_raises_connection_error(
    client: MistClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(f"{BASE}/api/v1/self", status=500)
    with pytest.raises(MistConnectionError):
        await client.get_self()


@pytest.mark.parametrize("exc", [TimeoutError(), aiohttp.ClientConnectionError()])
async def test_network_errors_raise_connection_error(
    client: MistClient, aioclient_mock: AiohttpClientMocker, exc: Exception
) -> None:
    aioclient_mock.get(f"{BASE}/api/v1/self", exc=exc)
    with pytest.raises(MistConnectionError):
        await client.get_self()


async def test_device_stats_follows_pages(
    client: MistClient,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api, "PAGE_LIMIT", 3)
    url = f"{BASE}/api/v1/orgs/{ORG}/stats/devices"
    aioclient_mock.get(f"{url}?type=all&limit=3&page=1", json=load_fixture("device_stats_p1"))
    aioclient_mock.get(f"{url}?type=all&limit=3&page=2", json=load_fixture("device_stats_p2"))
    aioclient_mock.get(f"{url}?type=all&limit=3&page=3", json=[])

    devices = await client.get_device_stats(ORG)

    assert aioclient_mock.call_count == 3
    assert len(devices) == 6
    assert devices[0]["mac"] == "aabbcc000001"
    assert devices[-1]["mac"] == "aabbcc000006"


async def test_sites_single_short_page(
    client: MistClient,
    aioclient_mock: AiohttpClientMocker,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(api, "PAGE_LIMIT", 3)
    aioclient_mock.get(
        f"{BASE}/api/v1/orgs/{ORG}/sites?limit=3&page=1", json=load_fixture("sites")
    )
    sites = await client.get_sites(ORG)
    assert aioclient_mock.call_count == 1
    assert [s["name"] for s in sites] == ["Test Site 1", "Test Site 2"]


async def test_alarm_search_follows_next(
    client: MistClient, aioclient_mock: AiohttpClientMocker
) -> None:
    p1 = load_fixture("alarms_p1")
    # The `next` link carries search_after; register it first so the plain
    # first-page matcher (a query subset) can't swallow the second request.
    aioclient_mock.get(f"{BASE}{p1['next']}", json=load_fixture("alarms_p2"))
    aioclient_mock.get(
        f"{BASE}/api/v1/orgs/{ORG}/alarms/search?duration=7d&limit=100", json=p1
    )

    alarms = await client.search_alarms(ORG)

    assert aioclient_mock.call_count == 2
    assert "search_after" in str(aioclient_mock.mock_calls[1][1])
    assert [a["id"][-2:] for a in alarms] == ["b1", "b2", "b3", "b4", "b5"]


async def test_sle_passes_duration_and_sle(
    client: MistClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        f"{BASE}/api/v1/orgs/{ORG}/insights/sites-sle?sle=wifi&duration=1h&limit=100&page=1",
        json=load_fixture("sle_wifi"),
    )
    results = await client.get_sites_sle(ORG, "wifi")
    assert len(results) == 2
    assert results[0]["site_id"].endswith("11")


async def test_wired_count_query(
    client: MistClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        f"{BASE}/api/v1/orgs/{ORG}/wired_clients/count?distinct=site_id&duration=10m",
        json=load_fixture("wired_count"),
    )
    results = await client.count_wired_clients_by_site(ORG)
    assert results == [{"site_id": "00000000-0000-0000-0000-000000000011", "count": 7}]


def test_client_has_no_write_methods() -> None:
    """The client must stay read-only: nothing but GET may appear."""
    source = inspect.getsource(api).lower()
    for verb in (".post(", ".put(", ".delete(", ".patch(", '"post"', '"put"', '"delete"', '"patch"'):
        assert verb not in source


def test_error_messages_mask_ids() -> None:
    path = "/api/v1/orgs/00000000-0000-0000-0000-000000000001/stats/devices"
    for status in (403, 500):
        err = MistClient.error_for_status(status, path)
        assert "00000000-0000" not in str(err)
        assert "/api/v1/orgs/<id>/stats/devices" in str(err)


async def test_inventory_query_and_paging(
    client: MistClient, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(
        f"{BASE}/api/v1/orgs/{ORG}/inventory?type=ap,switch,gateway&limit=100&page=1",
        json=load_fixture("inventory"),
    )
    devices = await client.get_inventory(ORG)
    assert len(devices) == 4
    method, url, _data, _headers = aioclient_mock.mock_calls[0]
    assert url.query["type"] == "ap,switch,gateway"


async def test_site_wireless_clients_query(
    client: MistClient, aioclient_mock: AiohttpClientMocker
) -> None:
    site = "00000000-0000-0000-0000-000000000011"
    aioclient_mock.get(
        f"{BASE}/api/v1/sites/{site}/stats/clients?limit=1000",
        json=load_fixture("site_clients_1"),
    )
    rows = await client.get_site_wireless_clients(site)
    assert len(rows) == 6
    assert aioclient_mock.call_count == 1  # no paging on this endpoint
