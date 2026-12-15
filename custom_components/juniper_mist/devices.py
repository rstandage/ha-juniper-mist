"""Keep HA's device registry in step with the Mist org.

Site devices are registered here (before any hardware points at them with
via_device). Hardware devices are created by their entities; this module only
re-parents them when they move site and removes devices Mist no longer has.
Nothing is removed after a failed poll.
"""

from __future__ import annotations

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr

from .const import DOMAIN
from .coordinator import MistConfigEntry
from .entity import site_device_info, site_identifier


@callback
def async_sync_sites(hass: HomeAssistant, entry: MistConfigEntry) -> None:
    """Create/rename a device per site; drop devices for sites that are gone."""
    coordinator = entry.runtime_data.sites
    if not coordinator.last_update_success or coordinator.data is None:
        return
    registry = dr.async_get(hass)
    for site in coordinator.data.values():
        registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            **site_device_info(entry.runtime_data.org_id, site),
        )
    wanted = {site_identifier(site_id) for site_id in coordinator.data}
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        site_ids = {i for i in device.identifiers if i[0] == DOMAIN and i[1].startswith("site_")}
        if site_ids and not site_ids & wanted:
            registry.async_remove_device(device.id)


@callback
def async_sync_hardware(hass: HomeAssistant, entry: MistConfigEntry) -> None:
    """Re-parent moved hardware and drop hardware Mist no longer reports."""
    coordinator = entry.runtime_data.devices
    if not coordinator.last_update_success or coordinator.data is None:
        return
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        macs = [i[1] for i in device.identifiers if i[0] == DOMAIN and not i[1].startswith("site_")]
        if not macs:
            continue
        mist = coordinator.data.get(macs[0])
        if mist is None:
            registry.async_remove_device(device.id)
            continue
        site_device = (
            registry.async_get_device_by_identifier(
                site_identifier(mist.site_id), entry.entry_id
            )
            if mist.site_id
            else None
        )
        via = site_device.id if site_device else None
        changes = {}
        if device.via_device_id != via:
            changes["via_device_id"] = via
        if device.name != mist.name:
            changes["name"] = mist.name
        if device.sw_version != mist.version:
            changes["sw_version"] = mist.version
        if changes:
            registry.async_update_device(device.id, **changes)
