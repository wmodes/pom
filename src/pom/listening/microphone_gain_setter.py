"""The MicrophoneGainSetter: sets the microphone's capture gain, in decibels, from the config, each time listening starts.

The gain decides how loud the room reaches whisper. Too low and whisper hears a quiet room while people talk (2026-12-28: about -51 dBFS
while Wes dictated, against about -40 for ordinary talk); too high and loud speech clips. It used to be kept by ALSA's own state file on
the Pi, out of sight of the config (Design Audit 04 item 16.1); now `[listening] microphone_gain_db` is the one place it is set.

Design decisions, and why:
  * DECIBELS, NOT STEPS. A card's volume control counts in steps of its own (the ATR4697-USB's run 0 to 30, 1.5 dB each), and another
    microphone's steps mean something else. `amixer sset <control> <n>dB capture` turns decibels into the nearest step the card has, so
    the setting means the same on any microphone. (`amixer cset` does not: it reads "27dB" as step 27. Checked on pom1, 2026-12-28.)
  * EACH TIME LISTENING STARTS, just before the microphone is opened, so a microphone that was unplugged and plugged back in (which resets
    its gain) gets the setting back too, not only the first one after a boot.
  * THE CARD IS THE ONE THE MICROPHONE OPENS: its id from `plughw:CARD=<id>,DEV=0`, or its number from `hw:1,0`. A device given some other
    way (such as `default`) leaves amixer to its default card.
  * A HELPER, NOT A GATE. Nothing here may stop the Printer hearing (see pom/__init__.py): no amixer, a card or control it cannot find, or
    an amixer that hangs past `microphone_gain_timeout_seconds` is a warning, and the microphone opens at whatever gain it already has.
    `strict=True` raises MicrophoneGainSetterError instead, for tests and dev tools.
  * The program and the way it is run are passed in (`amixer`, `runner`), so tests need no sound card.
  * This module never reads Config.
"""
import os
import re
import shutil
import subprocess
from typing import Callable, List, Optional

from pom.bookkeeper.bookkeeper import Bookkeeper
from pom.defaults import ListeningSettings

DEBUG = None   # None follows the project debug flag; True/False overrides it for this module

__all__ = ["MicrophoneGainSetter", "MicrophoneGainSetterError"]

_CARD_BY_ID = re.compile(r"CARD=([^,]+)")
_CARD_BY_NUMBER = re.compile(r"^(?:plug)?hw:(\d+)")


class MicrophoneGainSetterError(ValueError):
    """Raised for any gain problem, but only in strict mode (development and tests)."""


class MicrophoneGainSetter:
    """Sets the capture gain of the microphone's card.

    Attributes:
        logger: Where this class says what it has to say (a LogRecorder from the Bookkeeper).
        listening: The `[listening]` settings it was handed (it reads `microphone_gain_db`, `microphone_gain_control` and
            `microphone_gain_timeout_seconds`).
    """

    def __init__(self, listening: ListeningSettings, amixer: str = "amixer", runner: Optional[Callable[[List[str], float], int]] = None,
                 strict: Optional[bool] = None, bookkeeper: Optional[Bookkeeper] = None):
        """Args:
            listening: The `[listening]` section: `microphone_gain_db` (the gain), `microphone_gain_control` (the card's control that sets it)
                and `microphone_gain_timeout_seconds` (how long amixer may take).
            amixer: The program to run (a path or a name on the PATH).
            runner: Runs a command with a timeout in seconds and returns its exit code. Defaults to running it for real, in English.
            strict: Raise MicrophoneGainSetterError on any problem instead of logging it; None (the default) follows the project's `strict` setting.
            bookkeeper: The Bookkeeper the entry point built; it hands this class its logger. None (a test or a tool) gives a plain one.
        """
        self.logger = (bookkeeper or Bookkeeper()).logger_for(__name__, MicrophoneGainSetterError, DEBUG, strict)
        self.listening = listening
        self._amixer = amixer
        self._runner = runner if runner is not None else self._run

    @staticmethod
    def card_of(device) -> Optional[str]:
        """The card a capture device names, as amixer's `-c` takes it: the id from `CARD=<id>`, the number from `hw:<n>`; None otherwise."""
        if not isinstance(device, str):
            return None
        by_id = _CARD_BY_ID.search(device)
        if by_id:
            return by_id.group(1)
        by_number = _CARD_BY_NUMBER.match(device.strip())
        return by_number.group(1) if by_number else None

    def command(self, program: str, device) -> List[str]:
        """The amixer command that sets the gain for `device`'s card."""
        card = self.card_of(device)
        return [program, *(["-c", card] if card is not None else []), "-q", "sset", self.listening.microphone_gain_control,
                f"{self.listening.microphone_gain_db:g}dB", "capture"]

    def set_for(self, device) -> bool:
        """Sets the gain of the card `device` opens. True if amixer said it was set; False (with a warning) if not, and the gain stays as it was."""
        gain, control = self.listening.microphone_gain_db, self.listening.microphone_gain_control
        if not isinstance(device, str):
            self.logger.warning("MicrophoneGainSetter.set_for was given a device that is not text (%s); amixer's default card is used",
                                type(device).__name__)
        program = shutil.which(self._amixer) if isinstance(self._amixer, str) else None
        if program is None:
            self.logger.warning("amixer was not found, so the microphone's gain was not set to %g dB; it stays as it was", gain)
            return False
        try:
            code = self._runner(self.command(program, device), self.listening.microphone_gain_timeout_seconds)
        except subprocess.TimeoutExpired:
            self.logger.warning("amixer did not answer within %g s, so the microphone's gain was not set to %g dB; it stays as it was",
                                self.listening.microphone_gain_timeout_seconds, gain)
            return False
        except Exception as problem:                 # setting the gain must never stop the hearing
            self.logger.warning("amixer could not be run (%s), so the microphone's gain was not set to %g dB; it stays as it was",
                                type(problem).__name__, gain)
            return False
        if code != 0:
            self.logger.warning("amixer could not set the microphone's %r control to %g dB (it exited %s: no such card or control?); "
                                "the gain stays as it was", control, gain, code)
            return False
        self.logger.info("the microphone's gain is set to %g dB (%r on card %s)", gain, control, self.card_of(device) or "default")
        return True

    @staticmethod
    def _run(command: List[str], timeout_seconds: float) -> int:
        """Runs amixer (in English, since its messages are English words) and returns its exit code."""
        return subprocess.run(command, capture_output=True, text=True, timeout=timeout_seconds, check=False,
                              env={**os.environ, "LC_ALL": "C"}).returncode
