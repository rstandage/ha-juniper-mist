"""Tests for the Mist response parsers."""

from __future__ import annotations

from datetime import UTC, datetime

from custom_components.juniper_mist.models import (
    count_clients_by_ap,
    SLE_METRICS,
    OrgAccess,
    is_write_capable,
    parse_alarms,
    parse_devices,
    parse_org_access,
    parse_sites,
    parse_sle,
    parse_wired_counts,
)

from .conftest import load_fixture

ORG = "00000000-0000-0000-0000-000000000001"
S1 = "00000000-0000-0000-0000-000000000011"
S2 = "00000000-0000-0000-0000-000000000012"


def _all_devices() -> list[dict]:
    return load_fixture("device_stats_p1") + load_fixture("device_stats_p2")


def _all_alarms() -> list[dict]:
    return load_fixture("alarms_p1")["results"] + load_fixture("alarms_p2")["results"]


def test_parse_org_access_user_token_drops_site_scope() -> None:
    assert parse_org_access(load_fixture("self_user")) == [
        OrgAccess(org_id=ORG, name="Test Org", role="read")
    ]


def test_parse_org_access_org_token() -> None:
    assert parse_org_access(load_fixture("self_org_token")) == [
        OrgAccess(org_id=ORG, name="Test Org", role="read")
    ]


def test_parse_org_access_dedupes_and_uses_org_name() -> None:
    self_json = {
        "privileges": [
            {"scope": "org", "org_id": ORG, "org_name": "Named Org", "role": "read"},
            {"scope": "org", "org_id": ORG, "name": "Named Org", "role": "read"},
        ]
    }
    assert parse_org_access(self_json) == [OrgAccess(ORG, "Named Org", "read")]


def test_parse_org_access_site_only_is_empty() -> None:
    self_json = {"privileges": [{"scope": "site", "org_id": ORG, "site_id": S1, "role": "read"}]}
    assert parse_org_access(self_json) == []
    assert parse_org_access({}) == []


def test_is_write_capable() -> None:
    assert is_write_capable(OrgAccess(ORG, "o", "admin"))
    assert is_write_capable(OrgAccess(ORG, "o", "write"))
    assert not is_write_capable(OrgAccess(ORG, "o", "read"))
    assert not is_write_capable(OrgAccess(ORG, "o", "helpdesk"))


def test_parse_sites() -> None:
    sites = parse_sites(load_fixture("sites"))
    assert set(sites) == {S1, S2}
    assert sites[S1].name == "Test Site 1"


def test_parse_devices_skips_unknown_types() -> None:
    devices = parse_devices(_all_devices())
    assert set(devices) == {"aabbcc000001", "aabbcc000002", "aabbcc000003", "aabbcc000004"}
    assert devices["aabbcc000001"].type == "ap"
    assert devices["aabbcc000002"].type == "switch"
    assert devices["aabbcc000003"].type == "gateway"


def test_parse_devices_fields() -> None:
    ap = parse_devices(_all_devices())["aabbcc000001"]
    assert ap.name == "test-ap-1"
    assert ap.model == "AP45"
    assert ap.serial == "TEST-SERIAL-01"
    assert ap.version == "0.14.29000"
    assert ap.site_id == S1
    assert ap.connected is True
    assert ap.num_clients is None  # org stats carry no client count
    assert ap.last_seen == datetime.fromtimestamp(1765790000, tz=UTC)
    gw = parse_devices(_all_devices())["aabbcc000003"]
    assert gw.connected is False
    assert gw.num_clients is None


def test_parse_devices_missing_fields_are_none() -> None:
    ap2 = parse_devices(_all_devices())["aabbcc000004"]
    assert ap2.num_clients is None
    assert ap2.last_seen is None
    assert ap2.version is None


def test_parse_devices_name_falls_back_to_hostname_then_mac() -> None:
    devices = parse_devices(
        [
            {"mac": "aabbcc000010", "type": "switch", "hostname": "sw-host", "site_id": S1},
            {"mac": "aabbcc000011", "type": "ap", "site_id": S1},
        ]
    )
    assert devices["aabbcc000010"].name == "sw-host"
    assert devices["aabbcc000011"].name == "aabbcc000011"
    assert devices["aabbcc000011"].connected is False


def test_parse_alarms_devices_and_status_fallback() -> None:
    alarms = parse_alarms(_all_alarms())
    assert len(alarms) == 5
    b1 = alarms["00000000-0000-0000-0000-0000000000b1"]
    assert (b1.group, b1.type, b1.severity, b1.status) == ("marvis", "bad_cable", "warn", "open")
    assert b1.site_id == S1
    assert b1.devices == ["aabbcc000002"]
    assert b1.timestamp == datetime.fromtimestamp(1765780000, tz=UTC)
    # no status, resolved_time set -> resolved; switches + hostnames deduped
    b4 = alarms["00000000-0000-0000-0000-0000000000b4"]
    assert b4.status == "resolved"
    assert b4.devices == ["aabbcc000002", "test-switch-1"]
    assert b4.last_seen is None
    # no status, no resolved_time -> open; no device lists -> []
    b5 = alarms["00000000-0000-0000-0000-0000000000b5"]
    assert b5.status == "open"
    assert b5.devices == []


def test_parse_wired_counts() -> None:
    assert parse_wired_counts(load_fixture("wired_count")["results"]) == {S1: 7}


def test_sle_metrics_constant() -> None:
    assert SLE_METRICS["wifi"] == (
        "time-to-connect",
        "successful-connect",
        "coverage",
        "roaming",
        "throughput",
        "capacity",
        "ap-health",
        "ap-availability",
        "ap-redundancy",
    )
    assert SLE_METRICS["wired"] == ("switch-health", "switch-health-v2", "switch-throughput", "switch-bandwidth")
    assert SLE_METRICS["wan"] == ("gateway-health", "wan-link-health", "application_health")


def test_parse_sle_percent_null_and_unknown_key() -> None:
    sle = parse_sle(load_fixture("sle_wifi")["results"], "wifi")
    assert sle[S1]["successful-connect"] == 95.4
    assert sle[S1]["roaming"] == 100.0
    assert isinstance(sle[S1]["roaming"], float)  # integer 1 from Mist still reads as 100.0
    assert sle[S1]["new-metric"] == 50.0
    assert "num_aps" not in sle[S1]
    assert "num_clients" not in sle[S1]
    assert "site_id" not in sle[S1]
    assert sle[S2]["coverage"] is None
    assert sle[S2]["roaming"] is None


def test_parse_sle_wan() -> None:
    sle = parse_sle(load_fixture("sle_wan")["results"], "wan")
    assert sle == {S2: {"gateway-health": 100.0, "wan-link-health": 99.9, "application_health": 82.5}}


def test_parse_alarms_acked_without_status_is_resolved() -> None:
    alarms = parse_alarms(
        [
            {"id": "x1", "group": "infrastructure", "type": "device_down", "acked": True, "timestamp": 1},
            {"id": "x2", "group": "infrastructure", "type": "device_down", "acked": False, "timestamp": 1},
            {"id": "x3", "group": "marvis", "type": "bad_cable", "status": "open", "acked": True, "timestamp": 1},
        ]
    )
    assert alarms["x1"].status == "resolved"
    assert alarms["x2"].status == "open"
    assert alarms["x3"].status == "open"  # an explicit status always wins


def test_parse_devices_inventory_keeps_devices_missing_from_stats() -> None:
    stats = [d for d in _all_devices() if d["mac"] != "aabbcc000004"]
    devices = parse_devices(stats, load_fixture("inventory"))
    ap2 = devices["aabbcc000004"]
    assert ap2.name == "test-ap-2"
    assert ap2.site_id == S2
    assert ap2.connected is True  # from inventory
    assert ap2.num_clients is None
    assert ap2.last_seen is None
    # stats still win where present
    assert devices["aabbcc000001"].last_seen is not None
    assert devices["aabbcc000001"].version == "0.14.29000"


def test_parse_devices_inventory_drops_unassigned() -> None:
    inventory = load_fixture("inventory") + [
        {"mac": "aabbcc000009", "type": "ap", "model": "AP45", "site_id": None, "connected": False}
    ]
    assert "aabbcc000009" not in parse_devices([], inventory)


def test_count_clients_by_ap() -> None:
    counts = count_clients_by_ap(load_fixture("site_clients_1") + [{"mac": "x"}])
    assert counts == {"aabbcc000001": 5, "aabbcc0000ff": 1}


def test_parse_alarms_any_explicit_status_but_open_is_not_active() -> None:
    alarms = parse_alarms(
        [
            {"id": "m1", "group": "marvis", "type": "authentication_failure", "status": "validated"},
            {"id": "m2", "group": "marvis", "type": "bad_cable", "status": "open"},
            {"id": "m3", "group": "marvis", "type": "bad_cable", "status": "resolved"},
        ]
    )
    assert alarms["m1"].status == "resolved"
    assert alarms["m2"].status == "open"
    assert alarms["m3"].status == "resolved"
