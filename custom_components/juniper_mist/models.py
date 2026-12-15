"""Typed views of Mist API responses.

No Home Assistant imports: these parsers sit next to the API client and could
move to a PyPI package with it.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Literal

DeviceType = Literal["ap", "switch", "gateway"]
AlarmStatus = Literal["open", "resolved"]

DEVICE_TYPES: frozenset[str] = frozenset({"ap", "switch", "gateway"})
WRITE_ROLES: frozenset[str] = frozenset({"admin", "write"})

SLE_METRICS: dict[str, tuple[str, ...]] = {
    "wifi": (
        "time-to-connect",
        "successful-connect",
        "coverage",
        "roaming",
        "throughput",
        "capacity",
        "ap-health",
        "ap-availability",
        "ap-redundancy",
    ),
    "wired": ("switch-health", "switch-health-v2", "switch-throughput", "switch-bandwidth"),
    "wan": ("gateway-health", "wan-link-health", "application_health"),
}


@dataclass(frozen=True)
class OrgAccess:
    """An org the token can read, and the role it holds there."""

    org_id: str
    name: str
    role: str


@dataclass(frozen=True)
class Site:
    """A Mist site."""

    id: str
    name: str


@dataclass(frozen=True)
class MistDevice:
    """An AP, switch or gateway and its current state."""

    id: str | None
    mac: str
    name: str
    type: DeviceType
    model: str | None
    serial: str | None
    version: str | None
    site_id: str | None
    connected: bool
    num_clients: int | None
    last_seen: datetime | None


@dataclass(frozen=True)
class Alarm:
    """A Mist alarm, including Marvis actions (group == "marvis")."""

    id: str
    group: str | None
    type: str | None
    severity: str | None
    site_id: str | None
    status: AlarmStatus
    timestamp: datetime | None
    last_seen: datetime | None
    devices: list[str]


def _ts(value: Any) -> datetime | None:
    """Epoch seconds -> aware UTC datetime."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return datetime.fromtimestamp(value, tz=UTC)


def parse_org_access(self_json: dict[str, Any]) -> list[OrgAccess]:
    """Return the orgs a token can read at org level, one entry per org."""
    seen: dict[str, OrgAccess] = {}
    for priv in self_json.get("privileges") or []:
        if priv.get("scope") != "org" or not priv.get("org_id"):
            continue
        org_id = priv["org_id"]
        if org_id in seen:
            continue
        name = priv.get("org_name") or priv.get("name") or org_id
        seen[org_id] = OrgAccess(org_id=org_id, name=name, role=priv.get("role", ""))
    return list(seen.values())


def is_write_capable(access: OrgAccess) -> bool:
    """True when the token could change the org (anything above read)."""
    return access.role in WRITE_ROLES


def parse_sites(raw: list[dict[str, Any]]) -> dict[str, Site]:
    """Index sites by id."""
    return {
        s["id"]: Site(id=s["id"], name=s.get("name") or s["id"])
        for s in raw
        if s.get("id")
    }


def _from_inventory(d: dict[str, Any]) -> MistDevice | None:
    if d.get("type") not in DEVICE_TYPES or not d.get("mac") or not d.get("site_id"):
        return None
    return MistDevice(
        id=d.get("id"),
        mac=d["mac"],
        name=d.get("name") or d.get("hostname") or d["mac"],
        type=d["type"],
        model=d.get("model"),
        serial=d.get("serial"),
        version=None,
        site_id=d["site_id"],
        connected=bool(d.get("connected")),
        num_clients=None,
        last_seen=None,
    )


def parse_devices(
    raw: list[dict[str, Any]], inventory: list[dict[str, Any]] | None = None
) -> dict[str, MistDevice]:
    """Index APs, switches and gateways by MAC; skip every other device type.

    `inventory` (devices assigned to a site) decides which devices exist, so a
    device Mist hasn't heard from in a while stays, shown disconnected. Stats
    fill in live detail wherever they have the device.
    """
    devices: dict[str, MistDevice] = {}
    for item in inventory or []:
        if (dev := _from_inventory(item)) is not None:
            devices[dev.mac] = dev
    for d in raw:
        dtype = d.get("type")
        mac = d.get("mac")
        if dtype not in DEVICE_TYPES or not mac:
            continue
        num_clients = d.get("num_clients") if dtype == "ap" else None
        devices[mac] = MistDevice(
            id=d.get("id"),
            mac=mac,
            name=d.get("name") or d.get("hostname") or mac,
            type=dtype,
            model=d.get("model"),
            serial=d.get("serial"),
            version=d.get("version"),
            site_id=d.get("site_id"),
            connected=d.get("status") == "connected",
            num_clients=num_clients if isinstance(num_clients, int) else None,
            last_seen=_ts(d.get("last_seen")),
        )
    return devices


def parse_alarms(raw: list[dict[str, Any]]) -> dict[str, Alarm]:
    """Index alarms by id, normalising status and the affected-device list."""
    alarms: dict[str, Alarm] = {}
    for a in raw:
        if not a.get("id"):
            continue
        status = a.get("status")
        if status is not None:
            # Marvis actions carry a status: open, resolved, validated (fixed and
            # confirmed). Only "open" is active.
            status = "open" if status == "open" else "resolved"
        else:
            # Other groups carry no status; an alarm stops being active once
            # Mist resolves it or an admin acks it.
            status = "resolved" if a.get("resolved_time") or a.get("acked") else "open"
        devices: list[str] = []
        for key in ("aps", "switches", "gateways", "hostnames"):
            for item in a.get(key) or []:
                if item not in devices:
                    devices.append(item)
        alarms[a["id"]] = Alarm(
            id=a["id"],
            group=a.get("group"),
            type=a.get("type"),
            severity=a.get("severity"),
            site_id=a.get("site_id"),
            status=status,
            timestamp=_ts(a.get("timestamp")),
            last_seen=_ts(a.get("last_seen")),
            devices=devices,
        )
    return alarms


def count_clients_by_ap(clients: list[dict[str, Any]]) -> dict[str, int]:
    """AP MAC -> wireless clients connected to it, from a site's client list."""
    counts: dict[str, int] = {}
    for c in clients:
        if ap := c.get("ap_mac"):
            counts[ap] = counts.get(ap, 0) + 1
    return counts


def parse_wired_counts(raw: list[dict[str, Any]]) -> dict[str, int]:
    """site_id -> wired clients seen in the window."""
    return {
        r["site_id"]: int(r.get("count") or 0)
        for r in raw
        if r.get("site_id")
    }


def parse_sle(raw: list[dict[str, Any]], sle: str) -> dict[str, dict[str, float | None]]:
    """site_id -> {metric: percent}, for every metric Mist returned.

    Mist reports each metric as 0..1; this returns 0..100 rounded to one
    decimal place. A null metric (no data in the window) stays None. Unknown
    metric names are kept so new Mist metrics still surface. `sle` names the
    family the results came from; it is not needed to parse them.
    """
    del sle
    out: dict[str, dict[str, float | None]] = {}
    for row in raw:
        site_id = row.get("site_id")
        if not site_id:
            continue
        metrics: dict[str, float | None] = {}
        for key, value in row.items():
            if key == "site_id" or key.startswith("num_"):
                continue
            if value is None:
                metrics[key] = None
            elif isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1:
                metrics[key] = round(float(value) * 100, 1)
        out[site_id] = metrics
    return out
