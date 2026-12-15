"""Sensors for Juniper Mist."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, EntityCategory
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import ALARM_ATTR_CAP
from .coordinator import (
    AlarmsCoordinator,
    DevicesCoordinator,
    MistConfigEntry,
    MistCoordinator,
    SleCoordinator,
    WiredClientsCoordinator,
)
from .entity import MistHardwareEntity, site_identifier
from .models import SLE_METRICS, Alarm, MistDevice

KNOWN_SLE_METRICS: frozenset[str] = frozenset(m for ms in SLE_METRICS.values() for m in ms)
# Active alerts leave out info-level alarms (device restarts and the like).
ALERT_SEVERITIES: frozenset[str] = frozenset({"warn", "critical"})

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
        # Changes on every poll while a device is up; opt in if you want it.
        entity_registry_enabled_default=False,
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

    data = entry.runtime_data
    known_sites: set[str] = set()

    @callback
    def _add_site_sensors() -> None:
        sites = data.sites.data or {}
        if data.sites.last_update_success:
            # A removed site's device (and sensors) are gone; let it come back.
            known_sites.intersection_update(sites)
        new = [site_id for site_id in sites if site_id not in known_sites]
        if not new:
            return
        known_sites.update(new)
        entities: list[SensorEntity] = []
        for site_id in new:
            entities += [
                MistWirelessClientsSensor(data.devices, data.org_id, site_id, "wireless_clients"),
                MistWiredClientsSensor(data.wired, data.org_id, site_id, "wired_clients"),
                MistAlarmCountSensor(data.alarms, data.org_id, site_id, "active_alerts"),
                MistAlarmCountSensor(data.alarms, data.org_id, site_id, "marvis_actions"),
            ]
        async_add_entities(entities)

    _add_site_sensors()
    entry.async_on_unload(data.sites.async_add_listener(_add_site_sensors))

    known_sle: set[tuple[str, str]] = set()

    @callback
    def _add_sle_sensors() -> None:
        sites = data.sites.data or {}
        if data.sites.last_update_success:
            known_sle.intersection_update({k for k in known_sle if k[0] in sites})
        new = [
            (site_id, metric)
            for site_id, metrics in (data.sle.data or {}).items()
            if site_id in sites  # wait for the site device; it carries the name
            for metric in metrics
            if (site_id, metric) not in known_sle
        ]
        if not new:
            return
        known_sle.update(new)
        async_add_entities(
            MistSleSensor(data.sle, data.org_id, site_id, metric) for site_id, metric in new
        )

    _add_sle_sensors()
    entry.async_on_unload(data.sle.async_add_listener(_add_sle_sensors))
    entry.async_on_unload(data.sites.async_add_listener(_add_sle_sensors))


class MistHardwareSensor(MistHardwareEntity, SensorEntity):
    """A value read from a device's Mist stats."""

    entity_description: MistHardwareSensorDescription

    @property
    def native_value(self) -> int | datetime | None:
        device = self.device
        return self.entity_description.value_fn(device) if device else None


class MistSiteSensor[C: MistCoordinator](CoordinatorEntity[C], SensorEntity):
    """A sensor on a Mist site's device, fed by one coordinator."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: C, org_id: str, site_id: str, key: str) -> None:
        super().__init__(coordinator)
        self._site_id = site_id
        self._attr_unique_id = f"{org_id}_{site_id}_{key}"
        self._attr_device_info = DeviceInfo(identifiers={site_identifier(site_id)})


class MistWirelessClientsSensor(MistSiteSensor[DevicesCoordinator]):
    """Clients on the site's APs right now (sum of each AP's own count)."""

    _attr_translation_key = "wireless_clients"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int | None:
        aps = [
            d
            for d in (self.coordinator.data or {}).values()
            if d.type == "ap" and d.site_id == self._site_id
        ]
        known = [d.num_clients for d in aps if d.num_clients is not None]
        if not known:
            return None
        return sum(known)


class MistWiredClientsSensor(MistSiteSensor[WiredClientsCoordinator]):
    """Wired clients Mist saw at the site in the last 10 minutes."""

    _attr_translation_key = "wired_clients"
    _attr_state_class = SensorStateClass.MEASUREMENT

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return self.coordinator.data.get(self._site_id, 0)


def _alarm_attr(alarm: Alarm) -> dict[str, Any]:
    return {
        "type": alarm.type,
        "severity": alarm.severity,
        "group": alarm.group,
        "devices": alarm.devices,
        "timestamp": alarm.timestamp.isoformat() if alarm.timestamp else None,
    }


class MistAlarmCountSensor(MistSiteSensor[AlarmsCoordinator]):
    """Open alarms at the site: Marvis actions, or warn/critical alarms of every other group."""

    _attr_state_class = SensorStateClass.MEASUREMENT
    # The lists can run to a few KB; keep them out of the recorder.
    _unrecorded_attributes = frozenset({"alerts", "actions"})

    def __init__(self, coordinator: AlarmsCoordinator, org_id: str, site_id: str, key: str) -> None:
        super().__init__(coordinator, org_id, site_id, key)
        self._marvis = key == "marvis_actions"
        self._attr_translation_key = key
        self._list_key = "actions" if self._marvis else "alerts"

    def _open(self) -> list[Alarm]:
        alarms = [
            a
            for a in (self.coordinator.data or {}).values()
            if a.site_id == self._site_id
            and a.status == "open"
            and (a.group == "marvis") == self._marvis
            and (self._marvis or a.severity in ALERT_SEVERITIES)
        ]
        return sorted(
            alarms,
            key=lambda a: a.timestamp.timestamp() if a.timestamp else float("-inf"),
            reverse=True,
        )

    @property
    def native_value(self) -> int | None:
        if self.coordinator.data is None:
            return None
        return len(self._open())

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        if self.coordinator.data is None:
            return None
        return {self._list_key: [_alarm_attr(a) for a in self._open()[:ALARM_ATTR_CAP]]}


class MistSleSensor(MistSiteSensor[SleCoordinator]):
    """One SLE metric for one site, as a percentage."""

    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: SleCoordinator, org_id: str, site_id: str, metric: str) -> None:
        super().__init__(coordinator, org_id, site_id, f"sle_{metric}")
        self._metric = metric
        if metric in KNOWN_SLE_METRICS:
            self._attr_translation_key = "sle_" + metric.replace("-", "_")
        else:
            self._attr_name = "SLE " + metric.replace("-", " ").replace("_", " ")

    @property
    def native_value(self) -> float | None:
        return (self.coordinator.data or {}).get(self._site_id, {}).get(self._metric)
