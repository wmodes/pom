"""The VitalsTrend: turns vitals readings into the table a person reads, one row a day.

A day's row holds its WORST memory numbers (the most the oracle's server used and the least the Pi had left), because those are what
a trend toward trouble is made of, and an average would hide them. Stateless: readings in, text out.
"""
from dataclasses import dataclass
from datetime import date
from itertools import groupby
from typing import Iterable, List, Optional

from pom.vitals.vitals_reading import VitalsReading


@dataclass(frozen=True)
class VitalsDay:
    """One day of the trend.

    Attributes:
        day: The day, on this machine's clock.
        portents: Portents asked of the oracle's server since it started, at the day's last reading that had a count.
        oracle_mb: The most memory the oracle's server used.
        available_mb: The least memory the Pi had left.
        mic_restarts: How many times the microphone's stream was found to have restarted behind the Printer's back.
        oracle_restarts: How many times the oracle's server was found to have started again, which starts its count again.
    """
    day: date
    portents: Optional[int]
    oracle_mb: Optional[int]
    available_mb: Optional[int]
    mic_restarts: int
    oracle_restarts: int


class VitalsTrend:
    """The readings by day, and the table of them."""

    HEADINGS = ("Day", "Portents", "Oracle MB", "Available MB", "Mic restarts")
    NOTE = ("Portents: asked of the oracle's server since it last started (* it started again that day, so the count did too).\n"
            "Oracle MB: the most it used that day. Available MB: the least the Pi had left.\n"
            "Mic restarts: the stream was interrupted behind the Printer's back. If not 0, see documentation/testing/December Crash Info.md.")

    def days(self, readings: Iterable[VitalsReading]) -> List[VitalsDay]:
        """One VitalsDay for each day that has a reading, oldest first. The readings must be oldest first."""
        days, before = [], None
        for day, group in groupby(readings, key=lambda reading: reading.local_time.date()):
            mic, oracle, taken = 0, 0, list(group)
            for reading in taken:
                if before is not None:
                    mic += reading.mic_interrupted_since(before)
                    oracle += None not in (reading.oracle_started_at, before.oracle_started_at) and not reading.same_oracle_run(before)
                before = reading
            counts = [r.portents for r in taken if r.portents is not None]
            days.append(VitalsDay(day, counts[-1] if counts else None, max((r.oracle_mb for r in taken if r.oracle_mb is not None), default=None),
                                  min((r.available_mb for r in taken if r.available_mb is not None), default=None), mic, oracle))
        return days

    def table(self, readings: Iterable[VitalsReading]) -> str:
        """The table, with a note on what the columns mean. A number that could not be had is a dash."""
        def shown(number: Optional[int]) -> str:
            return "-" if number is None else str(number)

        rows = [self.HEADINGS]
        for day in self.days(readings):
            rows.append((f"{day.day:%b %d}", shown(day.portents) + ("*" if day.oracle_restarts else ""), shown(day.oracle_mb),
                         shown(day.available_mb), str(day.mic_restarts)))
        widths = [max(len(row[column]) for row in rows) for column in range(len(self.HEADINGS))]
        lines = ["  ".join([row[0].ljust(widths[0])] + [cell.rjust(width) for cell, width in zip(row[1:], widths[1:])]) for row in rows]
        return "\n".join(lines) + "\n\n" + self.NOTE


__all__ = ["VitalsDay", "VitalsTrend"]
