"""Tests of putting the snapshot together."""

from typing import Any

from custom_components.lupusec2ha.api.models import Panel
from custom_components.lupusec2ha.api.snapshot import build_snapshot

from .fake_panel import (
    IR_ID,
    NUKI_ID,
    THERMOSTAT_ID,
    default_ir_devices,
    default_sensors,
)

ROWS: dict[str, dict[str, Any]] = {
    row["id"]: row for row in default_sensors() + default_ir_devices()
}


def test_devices_are_keyed_by_stable_id() -> None:
    snapshot = build_snapshot({}, ROWS, {}, None)

    assert snapshot.panel == Panel(modes={1: None, 2: None})
    assert set(snapshot.devices) == {
        "1-001-04",
        "1-002-54",
        "1-003-48",
        "1-004-74",
        "1-005-76",
        "1-006-79",
        "1-007-57",
        "1-008-52",
        "1-008-52-a1",
    }
    assert all(key == device.id for key, device in snapshot.devices.items())
    appliance = snapshot.devices["1-008-52-a1"]
    assert (appliance.panel_id, appliance.parent_id) == (IR_ID, "1-008-52")


def test_form_data_is_added_but_does_not_replace_newer_rows() -> None:
    forms = {THERMOSTAT_ID: {"thermo_offset": "-10", "name": "Old Name"}}

    device = build_snapshot({}, ROWS, forms, None).devices["1-006-79"]

    assert device.values["thermo_offset"] == -1
    assert device.name == "Test Thermostat"


def test_reachability_of_the_nuki() -> None:
    assert (
        "reachable" not in build_snapshot({}, ROWS, {}, None).devices["1-007-57"].values
    )
    lock = build_snapshot({}, ROWS, {}, False).devices["1-007-57"]
    assert lock.panel_id == NUKI_ID
    assert lock.values["reachable"] is False


def test_equal_input_gives_equal_snapshots() -> None:
    """The coordinator relies on this to update entities only on changes."""
    assert build_snapshot({}, ROWS, {}, True) == build_snapshot({}, ROWS, {}, True)
