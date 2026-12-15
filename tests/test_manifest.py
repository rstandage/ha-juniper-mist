"""Manifest sanity checks."""

import json
from pathlib import Path

MANIFEST = (
    Path(__file__).parents[1] / "custom_components" / "juniper_mist" / "manifest.json"
)


def test_manifest_fields() -> None:
    manifest = json.loads(MANIFEST.read_text())
    assert manifest["domain"] == "juniper_mist"
    assert manifest["version"] == "0.1.0"
    assert manifest["iot_class"] == "cloud_polling"
    assert manifest["config_flow"] is True
    assert manifest["requirements"] == []
    assert manifest["integration_type"] == "hub"
