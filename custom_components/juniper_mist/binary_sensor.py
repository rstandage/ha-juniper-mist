"""Binary sensors for Juniper Mist hardware."""

from __future__ import annotations

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import MistConfigEntry
from .entity import MistHardwareEntity

PARALLEL_UPDATES = 0

CONNECTIVITY = BinarySensorEntityDescription(
    key="connectivity",
    device_class=BinarySensorDeviceClass.CONNECTIVITY,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MistConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add a connectivity sensor per AP, switch and gateway, now and as they appear."""
    coordinator = entry.runtime_data.devices
    known: set[str] = set()

    @callback
    def _add_new() -> None:
        data = coordinator.data or {}
        if coordinator.last_update_success:
            known.intersection_update(data)  # let a removed device come back later
        new = [mac for mac in data if mac not in known]
        if not new:
            return
        known.update(new)
        async_add_entities(MistConnectivitySensor(coordinator, mac, CONNECTIVITY) for mac in new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class MistConnectivitySensor(MistHardwareEntity, BinarySensorEntity):
    """Connected/disconnected as Mist reports it."""

    @property
    def is_on(self) -> bool | None:
        device = self.device
        return device.connected if device else None
