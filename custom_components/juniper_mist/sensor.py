"""Sensors for Juniper Mist."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import MistConfigEntry
from .entity import MistHardwareEntity
from .models import MistDevice

PARALLEL_UPDATES = 0


@dataclass(frozen=True, kw_only=True)
class MistHardwareSensorDescription(SensorEntityDescription):
    """Describes a hardware sensor and which device types get it."""

    value_fn: Callable[[MistDevice], int | datetime | None]
    device_types: frozenset[str]


HARDWARE_SENSORS: tuple[MistHardwareSensorDescription, ...] = (
    MistHardwareSensorDescription(
        key="clients",
        translation_key="clients",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: d.num_clients,
        device_types=frozenset({"ap"}),
    ),
    MistHardwareSensorDescription(
        key="last_seen",
        translation_key="last_seen",
        device_class=SensorDeviceClass.TIMESTAMP,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=lambda d: d.last_seen,
        device_types=frozenset({"ap", "switch", "gateway"}),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: MistConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add hardware sensors now and for hardware that appears later."""
    devices = entry.runtime_data.devices
    known_hw: set[str] = set()

    @callback
    def _add_hardware() -> None:
        data = devices.data or {}
        if devices.last_update_success:
            known_hw.intersection_update(data)
        new = [mac for mac in data if mac not in known_hw]
        if not new:
            return
        known_hw.update(new)
        async_add_entities(
            MistHardwareSensor(devices, mac, description)
            for mac in new
            for description in HARDWARE_SENSORS
            if data[mac].type in description.device_types
        )

    _add_hardware()
    entry.async_on_unload(devices.async_add_listener(_add_hardware))


class MistHardwareSensor(MistHardwareEntity, SensorEntity):
    """A value read from a device's Mist stats."""

    entity_description: MistHardwareSensorDescription

    @property
    def native_value(self) -> int | datetime | None:
        device = self.device
        return self.entity_description.value_fn(device) if device else None
