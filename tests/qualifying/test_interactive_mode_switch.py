"""Tests for pom.qualifying.interactive_mode_switch: whether the room's words are judged as if typed to the Printer."""
import threading

import pytest

from pom.qualifying.interactive_mode_switch import InteractiveModeSwitch, InteractiveModeSwitchError


class TestWhereItStarts:
    def test_it_starts_off_unless_told(self):
        assert InteractiveModeSwitch().on is False

    def test_it_starts_on_when_told(self):
        assert InteractiveModeSwitch(True).on is True

    def test_starting_says_nothing(self, logged):
        switch = InteractiveModeSwitch(True)
        assert logged.of(switch).lines() == []

    @pytest.mark.parametrize("bad", [5, None, "maybe", 1.5])
    def test_a_start_that_is_not_true_or_false_is_off_with_a_warning(self, logged, bad):
        switch = InteractiveModeSwitch(bad)
        assert switch.on is False and len(logged.of(switch).warnings()) == 1
        assert "on_at_start" in logged.of(switch).warnings()[0]


class TestTurningIt:
    def test_turning_it_on_and_off(self):
        switch = InteractiveModeSwitch()
        assert switch.turn(True) is True and switch.on is True
        assert switch.turn(False) is False and switch.on is False

    def test_a_change_is_logged_with_who_made_it(self, logged):
        switch = InteractiveModeSwitch()
        switch.turn(True, by="the monitor")
        switch.turn(False)
        assert logged.of(switch).infos() == ["interactive mode is on (by the monitor)", "interactive mode is off"]

    def test_turning_it_to_where_it_already_is_logs_nothing(self, logged):
        switch = InteractiveModeSwitch(True)
        switch.turn(True, by="the monitor")
        assert logged.of(switch).infos() == [] and logged.of(switch).lines() == []

    @pytest.mark.parametrize("text, expected", [("on", True), ("off", False), ("true", True), ("no", False)])
    def test_text_that_says_on_or_off_is_read(self, logged, text, expected):
        switch = InteractiveModeSwitch(not expected)
        assert switch.turn(text) is expected and switch.on is expected
        assert logged.of(switch).warnings() == []

    @pytest.mark.parametrize("bad", [5, None, "maybe", [True]])
    def test_a_value_that_is_not_true_or_false_turns_it_off_with_a_warning(self, logged, bad):
        switch = InteractiveModeSwitch(True)
        assert switch.turn(bad) is False and switch.on is False
        assert len(logged.of(switch).warnings()) == 1 and "turn" in logged.of(switch).warnings()[0]

    def test_in_strict_mode_a_bad_value_raises(self):
        with pytest.raises(InteractiveModeSwitchError):
            InteractiveModeSwitch(strict=True).turn("maybe")


class TestManyThreads:
    def test_flips_from_many_threads_leave_it_where_the_last_one_put_it(self):
        switch = InteractiveModeSwitch()
        threads = [threading.Thread(target=lambda n=n: [switch.turn(n % 2 == 0) for _ in range(200)]) for n in range(8)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(5)
        assert not any(thread.is_alive() for thread in threads)
        switch.turn(True)
        assert switch.on is True
