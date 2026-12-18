"""The SilentModeSwitch: whether the Printer holds back every portent.

Silent mode is for a stretch when the Printer must not print, such as a quiet moment in a performance. While it is on, the Printer still
hears, scores and keeps its bar exactly as usual, but the Conductor holds back every hinge, from the room and from the keyboard alike: it is
marked held (as a score held by the cooldown is) and no turn is taken, so nothing is written or printed. Silent mode wins over interactive
mode. The monitoring site shows it and flips it.

Design decisions, and why:
  * IT IS THE INTERACTIVE MODE SWITCH UNDER ANOTHER NAME. Everything an InteractiveModeSwitch does (one lock, a start from the config and no
    memory of a flip across a restart, a log line for each change with who made it, off for a value that is not true or false) is what this
    needs, so it is a subclass that changes only the name in its log lines and the module they come from.
  * IT STARTS WHERE THE CONFIG SAYS: `[qualifying] silent_mode_at_start` (off as shipped), so a restart or a power cut puts the Printer back to
    printing unless the config says otherwise.
"""
from typing import Optional

from pom.bookkeeper.bookkeeper import Bookkeeper
from pom.qualifying.interactive_mode_switch import InteractiveModeSwitch, InteractiveModeSwitchError

DEBUG = None   # None follows the project debug flag; True/False overrides it for this module


class SilentModeSwitchError(InteractiveModeSwitchError):
    """Raised for any problem, but only in strict mode (development and tests)."""


class SilentModeSwitch(InteractiveModeSwitch):
    """Holds whether silent mode is on, for every thread that asks.

    Constructed as an InteractiveModeSwitch is: `SilentModeSwitch(on_at_start, strict, bookkeeper)`, with `on_at_start` from
    `[qualifying] silent_mode_at_start`.
    """

    MODE = "silent mode"

    def _logger_from(self, bookkeeper: Bookkeeper, strict: Optional[bool]):
        """This class's logger, under this module's name and DEBUG line."""
        return bookkeeper.logger_for(__name__, SilentModeSwitchError, DEBUG, strict)
