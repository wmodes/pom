"""Tests for pom.qualifying.silent_mode_switch: whether the Printer holds back every portent.

The switch is an InteractiveModeSwitch under another name (its own tests cover the lock, the checks and the flips); these tests pin what
differs: where it starts, the name in its log lines, the module they come from, and its own error in strict mode.
"""
import pytest

from pom.qualifying.interactive_mode_switch import InteractiveModeSwitch
from pom.qualifying.silent_mode_switch import SilentModeSwitch, SilentModeSwitchError


def test_it_starts_off_unless_told():
    assert SilentModeSwitch().on is False and SilentModeSwitch(True).on is True


def test_a_change_is_logged_as_silent_mode_from_its_own_module(logged):
    switch = SilentModeSwitch()
    switch.turn(True, by="the monitor")
    switch.turn(False)
    assert switch.logger.logger.name == "pom.qualifying.silent_mode_switch"
    assert logged.of(switch).infos() == ["silent mode is on (by the monitor)", "silent mode is off"]


def test_the_interactive_switch_still_says_interactive_mode(logged):
    switch = InteractiveModeSwitch()
    switch.turn(True)
    assert switch.logger.logger.name == "pom.qualifying.interactive_mode_switch"
    assert logged.of(switch).infos() == ["interactive mode is on"]


def test_the_two_switches_are_separate():
    silent, interactive = SilentModeSwitch(), InteractiveModeSwitch()
    silent.turn(True)
    assert silent.on is True and interactive.on is False


def test_a_bad_value_is_off_with_a_warning_that_names_the_silent_switch(logged):
    switch = SilentModeSwitch(True)
    assert switch.turn("maybe") is False and switch.on is False
    warnings = logged.of(switch).warnings()
    assert len(warnings) == 1 and "SilentModeSwitch" in warnings[0]


def test_in_strict_mode_a_bad_value_raises_its_own_error():
    with pytest.raises(SilentModeSwitchError):
        SilentModeSwitch(strict=True).turn("maybe")
