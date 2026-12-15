"""The VitalsTaker: takes one VitalsReading from the running system.

It asks the same places a person would: systemd for each program's process, the kernel's /proc for memory and the sound card, and the journal for
how many portents the oracle's server has been asked for. It only looks; nothing it does touches the Printer or a model.

Design decisions, and why:
  * A PART THAT CANNOT BE READ IS None, with a warning, and the rest of the reading goes on. This runs exactly when things are broken.
  * MEMORY IS WHAT THE PROGRAM HOLDS ITSELF (RssAnon), PLUS WHAT WAS SWAPPED OUT. That is the part that grows. The model files are left out,
    because Linux drops and rereads them as it likes; the swapped part is in, so a program does not seem to shrink when memory runs short.
  * THE PORTENTS ARE A RUNNING TOTAL. The journal drops its oldest lines after a week or two, so counting them all each time would one day count
    too few. Given the last reading, only the requests since then are counted and added to it, for as long as the same run of the server goes on.
  * THE MICROPHONE'S STREAM IS NAMED BY ITS START, exactly as the sound card gives it (seconds since boot), so two readings can be compared
    with no allowance for a clock that was corrected in between.
  * The command runner, the /proc folder and the clock are passed in, so a test needs no Pi.
"""
import re
import subprocess
import time
from pathlib import Path
from typing import Callable, Optional, Sequence, Tuple

from pom.bookkeeper.bookkeeper import Bookkeeper
from pom.defaults import VitalsSettings
from pom.vitals.vitals_reading import VitalsReading

DEBUG = None   # None follows the project debug flag; True/False overrides it for this module

ORACLE, SCORER, WHISPER, PRINTER = "pom-oracle", "pom-scorer", "pom-whisper", "pom"     # the units in scripts/setup/systemd/
_REQUEST = "launch_slot_"                       # llama-server logs one such line for each request it starts
_KB_PER_MB = 1024


class VitalsTakerError(ValueError):
    """Raised for any problem taking the vitals, but only in strict mode (development and tests)."""


def run_command(command: Sequence[str], timeout_seconds: float) -> str:
    """What a command prints. Raises OSError or subprocess.SubprocessError if it cannot be run, fails or takes too long."""
    return subprocess.run(command, capture_output=True, text=True, timeout=timeout_seconds, check=True).stdout


class VitalsTaker:
    """Takes the vitals.

    Attributes:
        logger: Where this class says what it has to say (a LogRecorder from the Bookkeeper).
        vitals: The `[vitals]` settings it was handed (it reads `command_timeout_seconds`).
    """

    def __init__(self, vitals: VitalsSettings, run: Callable[[Sequence[str], float], str] = run_command, proc: Path = Path("/proc"),
                 clock: Callable[[], float] = time.time, strict: Optional[bool] = None, bookkeeper: Optional[Bookkeeper] = None):
        """Args:
            vitals: The `[vitals]` section: `command_timeout_seconds`, how long to wait for systemd or the journal to answer.
            run: Runs a command and returns what it printed, given the command and the timeout.
            proc: The kernel's /proc folder.
            clock: Returns the time as seconds since the epoch.
            strict: Raise VitalsTakerError on any problem instead of logging it; None (the default) follows the project's `strict` setting.
            bookkeeper: The Bookkeeper the entry point built; it hands this class its logger. None (a test or a tool) gives a plain one.
        """
        self.logger = (bookkeeper or Bookkeeper()).logger_for(__name__, VitalsTakerError, DEBUG, strict)
        self.vitals = vitals
        self._run, self._proc, self._clock = run, proc, clock

    def take(self, last: Optional[VitalsReading] = None) -> VitalsReading:
        """Takes the vitals now. `last` is the reading before this one, if there is one: the portents are counted on from it."""
        now = int(self._clock())
        oracle_pid, oracle_started_at = self._process(ORACLE)
        recorder_pid, stream_started = self._microphone()
        return VitalsReading(
            taken_at=now, available_mb=self._available_mb(),
            oracle_mb=self._memory_mb(ORACLE, oracle_pid), scorer_mb=self._memory_mb(SCORER, self._process(SCORER)[0]),
            whisper_mb=self._memory_mb(WHISPER, self._process(WHISPER)[0]), printer_mb=self._memory_mb(PRINTER, self._process(PRINTER)[0]),
            oracle_started_at=oracle_started_at, portents=self._portents(now, oracle_pid, oracle_started_at, last),
            mic_recorder_pid=recorder_pid, mic_stream_started=stream_started)

    def _ask(self, what: str, command: Sequence[str]) -> Optional[str]:
        """What a command printed, or None (and a warning) if it could not be had."""
        try:
            return self._run(command, self.vitals.command_timeout_seconds)
        except (OSError, subprocess.SubprocessError) as problem:
            self.logger.warning("vitals: %s could not be read (%s)", what, type(problem).__name__)
            return None

    def _process(self, unit: str) -> Tuple[Optional[int], Optional[int]]:
        """(process id, when it started) of a unit's main process; (None, None) if it is not running or systemd cannot say."""
        said = self._ask(f"the state of {unit}", ["systemctl", "show", f"{unit}.service", "--timestamp=unix",
                                                  "-p", "MainPID", "-p", "ExecMainStartTimestamp"])
        pid = re.search(r"^MainPID=([1-9]\d*)$", said or "", re.MULTILINE)
        started = re.search(r"^ExecMainStartTimestamp=@(\d+)$", said or "", re.MULTILINE)
        if pid is None:
            if said is not None:
                self.logger.warning("vitals: %s is not running", unit)
            return None, None
        return int(pid.group(1)), int(started.group(1)) if started else None

    def _available_mb(self) -> Optional[int]:
        """Memory the Pi could still give a program."""
        return self._kilobytes("the Pi's memory", self._proc / "meminfo", "MemAvailable")

    def _memory_mb(self, unit: str, pid: Optional[int]) -> Optional[int]:
        """A process's own working memory, what was swapped out included; None if it is not running."""
        return None if pid is None else self._kilobytes(f"the memory of {unit}", self._proc / str(pid) / "status", "RssAnon", "VmSwap")

    def _kilobytes(self, what: str, path: Path, *names: str) -> Optional[int]:
        """The sum, in MB, of the named `Name:  123 kB` lines of a /proc file; None (and a warning) if one is not there."""
        try:
            text = path.read_text(encoding="utf-8")
            return sum(int(re.search(rf"^{name}:\s+(\d+) kB$", text, re.MULTILINE).group(1)) for name in names) // _KB_PER_MB
        except (OSError, AttributeError) as problem:
            self.logger.warning("vitals: %s could not be read (%s)", what, type(problem).__name__)
            return None

    def _portents(self, now: int, pid: Optional[int], started_at: Optional[int], last: Optional[VitalsReading]) -> Optional[int]:
        """Portents asked of this run of the oracle's server: the last reading's total plus those since, or a count from its start."""
        if pid is None or started_at is None:
            return None
        goes_on = last is not None and last.portents is not None and last.oracle_started_at == started_at and last.taken_at <= now
        since, before = (last.taken_at, last.portents) if goes_on else (started_at, 0)
        said = self._ask("the count of portents", ["journalctl", "-u", f"{ORACLE}.service", f"_PID={pid}", "--no-pager", "-q",
                                                   "-o", "cat", "--since", f"@{since}", "--until", f"@{now}"])
        return None if said is None else before + said.count(_REQUEST)

    def _microphone(self) -> Tuple[Optional[int], Optional[float]]:
        """(the process reading the microphone, when the stream began in seconds since boot); (None, None) if nothing is listening."""
        for status in sorted(self._proc.glob("asound/card*/pcm*c/sub*/status")):
            try:
                text = status.read_text(encoding="utf-8")
            except OSError:
                continue
            owner = re.search(r"^owner_pid\s*:\s*(\d+)$", text, re.MULTILINE)
            began = re.search(r"^trigger_time\s*:\s*(\d+\.\d+)$", text, re.MULTILINE)
            if re.search(r"^state\s*:\s*RUNNING$", text, re.MULTILINE) and owner and began:
                return int(owner.group(1)), float(began.group(1))
        self.logger.warning("vitals: nothing is listening to a microphone")
        return None, None


__all__ = ["VitalsTaker", "VitalsTakerError", "run_command"]
