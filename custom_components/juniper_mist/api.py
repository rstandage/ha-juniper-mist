"""A small, read-only async client for the Juniper Mist cloud API.

This module deliberately has no Home Assistant imports, so it can move to its
own PyPI package later. It only ever issues GET requests.
"""

from __future__ import annotations

import asyncio
import re
from typing import Any, Literal

import aiohttp
from yarl import URL

PAGE_LIMIT = 100
# /sites/{id}/stats/clients has no paging: one call, sized well past a home or
# small office.
CLIENT_LIMIT = 1000
REQUEST_TIMEOUT = aiohttp.ClientTimeout(total=30)

SleType = Literal["wifi", "wired", "wan"]

_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")


def _mask(path: str) -> str:
    """Drop ids and the query from a path so errors and logs carry no identifiers."""
    return _UUID.sub("<id>", path.split("?", 1)[0])


class MistError(Exception):
    """Base error for the Mist client."""


class MistAuthError(MistError):
    """The token was rejected (HTTP 401)."""


class MistForbiddenError(MistError):
    """The token may not read this resource (HTTP 403)."""


class MistRateLimitError(MistError):
    """The token hit Mist's rate limit (HTTP 429)."""

    def __init__(self, retry_after: int | None) -> None:
        super().__init__(f"Rate limited by Mist (retry after {retry_after}s)")
        self.retry_after = retry_after


class MistConnectionError(MistError):
    """Mist could not be reached, timed out, or returned a server error."""


class MistClient:
    """Read-only client for one Mist cloud endpoint and API token."""

    def __init__(self, session: aiohttp.ClientSession, host: str, token: str) -> None:
        self._session = session
        self._base = f"https://{host}"
        self._headers = {"Authorization": f"Token {token}", "Accept": "application/json"}

    async def _get(self, path: str, params: dict[str, Any] | None = None) -> Any:
        """GET a path (which may already carry a query string) and return JSON."""
        url = URL(f"{self._base}{path}", encoded=True)
        if params:
            url = url.update_query({k: str(v) for k, v in params.items()})
        try:
            async with self._session.get(
                url, headers=self._headers, timeout=REQUEST_TIMEOUT
            ) as resp:
                if resp.status == 429:
                    raise MistRateLimitError(_retry_after(resp.headers.get("Retry-After")))
                if resp.status >= 400:
                    raise self.error_for_status(resp.status, path)
                return await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError, asyncio.TimeoutError) as err:
            raise MistConnectionError(f"Error talking to Mist: {type(err).__name__}") from err

    @staticmethod
    def error_for_status(status: int, path: str) -> MistError:
        """The exception for an HTTP error status; the message carries no ids."""
        where = _mask(path)
        if status == 401:
            return MistAuthError("Mist rejected the API token")
        if status == 403:
            return MistForbiddenError(f"Mist denied access to {where}")
        return MistConnectionError(f"Mist returned HTTP {status} for {where}")

    async def _paged(
        self, path: str, params: dict[str, Any], results_key: str | None = None
    ) -> list[dict[str, Any]]:
        """Follow limit/page paging until a page comes back short."""
        items: list[dict[str, Any]] = []
        page = 1
        while True:
            body = await self._get(path, {**params, "limit": PAGE_LIMIT, "page": page})
            batch = body.get(results_key, []) if results_key else body
            batch = batch or []
            items.extend(batch)
            if len(batch) < PAGE_LIMIT:
                return items
            page += 1

    async def get_self(self) -> dict[str, Any]:
        """Return the token's own identity and privileges."""
        return await self._get("/api/v1/self")

    async def get_sites(self, org_id: str) -> list[dict[str, Any]]:
        """Return every site in the org."""
        return await self._paged(f"/api/v1/orgs/{org_id}/sites", {})

    async def get_device_stats(self, org_id: str) -> list[dict[str, Any]]:
        """Return stats for every AP, switch and gateway in the org."""
        return await self._paged(f"/api/v1/orgs/{org_id}/stats/devices", {"type": "all"})

    async def get_inventory(self, org_id: str) -> list[dict[str, Any]]:
        """Return every AP, switch and gateway assigned to a site in the org.

        Inventory is the authority on which devices exist; stats only cover
        devices Mist has heard from recently.
        """
        return await self._paged(
            f"/api/v1/orgs/{org_id}/inventory", {"type": "ap,switch,gateway"}
        )

    async def get_site_wireless_clients(self, site_id: str) -> list[dict[str, Any]]:
        """Return the wireless clients connected to a site right now.

        Org-level device stats carry no per-AP client count, and the site-level
        `num_clients` disagrees with the client list, so counts come from here.
        """
        return list(
            await self._get(f"/api/v1/sites/{site_id}/stats/clients", {"limit": CLIENT_LIMIT})
            or []
        )

    async def search_alarms(self, org_id: str) -> list[dict[str, Any]]:
        """Return all alarms from the last 7 days, following `next` links."""
        body = await self._get(
            f"/api/v1/orgs/{org_id}/alarms/search",
            {"duration": "7d", "limit": PAGE_LIMIT},
        )
        results: list[dict[str, Any]] = list(body.get("results") or [])
        while next_path := body.get("next"):
            body = await self._get(next_path)
            results.extend(body.get("results") or [])
        return results

    async def count_wired_clients_by_site(self, org_id: str) -> list[dict[str, Any]]:
        """Return wired clients seen in the last 10 minutes, counted per site."""
        body = await self._get(
            f"/api/v1/orgs/{org_id}/wired_clients/count",
            {"distinct": "site_id", "duration": "10m"},
        )
        return list(body.get("results") or [])

    async def get_sites_sle(self, org_id: str, sle: SleType) -> list[dict[str, Any]]:
        """Return per-site SLE metrics for the last hour."""
        return await self._paged(
            f"/api/v1/orgs/{org_id}/insights/sites-sle",
            {"sle": sle, "duration": "1h"},
            results_key="results",
        )


def _retry_after(value: str | None) -> int | None:
    """Parse a Retry-After header given in seconds."""
    if value is None:
        return None
    try:
        return int(value)
    except ValueError:
        return None
