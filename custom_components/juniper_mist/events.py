"""Turn successive alarm polls into opened/resolved transitions."""

from __future__ import annotations

from typing import Any, Literal

from .models import Alarm

Transition = tuple[Literal["opened", "resolved"], Alarm]


def diff_alarms(
    previous: dict[str, Alarm] | None, current: dict[str, Alarm]
) -> list[Transition]:
    """Compare two polls.

    `previous is None` means there is no baseline yet (startup, or alarms have
    never loaded): nothing fires. An alarm that simply disappears from the
    search window fires nothing; only an observed status flip does.
    """
    if previous is None:
        return []
    changes: list[Transition] = []
    for alarm_id, alarm in current.items():
        before = previous.get(alarm_id)
        if alarm.status == "open" and (before is None or before.status == "resolved"):
            changes.append(("opened", alarm))
        elif alarm.status == "resolved" and before is not None and before.status == "open":
            changes.append(("resolved", alarm))
    return changes


def event_data(action: str, alarm: Alarm, site_name: str | None) -> dict[str, Any]:
    """The payload of a juniper_mist_alarm event."""
    return {
        "action": action,
        "alarm_id": alarm.id,
        "group": alarm.group,
        "type": alarm.type,
        "severity": alarm.severity,
        "site_id": alarm.site_id,
        "site_name": site_name,
        "devices": list(alarm.devices),
    }
