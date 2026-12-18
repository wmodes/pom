"""The InteractiveModeSwitch: whether the room's own words are treated as if typed to the Printer.

Interactive mode is for a Printer with no keyboard, or a room that wants to talk to it directly. While it is on, every sentence the room
says is judged the way a typed line is (see TypedLineScorer): its score is multiplied by `[qualifying] typed_lines_score_multiplier`, it is
held to the same bar with no cooldown (and starts none), and it goes to the bar with `typed_lines_bar_influence`. The HingeFinder asks this
switch for each sentence; the monitoring site shows it and flips it.

Design decisions, and why:
  * IT STARTS WHERE THE CONFIG SAYS, AND REMEMBERS NOTHING. The entry point builds one switch from `[qualifying] interactive_mode_at_start`
    (off as shipped), so a restart or a power cut puts the Printer back as the config says, whatever was left switched on.
  * ONE SWITCH FOR THE WHOLE PRINTER. Each room the Printer builds (a new HingeFinder each time the listening starts again) is handed the
    same switch, so a room rebuilt after a fault keeps the mode.
  * ONE LOCK. The monitoring site flips it from its own thread while the room's thread reads it, so the state is behind one lock and
    nothing is called out while it is held.
  * Every flip that changes it is logged at INFO, with who flipped it, so the journal shows when the Printer's rules changed.
  * A value that is not true or false is the switch's fallback, off, with a warning (`strict` raises instead).
  * ONE SWITCH, TWO MODES. SilentModeSwitch (silent_mode_switch.py) is this same switch under another name: a subclass sets `MODE`, the name
    its log lines use, and `_logger_from`, so its lines come from its own module.
"""
import threading
from typing import Optional

from pom.bookkeeper.bookkeeper import Bookkeeper
from pom.value_checker import ValueChecker
from pom.value_rules import flag

DEBUG = None   # None follows the project debug flag; True/False overrides it for this module


class InteractiveModeSwitchError(ValueError):
    """Raised for any problem, but only in strict mode (development and tests)."""


class InteractiveModeSwitch:
    """Holds whether interactive mode is on, for every thread that asks."""

    MODE = "interactive mode"              # the name the log lines use; a subclass for another mode sets its own

    def __init__(self, on_at_start: bool = False, strict: Optional[bool] = None, bookkeeper: Optional[Bookkeeper] = None):
        """Args:
            on_at_start: Whether interactive mode is on when the Printer starts (`[qualifying] interactive_mode_at_start`).
            strict: Raise InteractiveModeSwitchError on any problem instead of logging it; None (the default) follows the project's `strict` setting.
            bookkeeper: The Bookkeeper the entry point built; it hands this class its logger. None (a test or a tool) gives a plain one.
        """
        self.logger = self._logger_from(bookkeeper or Bookkeeper(), strict)
        self.check = ValueChecker(self.logger, type(self).__name__)
        self._lock = threading.Lock()
        self._on = self._checked(on_at_start, "__init__", "on_at_start")

    @property
    def on(self) -> bool:
        """True while interactive mode is on."""
        with self._lock:
            return self._on

    def turn(self, on: bool, by: str = "") -> bool:
        """Turns interactive mode on (True) or off (False), and says so in the log if that changed it. Returns the mode now.

        Args:
            on: True for on, False for off.
            by: Who flipped it, for the log line (for example "the monitor"); "" leaves it out.
        """
        on = self._checked(on, "turn", "on")
        with self._lock:
            changed, self._on = self._on != on, on
        if changed:
            self.logger.info("%s is %s%s", self.MODE, "on" if on else "off", f" (by {by})" if by else "")
        return on

    def _logger_from(self, bookkeeper: Bookkeeper, strict: Optional[bool]):
        """This class's logger, under this module's name and DEBUG line; a subclass in another module returns its own."""
        return bookkeeper.logger_for(__name__, InteractiveModeSwitchError, DEBUG, strict)

    def _checked(self, value, method: str, argument: str) -> bool:
        """The value as True or False (text such as "on" or "off" is read as one); anything else is off, with a warning."""
        return self.check(value, flag(), fallback_value=False, method=method, argument=argument) is True
