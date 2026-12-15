"""One DataUpdateCoordinator per Mist data set, each on its own interval."""

from __future__ import annotations

import logging
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import (
    MistAuthError,
    MistClient,
    MistError,
    MistForbiddenError,
    MistRateLimitError,
)
from .const import DOMAIN, EVENT_ALARM
from .events import diff_alarms, event_data
from .models import (
    Alarm,
    MistDevice,
    Site,
    count_clients_by_ap,
    parse_alarms,
    parse_devices,
    parse_sites,
    parse_sle,
    parse_wired_counts,
)

_LOGGER = logging.getLogger(__name__)

DATA_SET_LABELS: dict[str, str] = {
    "sites": "sites",
    "devices": "device stats",
    "alarms": "alarms",
    "wired": "wired clients",
    "sle": "SLE insights",
}

SLE_TYPES = ("wifi", "wired", "wan")


class MistCoordinator[T](DataUpdateCoordinator[T]):
    """Shared error handling: each data set fails on its own."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: MistClient,
        org_id: str,
        key: str,
        interval: timedelta,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {key}",
            update_interval=interval,
            always_update=False,
        )
        self.client = client
        self.org_id = org_id
        self.key = key

    @property
    def _forbidden_issue_id(self) -> str:
        return f"forbidden_{self.key}_{self.config_entry.entry_id}"

    async def _fetch(self) -> T:
        raise NotImplementedError

    async def _async_update_data(self) -> T:
        try:
            data = await self._fetch()
        except MistAuthError as err:
            raise ConfigEntryAuthFailed("Mist rejected the API token") from err
        except MistForbiddenError as err:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self._forbidden_issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.WARNING,
                translation_key="forbidden",
                translation_placeholders={
                    "data_set": DATA_SET_LABELS.get(self.key, self.key),
                },
            )
            raise UpdateFailed(f"Mist denied access to {self.key}") from err
        except MistRateLimitError as err:
            raise UpdateFailed(
                f"Mist rate limit hit fetching {self.key}", retry_after=err.retry_after
            ) from err
        except MistError as err:
            raise UpdateFailed(f"Error fetching {self.key} from Mist: {err}") from err
        ir.async_delete_issue(self.hass, DOMAIN, self._forbidden_issue_id)
        return data


class SitesCoordinator(MistCoordinator[dict[str, Site]]):
    async def _fetch(self) -> dict[str, Site]:
        return parse_sites(await self.client.get_sites(self.org_id))


class DevicesCoordinator(MistCoordinator[dict[str, MistDevice]]):
    async def _fetch(self) -> dict[str, MistDevice]:
        stats = await self.client.get_device_stats(self.org_id)
        inventory = await self.client.get_inventory(self.org_id)
        devices = parse_devices(stats, inventory)

        # Client counts: one call per site with a connected AP.
        ap_sites = sorted(
            {d.site_id for d in devices.values() if d.type == "ap" and d.connected and d.site_id}
        )
        counts: dict[str, int] = {}
        counted: set[str] = set()
        for site_id in ap_sites:
            try:
                rows = await self.client.get_site_wireless_clients(site_id)
            except MistForbiddenError as err:
                _LOGGER.debug("No access to wireless clients at a site: %s", err)
                continue
            counts.update(count_clients_by_ap(rows))
            counted.add(site_id)
        for mac, dev in devices.items():
            if dev.type == "ap":
                known = dev.connected and dev.site_id in counted
                devices[mac] = replace(dev, num_clients=counts.get(mac, 0) if known else None)
        return devices


class AlarmsCoordinator(MistCoordinator[dict[str, Alarm]]):
    """Alarms (incl. Marvis actions); fires juniper_mist_alarm on open/resolve."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        # Last successful poll. None until the first success, so startup (and
        # recovery after alarms never loaded) sets a baseline without events.
        self._baseline: dict[str, Alarm] | None = None
        self.sites: SitesCoordinator | None = None

    async def _fetch(self) -> dict[str, Alarm]:
        return parse_alarms(await self.client.search_alarms(self.org_id))

    async def _async_update_data(self) -> dict[str, Alarm]:
        current = await super()._async_update_data()  # raises on failure: baseline kept
        site_names = {sid: s.name for sid, s in ((self.sites.data if self.sites else None) or {}).items()}
        for action, alarm in diff_alarms(self._baseline, current):
            self.hass.bus.async_fire(
                EVENT_ALARM, event_data(action, alarm, site_names.get(alarm.site_id or ""))
            )
        self._baseline = current
        return current


class WiredClientsCoordinator(MistCoordinator[dict[str, int]]):
    async def _fetch(self) -> dict[str, int]:
        return parse_wired_counts(await self.client.count_wired_clients_by_site(self.org_id))


class SleCoordinator(MistCoordinator[dict[str, dict[str, float | None]]]):
    """Fetches Wi-Fi, wired and WAN SLEs; one forbidden family doesn't sink the rest."""

    async def _fetch(self) -> dict[str, dict[str, float | None]]:
        merged: dict[str, dict[str, float | None]] = {}
        forbidden: list[MistForbiddenError] = []
        for sle in SLE_TYPES:
            try:
                rows: list[dict[str, Any]] = await self.client.get_sites_sle(self.org_id, sle)
            except MistForbiddenError as err:
                _LOGGER.debug("No access to %s SLE for this org: %s", sle, err)
                forbidden.append(err)
                continue
            for site_id, metrics in parse_sle(rows, sle).items():
                merged.setdefault(site_id, {}).update(metrics)
        if len(forbidden) == len(SLE_TYPES):
            raise forbidden[0]
        return merged


@dataclass
class MistRuntimeData:
    """Everything a loaded config entry holds."""

    client: MistClient
    org_id: str
    sites: SitesCoordinator
    devices: DevicesCoordinator
    alarms: AlarmsCoordinator
    wired: WiredClientsCoordinator
    sle: SleCoordinator


type MistConfigEntry = ConfigEntry[MistRuntimeData]
