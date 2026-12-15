"""One reading of the Pi's vitals, and how it is written as a row of the record.

The vitals are a few numbers taken every few minutes whether or not the Printer is well: how much memory is left, how much each program is
using, how many portents the oracle's server has been asked for, and when the microphone's stream began. Numbers and times only; nothing
that was said, typed or written is ever in one.

Design decisions, and why:
  * A number that could not be had is None, and an empty cell in the file. A part that is down is a fact worth keeping, not a reason to lose
    the rest of the reading.
  * The fields are the columns: the header, the writing and the reading all walk them, so there is no second list to keep in step.
"""
import dataclasses
from dataclasses import dataclass
from datetime import datetime
from typing import Mapping, Optional


@dataclass(frozen=True)
class VitalsReading:
    """The vitals at one moment.

    Attributes:
        taken_at: When, as seconds since the epoch.
        available_mb: Memory the Pi could still give a program, in MB.
        oracle_mb, scorer_mb, whisper_mb, printer_mb: Each program's own working memory in MB, what was swapped out included. The model
            files are not in it: they are shared with the file cache and do not grow.
        oracle_started_at: When the oracle's server last started, as seconds since the epoch. The portents are counted from here.
        portents: Portents asked of the oracle's server since it started (a second try counts as another).
        mic_recorder_pid: The process reading the microphone. The Printer starts a new one each time it opens the microphone.
        mic_stream_started: When the sound card began this stream, in seconds since the Pi booted. If it changes while `mic_recorder_pid`
            does not, the stream was interrupted and restarted behind the Printer's back, as on 2026-12-13.
    """
    taken_at: int
    available_mb: Optional[int] = None
    oracle_mb: Optional[int] = None
    scorer_mb: Optional[int] = None
    whisper_mb: Optional[int] = None
    printer_mb: Optional[int] = None
    oracle_started_at: Optional[int] = None
    portents: Optional[int] = None
    mic_recorder_pid: Optional[int] = None
    mic_stream_started: Optional[float] = None

    @classmethod
    def columns(cls) -> list:
        """The record's columns, in order. `time` is `taken_at` as a person reads it; it is written for people and not read back."""
        return ["time"] + [field.name for field in dataclasses.fields(cls)]

    def as_row(self) -> list:
        """The reading as text cells, in the order of `columns`."""
        values = [getattr(self, field.name) for field in dataclasses.fields(self)]
        return [self.local_time.strftime("%Y-%m-%d %H:%M")] + ["" if value is None else str(value) for value in values]

    @classmethod
    def from_row(cls, row: Mapping[str, str]) -> "VitalsReading":
        """The reading a row of the record holds ({column: cell}). An empty cell, or a column the file does not have, is None in the reading.

        Raises:
            ValueError: The row has no time or fewer cells than its header (csv gives None for those), or a cell is not the number it should be.
        """
        if None in row.values():
            raise ValueError("the row is shorter than its header")
        values = {}
        for field in dataclasses.fields(cls):
            cell = (row.get(field.name) or "").strip()
            number = float if field.name == "mic_stream_started" else int
            values[field.name] = number(cell) if cell else None
        if values["taken_at"] is None:
            raise ValueError("the row has no time")
        return cls(**values)

    @property
    def local_time(self) -> datetime:
        """`taken_at` on this machine's clock."""
        return datetime.fromtimestamp(self.taken_at)

    def same_oracle_run(self, earlier: "VitalsReading") -> bool:
        """True if the oracle's server has run without a restart since `earlier`."""
        return self.oracle_started_at is not None and self.oracle_started_at == earlier.oracle_started_at

    def mic_interrupted_since(self, earlier: "VitalsReading") -> bool:
        """True if the microphone's stream began again since `earlier` with the same process still reading it."""
        return (self.mic_recorder_pid is not None and self.mic_recorder_pid == earlier.mic_recorder_pid
                and None not in (self.mic_stream_started, earlier.mic_stream_started)
                and self.mic_stream_started != earlier.mic_stream_started)
