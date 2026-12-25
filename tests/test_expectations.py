"""Tests of the expected values, after those of the add-on."""

import pytest

from custom_components.lupusec2ha.api.commands import (
    Brightness,
    Color,
    ColorTemperature,
    Command,
    Power,
    expected_after,
    includes,
    supersedes,
)
from custom_components.lupusec2ha.api.expectations import Expectations, Expected
from custom_components.lupusec2ha.api.models import Device, Panel, Scalar, Snapshot

ON = expected_after(Power(True))
OFF = expected_after(Power(False))


class Clock:
    """A clock that only moves when told to."""

    now = 0.0

    def __call__(self) -> float:
        return self.now


def _snapshot(**values: Scalar) -> Snapshot:
    return Snapshot(Panel(), {"x": Device("x", "p", 24, "t", "f", "n", values=values)})


def _shown(expectations: Expectations, **reported: Scalar) -> dict[str, Scalar]:
    """What is shown after the panel reported these values."""
    snapshot = _snapshot(**reported)
    expectations.settle(snapshot)
    shown = expectations.apply(snapshot).devices["x"].values
    assert snapshot == _snapshot(**reported)
    return shown


def test_holds_until_the_panel_confirms() -> None:
    expectations = Expectations(Clock())
    expectations.expect("job", "x", ON)
    expectations.release("job")

    assert _shown(expectations, status_ex=False) == {"status_ex": True}
    assert _shown(expectations, status_ex=True) == {"status_ex": True}
    # Confirmed: from now on the panel decides, e.g. when switched by hand.
    assert _shown(expectations, status_ex=False) == {"status_ex": False}


def test_gives_up_after_the_hold_time() -> None:
    clock = Clock()
    expectations = Expectations(clock)
    expectations.expect("job", "x", ON)
    clock.now = 60  # a slow command: the time only counts from its end
    assert _shown(expectations, status_ex=False) == {"status_ex": True}
    expectations.release("job", 15)
    clock.now = 75
    assert _shown(expectations, status_ex=False) == {"status_ex": True}
    clock.now = 75.1
    assert _shown(expectations, status_ex=False) == {"status_ex": False}


def test_state_from_before_the_command_is_no_confirmation() -> None:
    """Off waits behind on; the panel reports off because nothing happened yet."""
    expectations = Expectations(Clock())
    expectations.expect("on", "x", ON)
    expectations.expect("off", "x", OFF)
    assert _shown(expectations, status_ex=False) == {"status_ex": False}
    expectations.release("on")
    assert _shown(expectations, status_ex=True) == {"status_ex": False}
    expectations.release("off")
    assert _shown(expectations, status_ex=True) == {"status_ex": False}


def test_result_of_an_earlier_command_may_show_up_late() -> None:
    """The panel answers both commands before it applies the first one."""
    clock = Clock()
    expectations = Expectations(clock)
    for owner, expected in (("on", ON), ("off", OFF)):
        expectations.expect(owner, "x", expected)
        expectations.release(owner)
    for reported in (False, True, False):
        assert _shown(expectations, status_ex=reported) == {"status_ex": False}
    clock.now = 10.1
    assert _shown(expectations, status_ex=True) == {"status_ex": True}


def test_cancel_only_touches_the_own_values() -> None:
    expectations = Expectations(Clock())
    expectations.expect("old", "x", expected_after(Brightness(40)))
    expectations.expect("new", "x", OFF)
    expectations.cancel("old")

    shown = _shown(expectations, status_ex=True, level=70)

    assert shown == {"status_ex": False, "level": 70}


def test_unknown_device_is_ignored() -> None:
    expectations = Expectations(Clock())
    expectations.expect("job", "gone", ON)

    assert _shown(expectations, status_ex=False) == {"status_ex": False}


@pytest.mark.parametrize(
    ("expected", "value", "met"),
    [
        (Expected("k", True), True, True),
        (Expected("k", True), None, False),
        (Expected("k", 50), 50, True),
        (Expected("k", 50), 49, False),
        (Expected("k", 2700, tolerance=60), 2650, True),
        (Expected("k", 2700, tolerance=60), 2639, False),
    ],
)
def test_confirmation(expected: Expected, value: Scalar | None, met: bool) -> None:
    assert expected.is_met_by(value) is met


@pytest.mark.parametrize(
    ("new", "old", "obsolete"),
    [
        (Power(False), Brightness(40), True),
        (Power(False), Color(1, 2), True),
        (Power(True), Brightness(40), False),
        (Power(True), Power(False), True),
        (Brightness(40), Power(False), True),
        (Brightness(40), Brightness(30), True),
        (Brightness(40), Color(1, 2), False),
        (Color(1, 2), Brightness(40), False),
        (Color(1, 2), ColorTemperature(2700), True),
    ],
)
def test_supersedes(new: Command, old: Command, obsolete: bool) -> None:
    assert supersedes(new, old) is obsolete


@pytest.mark.parametrize(
    ("done", "new", "nothing_left"),
    [
        (Brightness(40), Power(True), True),
        (Color(1, 2), Power(True), True),
        (Brightness(0), Power(True), False),
        (Power(False), Power(True), False),
        (Power(True), Power(False), False),
        (Brightness(40), Brightness(40), True),
        (Brightness(40), Brightness(41), False),
        (Power(True), Brightness(40), False),
    ],
)
def test_includes(done: Command, new: Command, nothing_left: bool) -> None:
    assert includes(done, new) is nothing_left
