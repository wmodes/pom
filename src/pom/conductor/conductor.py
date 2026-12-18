"""The Conductor: runs the whole Printer, listening for a hinge and taking it through a turn, one turn at a time.

It joins the parts the other modules built. The room and the keyboard both offer attempts; when one qualifies, the Printer takes the
floor for one turn (writing and printing) and does not listen; then it yields the floor and listens again:

    attempts (room, keyboard) -> the floor -> turn: write, print -> yield -> listening

Four threads, all plain and all ordinary Python:
  * the ROOM thread runs the HingeFinder (sound in, attempts out) and offers each attempt;
  * the KEYBOARD thread runs the KeyboardWatcher and offers each attempt (there may be no keyboard);
  * the TURN thread takes each hinge through a turn with the TurnTaker, one at a time;
  * the thread that called `run()` keeps watch every `check_seconds` and is the only one that opens the ears again.

Design decisions, and why:
  * FIRST COME, FIRST SERVED. An attempt that qualified asks the FloorKeeper for the floor. The first to ask gets a Turn; a hinge from
    the other that arrives meanwhile is dropped, with a line in the log. The turn is handed to the TURN thread, never run on the one
    that found it: the room thread must go on reading sound (which the paused TranscriptionPipeline throws away) or the microphone's buffer would
    overflow while the Printer is busy.
  * THE EARS SHUT THE MOMENT THE FLOOR IS TAKEN: the thread that took it pauses the TranscriptionPipeline and the KeyboardWatcher at once, before
    handing the turn over, so nothing more is sent to whisper or the scorer model.
  * THE EARS FOLLOW THE FLOOR, LEVEL-TRIGGERED. Opening them again is not an event someone has to remember to send. Every `check_seconds`
    the watching thread looks at the floor: if it is listening and the ears are shut, it calls `skip_ahead()`; if the floor is held and the
    ears are open, it shuts them. So a turn that ends any way at all (finished, failed, cut off by the watchdog), or an event that was
    missed, cannot leave the Printer deaf. (Pausing needs no such care: it is done by the thread that took the floor.)
  * THE PRINTER KEEPS GOING. Every thread catches what its part throws, records it and goes on. A microphone that is unplugged ends the
    HingeFinder; the room thread builds a fresh one (`room_factory`) after `restart_pause_seconds`, and again and again for as long as it
    takes, so plugging the microphone back in is all it needs. (A recording that ends is the end of the run: `restart_room=False`.) A
    thread that dies in a way nobody expected is started again by the watching thread. Nothing here may stop the oracle.
  * SILENT MODE. While the SilentModeSwitch it is handed is on, a hinge (from the room or the keyboard alike) is held back: it is shown to
    `on_attempt` marked HELD, as a score held by the cooldown is, and it never asks for the floor, so no turn is taken and nothing is
    printed. Hearing, scoring and the bar are untouched (the BarKeeper ruled on it before it got here), so when silent mode is turned off the
    bar is where the room left it. A switch that cannot be asked counts as off, with a warning: printing has priority.
  * NOTHING SAID IS KEPT. Attempts and portents pass through; nothing is logged but counts, labels and seconds.
  * SHUTTING DOWN. `stop()`, from any thread (a signal handler, a test), shuts the ears for good and closes the keyboard, and `run()` returns
    after waiting at most `JOIN_SECONDS` (5) for each thread. So a turn that is only a moment from done finishes, but a portent being typed
    for another half minute is cut off when the process exits (a burn test showed this): restart the service between portents if that
    matters. A graceful "finish the print first" stop would have to wait up to the printing limit, longer than systemd waits by default.
  * The parts are passed in, already built; this module never reads Config. `on_attempt(attempt)` is called for every attempt (the
    entry point uses it to feed the monitoring site's chart and to print a testbench line) and `on_turn(attempt, result)` for every turn;
    a callback that raises is recorded and ignored.
"""
import dataclasses
import queue
import threading
from typing import Callable, Optional

from pom.conductor.floor_keeper import FloorKeeper, FloorState
from pom.bookkeeper.bookkeeper import Bookkeeper
from pom.defaults import ConductorSettings
from pom.qualifying.attempt import Attempt
from pom.qualifying.bar_keeper import Ruling

DEBUG = None   # None follows the project debug flag; True/False overrides it for this module

JOIN_SECONDS = 5.0                     # how long stopping waits for a thread


class ConductorError(ValueError):
    """Raised for any Conductor problem, but only in strict mode (development and tests)."""


class NoSoundSource(Exception):
    """Raised by the room factory when there is nothing to hear with (no microphone found). Whoever looked has already said so, so the Conductor
    only waits and asks again."""


class Conductor:
    """Runs the Printer: listens, takes the floor, has a turn taken, and listens again.

    Attributes:
        logger: Where this class says what it has to say (a LogRecorder from the Bookkeeper).
        conductor_settings: The `[conductor]` settings it was handed (it reads `restart_pause_seconds` and `check_seconds`).
        hinges_dropped: How many hinges arrived while the floor was held and were dropped.
        hinges_held: How many hinges were held back because silent mode was on.
        silent: The SilentModeSwitch it asks about each hinge, or None (silent mode is never on).
        turns_taken: How many turns have been handed to the turn thread.
    """

    def __init__(self, floor: FloorKeeper, turn_taker, room_factory: Callable[[], tuple], keyboard=None,
                 on_attempt: Optional[Callable[[Attempt], object]] = None, on_turn: Optional[Callable[..., object]] = None,
                 restart_room: bool = True, *, conductor_settings: ConductorSettings, strict: Optional[bool] = None, bookkeeper: Optional[Bookkeeper] = None,
                 silent=None):
        """Args:
            floor: The FloorKeeper.
            turn_taker: A TurnTaker (anything with take_turn(turn, attempt) returning a result).
            room_factory: A function returning (finder, transcription_pipeline): a HingeFinder and the TranscriptionPipeline under it, freshly built. It is
                called again each time the room ends, so a microphone that comes back is heard.
            keyboard: A KeyboardWatcher, or None when there is no keyboard to watch.
            on_attempt: Called with every Attempt, from the thread that found it.
            on_turn: Called with (attempt, result) after every turn, from the turn thread.
            restart_room: True to build the room again after it ends (a microphone); False when its ending is the end of the run (a recording).
            conductor_settings: The `[conductor]` section: `restart_pause_seconds` (the wait before a part is started again) and
                `check_seconds` (how often the watching thread looks at the floor and the threads).
            strict: Raise ConductorError on any problem instead of logging it; None (the default) follows the project's `strict` setting.
            bookkeeper: The Bookkeeper the entry point built; it hands this class its logger. None (a test or a tool) gives a plain one.
            silent: The SilentModeSwitch (anything with `on`), asked about each hinge; while it is on every hinge is held back. None means
                silent mode is never on.
        """
        self.logger = (bookkeeper or Bookkeeper()).logger_for(__name__, ConductorError, DEBUG, strict)
        self.silent = silent
        self._floor, self._turn_taker, self._room_factory, self._keyboard = floor, turn_taker, room_factory, keyboard
        self._on_attempt, self._on_turn = on_attempt, on_turn
        self._restart_room = bool(restart_room)
        self.conductor_settings = conductor_settings
        self._stop = threading.Event()
        self._lock = threading.Lock()              # guards `_ears`, `_shut` and the thread table
        self._ears = None                          # the TranscriptionPipeline of the room that is running now
        self._shut = False                         # True while the ears are shut (the floor is held, or the Printer is stopping)
        self._turns: "queue.Queue" = queue.Queue()
        self._threads: dict = {}
        self.hinges_dropped = 0
        self.hinges_held = 0
        self.turns_taken = 0

    # --- Running --------------------------------------------------------------------

    def run(self) -> None:
        """Runs the Printer until `stop()` is called (or, without `restart_room`, until the room ends). Blocks."""
        self.logger.info("conductor: starting")
        self._stop.clear()
        self._start_threads()
        try:
            while not self._stop.wait(self.conductor_settings.check_seconds):
                self._watch()
                if not self._restart_room and not self._running("room") and self._floor.state is FloorState.LISTENING:
                    self.logger.info("conductor: the room ended and is not to be started again, so the run is over")
                    break
        finally:
            self.stop()
            self._join_threads()
            self.logger.info("conductor: stopped (%d turns, %d hinges dropped)", self.turns_taken, self.hinges_dropped)

    def stop(self) -> None:
        """Stops the Printer: the ears shut for good, the keyboard closed, a turn in progress allowed to finish. Safe from any thread, safe to repeat."""
        self._stop.set()
        with self._lock:
            ears, self._ears, self._shut = self._ears, None, True
        for part in (ears, self._keyboard):
            self._call(part, "close")
        self._turns.put(None)

    def _start_threads(self) -> None:
        with self._lock:
            for name, target in (("room", self._room_loop), ("keyboard", self._keyboard_loop), ("turn", self._turn_loop)):
                if name == "keyboard" and self._keyboard is None:
                    continue
                thread = threading.Thread(target=target, name=f"conductor-{name}", daemon=True)
                self._threads[name] = thread
                thread.start()

    def _running(self, name: str) -> bool:
        thread = self._threads.get(name)
        return thread is not None and thread.is_alive()

    def _join_threads(self) -> None:
        for thread in list(self._threads.values()):
            thread.join(timeout=JOIN_SECONDS)

    # --- The watching thread --------------------------------------------------------

    def _watch(self) -> None:
        """One look: the ears follow the floor, and a thread that died unexpectedly is started again."""
        with self._lock:
            state = self._floor.state              # read inside the lock, so a turn taking the floor right now cannot be missed
            if state is FloorState.LISTENING and self._shut:
                self._shut, action = False, "open"
            elif state is not FloorState.LISTENING and not self._shut:
                self._shut, action = True, "shut"
            else:
                action = None
        if action == "open":
            self.logger.info("conductor: the floor is free, so the ears open")
            self._open_ears()
        elif action == "shut":
            self.logger.info("conductor: the floor is %s, so the ears shut", state.value)
            self._shut_ears()
        if self._stop.is_set():
            return
        for name, target in (("room", self._room_loop), ("keyboard", self._keyboard_loop), ("turn", self._turn_loop)):
            if name == "keyboard" and self._keyboard is None:
                continue
            if name == "room" and not self._restart_room:
                continue
            if not self._running(name):
                self.logger.warning("the %s thread had stopped; it is started again", name)
                with self._lock:
                    thread = threading.Thread(target=target, name=f"conductor-{name}", daemon=True)
                    self._threads[name] = thread
                    thread.start()

    def _shut_ears(self) -> None:
        with self._lock:
            ears = self._ears
        self._call(ears, "pause")
        self._call(self._keyboard, "pause")

    def _open_ears(self) -> None:
        with self._lock:
            ears = self._ears
        self._call(ears, "skip_ahead")
        self._call(self._keyboard, "skip_ahead")

    def _call(self, part, method: str) -> None:
        """Calls `part.method()`, recording a failure; a missing part is fine."""
        if part is None:
            return
        try:
            getattr(part, method)()
        except Exception as problem:               # nothing may stop the oracle
            self.logger.warning("%s failed on a part (%s)", method, type(problem).__name__)

    # --- The room and the keyboard --------------------------------------------------

    def _room_loop(self) -> None:
        while not self._stop.is_set():
            try:
                finder, ears = self._room_factory()
            except NoSoundSource:                  # the finder has said so (and is the one record of it); wait and look again
                if self._stop.wait(self.conductor_settings.restart_pause_seconds):
                    return
                continue
            except Exception as problem:           # nothing may stop the oracle
                self.logger.warning("the room could not be built (%s); trying again", type(problem).__name__)
                if self._stop.wait(self.conductor_settings.restart_pause_seconds):
                    return
                continue
            with self._lock:
                self._ears = ears
                shut = self._shut
            if shut:
                self._call(ears, "pause")
            try:
                for attempt in finder.find():
                    self._offer(attempt, "room")
            except Exception as problem:           # nothing may stop the oracle
                self.logger.warning("the room failed (%s)", type(problem).__name__)
            finally:
                self._call(finder, "close")
                with self._lock:
                    if self._ears is ears:
                        self._ears = None
            if self._stop.is_set() or not self._restart_room:
                return
            self.logger.warning("the room ended (a microphone that stopped?); it is started again")
            if self._stop.wait(self.conductor_settings.restart_pause_seconds):
                return

    def _keyboard_loop(self) -> None:
        while not self._stop.is_set():
            try:
                for attempt in self._keyboard.watch():
                    self._offer(attempt, "keyboard")
            except Exception as problem:           # nothing may stop the oracle
                self.logger.warning("the keyboard failed (%s)", type(problem).__name__)
            if self._stop.is_set():
                return
            if self._stop.wait(self.conductor_settings.restart_pause_seconds):
                return

    def _offer(self, attempt: Attempt, who: str) -> None:
        """Every attempt is shown; one that qualified asks for the floor, and if it gets it the ears shut at once and the turn is handed on.
        While silent mode is on, a hinge is shown as held and asks for nothing."""
        if getattr(attempt, "is_hinge", False) and self._silent_on():
            self._hold_back(attempt, who)
            return
        self._call_back(self._on_attempt, attempt)
        if not getattr(attempt, "is_hinge", False):
            return
        turn = self._floor.take_floor(who)
        if turn is None:
            self.hinges_dropped += 1
            self.logger.info("conductor: a hinge from the %s was dropped; the floor is %s (%d dropped so far)", who, self._floor.state.value,
                             self.hinges_dropped)
            return
        with self._lock:
            self._shut = True
        self._shut_ears()
        self.turns_taken += 1
        self.logger.info("conductor: the %s's hinge heard at stream %.1f s takes the floor (turn %d)", who, attempt.heard_at, self.turns_taken)
        self._turns.put((turn, attempt))

    def _silent_on(self) -> bool:
        """True while the switch says silent mode is on. A switch that cannot be asked counts as off, with a warning: printing has priority."""
        if self.silent is None:
            return False
        try:
            return self.silent.on is True
        except Exception as problem:
            self.logger.warning("the silent mode switch could not be asked (%s); the hinge goes on as usual", type(problem).__name__)
            return False

    def _hold_back(self, attempt: Attempt, who: str) -> None:
        """Shows a hinge marked HELD (so the page draws it as a score the cooldown held) and takes no turn for it."""
        try:
            shown = dataclasses.replace(attempt, ruling=Ruling.HELD)
        except Exception as problem:               # not an Attempt: it is shown as it came, and still held back
            self.logger.warning("a held-back hinge could not be marked held (%s); it is shown as it came", type(problem).__name__)
            shown = attempt
        self.hinges_held += 1
        self.logger.info("conductor: the %s's hinge heard at stream %.1f s was held back (silent mode; %d held so far)", who,
                         getattr(attempt, "heard_at", 0.0), self.hinges_held)
        self._call_back(self._on_attempt, shown)

    # --- The turn thread ------------------------------------------------------------

    def _turn_loop(self) -> None:
        while True:
            item = self._turns.get()
            if item is None:
                if self._stop.is_set():
                    return
                continue
            turn, attempt = item
            try:
                result = self._turn_taker.take_turn(turn, attempt)
            except Exception as problem:           # take_turn should never raise; if it does the floor must still be given back
                self.logger.warning("a turn raised (%s); the floor was yielded", type(problem).__name__)
                turn.finish()
                continue
            self._call_back(self._on_turn, attempt, result)

    def _call_back(self, callback, *args) -> None:
        if callback is None:
            return
        try:
            callback(*args)
        except Exception as problem:               # a bad callback must not stop the Printer
            self.logger.warning("a callback raised (%s); it was ignored", type(problem).__name__)
