"""Report: where the time goes between something said in the room and its portent printed, from the Printer's own log.

The Printer logs numbers only at each stage (no words): where listening begins on the stream, each whisper request (the stream time it
reached and how long whisper took), each scoring (where the sentence was heard and how long the Scorer took), each hinge that takes the
floor (where it was heard), and each turn (writing and printing seconds). The journal stamps every line with the wall clock. This script
joins them: a sentence was said at the wall time the room began plus (its stream time minus the stream time the room began at), and every
stage after that is a journal timestamp.

    ssh pi@pom1 'journalctl -u pom -o short-iso-precise --since today' | python scripts/dev/pipeline/report_delays.py
    python scripts/dev/pipeline/report_delays.py saved-journal.txt

It needs the `-o short-iso-precise` output (the timestamp first, to the microsecond). It prints, for each turn, when its hinge was said
and the seconds each stage took, then the whisper requests, the scorings and how far behind the room the hearing ran. Numbers only.

How far behind the room: at each whisper request, the real seconds since the room began minus the seconds of sound read so far, which is
the sound waiting unread in the microphone's buffer. Sound the buffer threw away (the log's "sound is arriving faster than it is used")
is counted as waiting too, so after such a stretch the hearing reads that much further behind than it is; the count of those stretches is
printed.
"""
import argparse
import fileinput
import re
import statistics
import sys
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from typing import List, Optional

_LINE = re.compile(r"^(\S+)\s.*?\b(?:DEBUG|INFO|WARNING|ERROR|CRITICAL) (pom[\w.]*): (.*)$")
# The TranscriptionPipeline was named the Eavesdropper until 2026-12-05; journals from before then still say "eavesdropper:".
_BEGINS = re.compile(r"^(?:transcription pipeline|eavesdropper): listening begins at stream ([\d.]+) s$")
_ROUND = re.compile(r"^whisper: a round to stream ([\d.]+) s answered in ([\d.]+) s with (\d+) segment")
_PASS = re.compile(r"^whisper: the room-tone pass at stream ([\d.]+) s answered in ([\d.]+) s$")
_SCORED = re.compile(r"^scored a (\w+) of (\d+) words heard at stream ([\d.]+) s in ([\d.]+) s: (.+)$")
_FLOOR = re.compile(r"^conductor: the (\w+)'s hinge heard at stream ([\d.]+) s takes the floor \(turn (\d+)\)$")
_WRITTEN = re.compile(r"^turn: a portent of \d+ words was written in ([\d.]+) s")
_TURN_OVER = re.compile(r"^turn: ([\w ]+?) \(writing ([\d.]+) s, printing ([\d.]+) s")
_DROPPING = "sound is arriving faster than it is used"


@dataclass(frozen=True)
class JournalLine:
    """One line of the Printer's journal: when it was written (seconds since the epoch), the journal's time zone, and its message."""
    wall: float
    message: str
    zone: Optional[tzinfo] = None


class JournalLineParser:
    """Reads one line of `journalctl -o short-iso-precise` output into a JournalLine, or None for a line that is not the Printer's."""

    def parse(self, text: str) -> Optional[JournalLine]:
        """The line's wall time and message, or None if it has no timestamp and Printer logger in the expected places."""
        found = _LINE.match(text.rstrip("\n"))
        if not found:
            return None
        try:
            stamp = datetime.strptime(found.group(1), "%Y-%m-%dT%H:%M:%S.%f%z")
        except ValueError:
            return None
        return JournalLine(stamp.timestamp(), found.group(3), stamp.tzinfo)


@dataclass
class TurnTiming:
    """One turn's hinge, followed from when it was said to when its turn was over. Wall times are seconds since the epoch; None is unknown."""
    turn: int
    who: str
    heard_at: float
    said: Optional[float]
    scoring_began: Optional[float] = None
    scored: Optional[float] = None
    floor: Optional[float] = None
    writing_seconds: Optional[float] = None
    printing_seconds: Optional[float] = None
    over: Optional[float] = None
    outcome: str = ""


@dataclass
class DelayReporter:
    """Works out the delays from the Printer's journal lines, in order, and prints them.

    Attributes:
        turns: Each turn, in order.
        whisper_seconds: How long each whisper request took (rounds and room-tone passes).
        scoring_seconds: How long each scoring took.
        behind_seconds: How far behind the room the hearing was at each whisper round.
        dropping_stretches: How many times the microphone's buffer began throwing sound away.
    """
    turns: List[TurnTiming] = field(default_factory=list)
    whisper_seconds: List[float] = field(default_factory=list)
    scoring_seconds: List[float] = field(default_factory=list)
    behind_seconds: List[float] = field(default_factory=list)
    dropping_stretches: int = 0

    def __post_init__(self):
        self._room = None                       # (wall, stream) where the room listening now began
        self._last_scored = {}                  # stream time heard at -> (wall when scored, scoring seconds), for the hinge that follows
        self._open: Optional[TurnTiming] = None
        self._zone: Optional[tzinfo] = None     # the journal's time zone, so "said" reads as the journal's own clock

    def said_at(self, stream: float) -> Optional[float]:
        """The wall time a sound at this stream time was said, by the room listening now; None before any room began."""
        if self._room is None:
            return None
        wall, began = self._room
        return wall + (stream - began)

    def read(self, line: JournalLine) -> None:
        """Takes one line, in the journal's order."""
        message = line.message
        self._zone = line.zone or self._zone
        if (found := _BEGINS.match(message)):
            self._room = (line.wall, float(found.group(1)))
        elif (found := _ROUND.match(message)):
            self.whisper_seconds.append(float(found.group(2)))
            said = self.said_at(float(found.group(1)))
            if said is not None:
                self.behind_seconds.append(line.wall - said)
        elif (found := _PASS.match(message)):
            self.whisper_seconds.append(float(found.group(2)))
        elif (found := _SCORED.match(message)):
            seconds = float(found.group(4))
            self.scoring_seconds.append(seconds)
            self._last_scored[float(found.group(3))] = (line.wall, seconds)
        elif (found := _FLOOR.match(message)):
            heard_at = float(found.group(2))
            timing = TurnTiming(int(found.group(3)), found.group(1), heard_at, self.said_at(heard_at), floor=line.wall)
            if heard_at in self._last_scored:
                timing.scored, seconds = self._last_scored[heard_at]
                timing.scoring_began = timing.scored - seconds
            self.turns.append(timing)
            self._open = timing
        elif (found := _WRITTEN.match(message)) and self._open is not None:
            self._open.writing_seconds = float(found.group(1))
        elif (found := _TURN_OVER.match(message)) and self._open is not None:
            self._open.outcome = found.group(1)
            self._open.writing_seconds = float(found.group(2))
            self._open.printing_seconds = float(found.group(3))
            self._open.over = line.wall
            self._open = None
        elif _DROPPING in message:
            self.dropping_stretches += 1

    def report(self) -> str:
        """The report, as text: one line per turn, then the stages summed up."""
        lines = ["turn  who       said      to scoring  scoring  to floor  writing  printing  said to over  outcome"]
        for t in self.turns:
            lines.append(f"{t.turn:>4}  {t.who:<8}  {_clock(t.said, self._zone):>8}  {_gap(t.said, t.scoring_began):>10}  "
                         f"{_gap(t.scoring_began, t.scored):>7}  {_gap(t.scored, t.floor):>8}  {_seconds(t.writing_seconds):>7}  "
                         f"{_seconds(t.printing_seconds):>8}  {_gap(t.said, t.over):>12}  {t.outcome}")
        if not self.turns:
            lines.append("(no turns)")
        lines += ["",
                  "  'to scoring' is whisper's wait and work plus the time the sentence waited to be scored; 'said' is the journal's clock time.",
                  "",
                  _summary("whisper requests", self.whisper_seconds, "s each"),
                  _summary("scorings", self.scoring_seconds, "s each"),
                  _summary("rounds", self.behind_seconds, "s behind the room"),
                  f"stretches of sound thrown away: {self.dropping_stretches}"]
        return "\n".join(lines)


def _clock(wall: Optional[float], zone: Optional[tzinfo]) -> str:
    return "?" if wall is None else datetime.fromtimestamp(wall, zone).strftime("%H:%M:%S")


def _gap(start: Optional[float], end: Optional[float]) -> str:
    return "?" if start is None or end is None else f"{end - start:.1f}"


def _seconds(value: Optional[float]) -> str:
    return "?" if value is None else f"{value:.1f}"


def _summary(what: str, values: List[float], unit: str) -> str:
    if not values:
        return f"{what}: none"
    return (f"{what}: {len(values)}, median {statistics.median(values):.1f} {unit}, "
            f"90th percentile {_percentile(values, 0.9):.1f}, longest {max(values):.1f}")


def _percentile(values: List[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))]


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("files", nargs="*", help="saved journal output (-o short-iso-precise); standard input if none")
    args = parser.parse_args(argv)
    reader, reporter = JournalLineParser(), DelayReporter()
    for text in fileinput.input(args.files or ("-",)):
        line = reader.parse(text)
        if line is not None:
            reporter.read(line)
    print(reporter.report())
    return 0


if __name__ == "__main__":
    sys.exit(main())
