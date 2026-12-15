"""Device info and base entities for Juniper Mist."""

from __future__ import annotations

from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import (
    CONNECTION_NETWORK_MAC,
    DeviceEntryType,
    DeviceInfo,
    format_mac,
)
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN
from .coordinator import DevicesCoordinator
from .models import MistDevice, Site


def site_identifier(site_id: str) -> tuple[str, str]:
    return (DOMAIN, f"site_{site_id}")


def site_device_info(site: Site) -> DeviceInfo:
    """The HA device that stands for one Mist site."""
    return DeviceInfo(
        identifiers={site_identifier(site.id)},
        name=site.name,
        manufacturer="Juniper Mist",
        model="Site",
        entry_type=DeviceEntryType.SERVICE,
    )


def hardware_device_info(dev: MistDevice, via_device_id: str | None = None) -> DeviceInfo:
    """The HA device for an AP, switch or gateway, linked to its site's device."""
    info = DeviceInfo(
        identifiers={(DOMAIN, dev.mac)},
        connections={(CONNECTION_NETWORK_MAC, format_mac(dev.mac))},
        name=dev.name,
        manufacturer="Juniper",
        model=dev.model,
        sw_version=dev.version,
        serial_number=dev.serial,
    )
    if via_device_id:
        info["via_device_id"] = via_device_id
    return info


class MistHardwareEntity(CoordinatorEntity[DevicesCoordinator]):
    """An entity belonging to one Mist AP, switch or gateway."""

    _attr_has_entity_name = True

    def __init__(
        self, coordinator: DevicesCoordinator, mac: str, description: EntityDescription
    ) -> None:
        super().__init__(coordinator)
        self.entity_description = description
        self._mac = mac
        self._attr_unique_id = f"{mac}_{description.key}"
        dev = coordinator.data[mac]
        via = None
        if dev.site_id:
            site_device = dr.async_get(coordinator.hass).async_get_device_by_identifier(
                site_identifier(dev.site_id), coordinator.config_entry.entry_id
            )
            via = site_device.id if site_device else None
        self._attr_device_info = hardware_device_info(dev, via)

    @property
    def device(self) -> MistDevice | None:
        return (self.coordinator.data or {}).get(self._mac)

    @property
    def available(self) -> bool:
        return super().available and self.device is not None
