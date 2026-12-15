"""The Juniper Mist integration."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.const import CONF_API_TOKEN, CONF_HOST, Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .devices import async_sync_hardware, async_sync_sites
from .api import MistAuthError, MistClient, MistError, MistForbiddenError
from .const import CONF_ORG_ID, DEFAULT_INTERVALS, DOMAIN
from .coordinator import (
    AlarmsCoordinator,
    DevicesCoordinator,
    MistConfigEntry,
    MistRuntimeData,
    SitesCoordinator,
    SleCoordinator,
    WiredClientsCoordinator,
)
from .models import is_write_capable, parse_org_access

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: MistConfigEntry) -> bool:
    """Set up Juniper Mist from a config entry."""
    client = MistClient(
        async_get_clientsession(hass), entry.data[CONF_HOST], entry.data[CONF_API_TOKEN]
    )
    org_id: str = entry.data[CONF_ORG_ID]

    try:
        self_json = await client.get_self()
    except (MistAuthError, MistForbiddenError) as err:
        raise ConfigEntryAuthFailed("Mist rejected the API token") from err
    except MistError as err:
        raise ConfigEntryNotReady(f"Can't reach Mist: {err}") from err

    access = next((o for o in parse_org_access(self_json) if o.org_id == org_id), None)
    if access is None:
        raise ConfigEntryAuthFailed("The API token no longer has access to this org")

    write_issue = f"token_has_write_access_{entry.entry_id}"
    if is_write_capable(access):
        ir.async_create_issue(
            hass,
            DOMAIN,
            write_issue,
            is_fixable=False,
            severity=ir.IssueSeverity.WARNING,
            translation_key="token_has_write_access",
            translation_placeholders={"org": entry.title, "role": access.role},
        )
    else:
        ir.async_delete_issue(hass, DOMAIN, write_issue)

    def _make(cls, key):
        seconds = entry.options.get(f"interval_{key}")
        interval = timedelta(seconds=seconds) if seconds else DEFAULT_INTERVALS[key]
        return cls(hass, entry, client, org_id, key, interval)

    data = MistRuntimeData(
        client=client,
        org_id=org_id,
        sites=_make(SitesCoordinator, "sites"),
        devices=_make(DevicesCoordinator, "devices"),
        alarms=_make(AlarmsCoordinator, "alarms"),
        wired=_make(WiredClientsCoordinator, "wired"),
        sle=_make(SleCoordinator, "sle"),
    )

    data.alarms.sites = data.sites

    # Sites and devices are the backbone: without them there's nothing to
    # hang entities on, so setup retries until they load.
    await data.sites.async_config_entry_first_refresh()
    await data.devices.async_config_entry_first_refresh()
    # The rest may fail on their own without blocking setup; their entities
    # show unavailable until their coordinator succeeds.
    for coordinator in (data.alarms, data.wired, data.sle):
        await coordinator.async_refresh()

    entry.runtime_data = data

    # Site devices must exist before hardware points at them via via_device.
    async_sync_sites(hass, entry)
    entry.async_on_unload(data.sites.async_add_listener(lambda: async_sync_sites(hass, entry)))
    entry.async_on_unload(
        data.devices.async_add_listener(lambda: async_sync_hardware(hass, entry))
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MistConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
