"""Constants for the Juniper Mist integration."""

from __future__ import annotations

from datetime import timedelta
from typing import Final

from homeassistant.const import CONF_API_TOKEN, CONF_HOST

DOMAIN: Final = "juniper_mist"
EVENT_ALARM: Final = "juniper_mist_alarm"

CONF_ORG_ID: Final = "org_id"

# Mist cloud API endpoints, label -> host, in Mist's own order.
REGIONS: Final[dict[str, str]] = {
    "Global 01": "api.mist.com",
    "Global 02": "api.gc1.mist.com",
    "Global 03": "api.ac2.mist.com",
    "Global 04": "api.gc2.mist.com",
    "Global 05": "api.gc4.mist.com",
    "EMEA 01": "api.eu.mist.com",
    "EMEA 02": "api.gc3.mist.com",
    "EMEA 03": "api.ac6.mist.com",
    "EMEA 04": "api.gc6.mist.com",
    "APAC 01": "api.ac5.mist.com",
    "APAC 02": "api.gc5.mist.com",
    "APAC 03": "api.gc7.mist.com",
}

DEFAULT_INTERVALS: Final[dict[str, timedelta]] = {
    "sites": timedelta(minutes=60),
    "devices": timedelta(seconds=90),
    "alarms": timedelta(seconds=90),
    "wired": timedelta(minutes=5),
    "sle": timedelta(minutes=15),
}
MIN_INTERVAL: Final = timedelta(seconds=60)

ALARM_ATTR_CAP: Final = 20

SLE_DURATION: Final = "1h"
ALARM_DURATION: Final = "7d"
WIRED_DURATION: Final = "10m"

__all__ = [
    "ALARM_ATTR_CAP",
    "ALARM_DURATION",
    "CONF_API_TOKEN",
    "CONF_HOST",
    "CONF_ORG_ID",
    "DEFAULT_INTERVALS",
    "DOMAIN",
    "EVENT_ALARM",
    "MIN_INTERVAL",
    "REGIONS",
    "SLE_DURATION",
    "WIRED_DURATION",
]
