"""Tests for the MicrophoneGainSetter: the command it gives amixer, and that no failure of amixer stops the hearing."""
import stat
import subprocess
import sys
import time

import pytest

from pom.defaults import ListeningSettings
from pom.listening import MicrophoneGainSetter, MicrophoneGainSetterError

PI_DEVICE = "plughw:CARD=ATR4697USB,DEV=0"          # what the CaptureCardFinder hands the deck on pom1


def fake_amixer(tmp_path, body):
    """A stand-in amixer that runs `body`, with the arguments it was given in sys.argv."""
    script = tmp_path / "amixer"
    script.write_text(f"#!{sys.executable}\nimport os, sys, time\n{body}\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)


class Runner:
    """Stands in for running amixer: remembers each command and timeout, and answers with `code` (or raises `error`)."""

    def __init__(self, code=0, error=None):
        self.code, self.error, self.calls = code, error, []

    def __call__(self, command, timeout_seconds):
        self.calls.append((command, timeout_seconds))
        if self.error is not None:
            raise self.error
        return self.code


def setter(runner=None, strict=False, **settings):
    return MicrophoneGainSetter(ListeningSettings(**settings), amixer=sys.executable, runner=runner or Runner(), strict=strict)


class TestTheCard:
    @pytest.mark.parametrize("device, card", [(PI_DEVICE, "ATR4697USB"), ("hw:CARD=Mic,DEV=1", "Mic"), ("plughw:2,0", "2"), ("hw:1,0", "1"),
                                              (" hw:3 ", "3"), ("default", None), ("", None), ("plughw:CARD=,DEV=0", None), ("sysdefault", None), (None, None), (7, None)])
    def test_the_card_is_the_one_the_device_names(self, device, card):
        assert MicrophoneGainSetter.card_of(device) == card


class TestTheCommand:
    def test_it_sets_the_gain_in_decibels_on_the_microphones_card(self):
        runner = Runner()
        assert setter(runner).set_for(PI_DEVICE) is True
        assert runner.calls == [([sys.executable, "-c", "ATR4697USB", "-q", "sset", "Mic", "27dB", "capture"], 5.0)]

    def test_the_gain_the_control_and_the_timeout_are_the_settings(self):
        runner = Runner()
        setter(runner, microphone_gain_db=-3.5, microphone_gain_control="Capture", microphone_gain_timeout_seconds=2.0).set_for("hw:1,0")
        assert runner.calls == [([sys.executable, "-c", "1", "-q", "sset", "Capture", "-3.5dB", "capture"], 2.0)]

    def test_a_device_without_a_card_leaves_amixer_its_default_card(self):
        runner = Runner()
        setter(runner).set_for("default")
        assert "-c" not in runner.calls[0][0]

    def test_it_runs_the_real_program_with_those_arguments(self, tmp_path):
        program = fake_amixer(tmp_path, "assert sys.argv[1:] == ['-c', 'ATR4697USB', '-q', 'sset', 'Mic', '27dB', 'capture'], sys.argv")
        assert MicrophoneGainSetter(ListeningSettings(), amixer=program).set_for(PI_DEVICE) is True

    def test_a_set_gain_is_said_in_the_log(self, logged):
        s = setter()
        s.set_for(PI_DEVICE)
        assert logged.of(s).ok() and logged.of(s).infos() == ["the microphone's gain is set to 27 dB ('Mic' on card ATR4697USB)"]


class TestWhenItCannotBeSet:
    def test_a_missing_amixer_is_a_warning_and_nothing_is_run(self, tmp_path, logged):
        runner = Runner()
        s = MicrophoneGainSetter(ListeningSettings(), amixer=str(tmp_path / "no-such-program"), runner=runner)
        assert s.set_for(PI_DEVICE) is False and runner.calls == []
        assert len(logged.of(s).warnings()) == 1 and "amixer was not found" in logged.of(s).warnings()[0]

    @pytest.mark.parametrize("code", [1, 2, 99, -9])
    def test_a_card_or_control_amixer_cannot_find_is_a_warning(self, code, logged):
        s = setter(Runner(code=code))
        assert s.set_for(PI_DEVICE) is False
        assert len(logged.of(s).warnings()) == 1 and f"exited {code}" in logged.of(s).warnings()[0] and logged.of(s).infos() == []

    def test_an_amixer_that_hangs_is_given_up_on_after_the_timeout(self, tmp_path, logged):
        s = MicrophoneGainSetter(ListeningSettings(microphone_gain_timeout_seconds=0.3), amixer=fake_amixer(tmp_path, "time.sleep(30)"))
        began = time.monotonic()
        assert s.set_for(PI_DEVICE) is False
        assert time.monotonic() - began < 3.0                     # it waited the setting's 0.3 s, not the default's 5
        assert len(logged.of(s).warnings()) == 1 and "did not answer within 0.3 s" in logged.of(s).warnings()[0]

    def test_an_amixer_that_cannot_be_run_is_a_warning(self, logged):
        s = setter(Runner(error=PermissionError("not allowed")))
        assert s.set_for(PI_DEVICE) is False
        assert len(logged.of(s).warnings()) == 1 and "PermissionError" in logged.of(s).warnings()[0]
        assert "not allowed" not in logged.of(s).text()

    def test_a_device_that_is_not_text_is_a_warning_and_amixer_uses_its_default_card(self, logged):
        runner = Runner()
        s = setter(runner)
        assert s.set_for(5) is True and "-c" not in runner.calls[0][0]
        assert len(logged.of(s).warnings()) == 1 and "not text (int)" in logged.of(s).warnings()[0]

    @pytest.mark.parametrize("make", [lambda: setter(Runner(code=1), strict=True),
                                      lambda: setter(Runner(error=subprocess.TimeoutExpired("amixer", 5)), strict=True),
                                      lambda: setter(Runner(error=OSError("broken")), strict=True)])
    def test_strict_mode_raises_instead(self, make):
        with pytest.raises(MicrophoneGainSetterError):
            make().set_for(PI_DEVICE)

    def test_strict_mode_raises_for_a_missing_amixer(self, tmp_path):
        with pytest.raises(MicrophoneGainSetterError):
            MicrophoneGainSetter(ListeningSettings(), amixer=str(tmp_path / "none"), strict=True).set_for(PI_DEVICE)
