"""The KeyboardWatcher: lines typed at the terminal's keyboard in, attempts out.

It is the typed-line twin of the HingeFinder. Someone can type a line on the typewriter's keyboard, and the Printer answers it like
something said in the room: the TerminalPort hands over each finished line (the C Rtn key), the TypedLineScorer scores it and has the
BarKeeper rule on it, and `watch()` yields the Attempt. The one that qualified (`is_hinge`) is the hinge, exactly as for the room.

Design decisions, and why:
  * `watch()` is a plain generator, like the HingeFinder's `find()`, so this module needs no threads of its own. It blocks while it waits
    for keys. The Conductor runs it in a thread of its own, beside the HingeFinder's.
  * The same two calls as the TranscriptionPipeline, so the Conductor treats both ears alike: `pause()` when a turn takes the floor and
    `skip_ahead()` when it yields it. While paused, a finished line is read (so the terminal's buffer is kept empty) but thrown away
    unscored: nothing is sent to the scorer model during a turn, and a line typed over a portent is not an answer to it. A line typed during a
    turn is counted in `dropped_lines`, never kept. Both calls only set a flag and return at once, from any thread.
  * An empty line (C Rtn alone) is not an attempt and is skipped.
  * NOTHING HERE MAY STOP THE ORACLE (see pom/__init__.py). A terminal that raises, or a scorer that raises, is a warning in the log
    naming the error type, a short pause, and the watcher goes on listening; only `close()` ends `watch()`. A terminal that cannot be
    opened makes `read_line` return None at once, and the TerminalPort itself pauses between tries, so there is no hot loop here.
    `strict=True` raises KeyboardWatcherError instead, for tests and dev tools.
  * What is typed is room content: it is never logged. Only counts are.
  * The parts are passed in, already built; this module never reads Config.
"""
import threading
import time
from typing import Callable, Iterator, Optional

from pom.bookkeeper.bookkeeper import Bookkeeper
from pom.qualifying.attempt import Attempt
from pom.value_checker import ValueChecker
from pom.value_rules import function, is_number

DEBUG = None   # None follows the project debug flag; True/False overrides it for this module

DEFAULT_POLL_SECONDS = 1.0           # how long one look at the keyboard waits; it is also how soon `close()` takes effect
DEFAULT_ERROR_PAUSE_SECONDS = 1.0    # the pause after an error, so a broken part cannot make a hot loop


class KeyboardWatcherError(ValueError):
    """Raised for any KeyboardWatcher problem, but only in strict mode (development and tests)."""


class KeyboardWatcher:
    """Turns the lines typed at the terminal into attempts.

    Attributes:
        logger: Where this class says what it has to say (a LogRecorder from the Bookkeeper).
        dropped_lines: How many finished lines arrived during a turn and were thrown away unscored.
    """

    def __init__(self, terminal, typed_scorer, poll_seconds: float = DEFAULT_POLL_SECONDS,
                 error_pause_seconds: float = DEFAULT_ERROR_PAUSE_SECONDS, sleep: Optional[Callable[[float], None]] = None,
                 strict: Optional[bool] = None, bookkeeper: Optional[Bookkeeper] = None):
        """Args:
            terminal: Anything with read_line(timeout) returning a finished line or None (a TerminalPort).
            typed_scorer: A TypedLineScorer (anything with score(line) returning an Attempt).
            poll_seconds: How long one look at the keyboard waits for a line, above 0.
            error_pause_seconds: How long to pause after an error, 0 or more.
            sleep: A function that waits that many seconds. Default: time.sleep.
            strict: Raise KeyboardWatcherError on any problem instead of logging it; None (the default) follows the project's `strict` setting.
            bookkeeper: The Bookkeeper the entry point built; it hands this class its logger. None (a test or a tool) gives a plain one.
        """
        self.logger = (bookkeeper or Bookkeeper()).logger_for(__name__, KeyboardWatcherError, DEBUG, strict)
        self._terminal, self._typed_scorer = terminal, typed_scorer
        self._poll = self._valid(poll_seconds, "poll_seconds", DEFAULT_POLL_SECONDS, lambda v: v > 0, "above 0")
        self._error_pause = self._valid(error_pause_seconds, "error_pause_seconds", DEFAULT_ERROR_PAUSE_SECONDS, lambda v: v >= 0,
                                        "at least 0")
        self.check = ValueChecker(self.logger, "KeyboardWatcher")
        self._sleep = time.sleep if sleep is None else self.check(sleep, function(), fallback_value=time.sleep, method="__init__",
                                                                  argument="sleep")
        self._paused = threading.Event()
        self._closed = threading.Event()
        self.dropped_lines = 0

    def _valid(self, value, name: str, default: float, is_good, wanted: str) -> float:
        """A number that passes `is_good`, or the default with a warning."""
        if is_number(value) and is_good(value):
            return float(value)
        self.logger.warning("%s must be a number %s, got %r; using %g", name, wanted, value, default)
        return default

    @property
    def paused(self) -> bool:
        """True from `pause()` until `skip_ahead()`: finished lines are being thrown away unscored."""
        return self._paused.is_set()

    def pause(self) -> None:
        """Stops answering typed lines (for a turn). Returns at once; safe from any thread and safe to repeat."""
        self._paused.set()

    def skip_ahead(self) -> None:
        """Ends a pause: lines typed from now on are answered again. Returns at once; safe from any thread."""
        self._paused.clear()

    def close(self) -> None:
        """Ends `watch()` within one poll. Safe to call more than once, from any thread."""
        self._closed.set()

    def watch(self) -> Iterator[Attempt]:
        """Yields an Attempt for each line typed, as it is scored. Blocks while waiting for keys. Ends only when `close` is called."""
        while not self._closed.is_set():
            try:
                line = self._terminal.read_line(self._poll)
            except Exception as problem:             # nothing may stop the oracle
                self.logger.warning("the keyboard could not be read (%s); trying again", type(problem).__name__)
                self._sleep(self._error_pause)
                continue
            if line is None or not isinstance(line, str):
                continue
            if self._paused.is_set():
                self.dropped_lines += 1
                self.logger.info("keyboard: a line typed during a turn was not answered (%d so far)", self.dropped_lines)
                continue
            if not line.strip():
                continue                             # C Rtn alone
            try:
                attempt = self._typed_scorer.score(line)
            except Exception as problem:             # nothing may stop the oracle
                self.logger.warning("a typed line could not be scored (%s); it was dropped", type(problem).__name__)
                self._sleep(self._error_pause)
                continue
            yield attempt
