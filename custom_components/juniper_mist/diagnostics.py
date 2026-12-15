"""Diagnostics for Juniper Mist, redacted so they can go in a public issue.

Every identifier is removed: the token, org/site/device/alarm ids, MACs,
serials, IPs, names and hostnames. Site ids are replaced with stable aliases
(site_1, site_2, ...) so the per-site data sets still line up with each other.
"""

from __future__ import annotations

import dataclasses
from datetime import datetime
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_API_TOKEN
from homeassistant.core import HomeAssistant

from .coordinator import MistConfigEntry

TO_REDACT = {
    CONF_API_TOKEN,
    "org_id",
    "id",
    "mac",
    "serial",
    "ip",
    "ext_ip",
    "hostname",
    "hostnames",
    "name",
    "email",
    "devices",
    "aps",
    "switches",
    "gateways",
}


def _plain(value: Any) -> Any:
    """Dataclasses -> dicts, datetimes -> ISO strings, recursively."""
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return {f.name: _plain(getattr(value, f.name)) for f in dataclasses.fields(value)}
    if isinstance(value, dict):
        return {k: _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, datetime):
        return value.isoformat()
    return value


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: MistConfigEntry
) -> dict[str, Any]:
    """Return redacted diagnostics for a config entry."""
    data = entry.runtime_data
    aliases: dict[str, str] = {}

    def alias(site_id: str | None) -> str | None:
        if site_id is None:
            return None
        if site_id not in aliases:
            aliases[site_id] = f"site_{len(aliases) + 1}"
        return aliases[site_id]

    for site_id in sorted((data.sites.data or {}), key=lambda s: data.sites.data[s].name):
        alias(site_id)

    def with_site_alias(item: dict[str, Any]) -> dict[str, Any]:
        if "site_id" in item:
            item = {**item, "site_id": alias(item["site_id"])}
        return async_redact_data(item, TO_REDACT)

    sites = {alias(sid): with_site_alias(_plain(s)) for sid, s in (data.sites.data or {}).items()}
    devices = {
        f"device_{n}": with_site_alias(_plain(d))
        for n, d in enumerate((data.devices.data or {}).values(), start=1)
    }
    alarms = [with_site_alias(_plain(a)) for a in (data.alarms.data or {}).values()]
    wired = {alias(sid): count for sid, count in (data.wired.data or {}).items()}
    sle = {alias(sid): metrics for sid, metrics in (data.sle.data or {}).items()}

    def coordinator(c: Any, payload: Any) -> dict[str, Any]:
        return {
            "last_update_success": c.last_update_success,
            "update_interval": str(c.update_interval),
            "last_exception": repr(c.last_exception) if c.last_exception else None,
            "data": payload if c.data is not None else None,
        }

    return {
        "entry": {
            "data": async_redact_data(dict(entry.data), TO_REDACT),
            "options": dict(entry.options),
        },
        "coordinators": {
            "sites": coordinator(data.sites, sites),
            "devices": coordinator(data.devices, devices),
            "alarms": coordinator(data.alarms, alarms),
            "wired": coordinator(data.wired, wired),
            "sle": coordinator(data.sle, sle),
        },
    }
