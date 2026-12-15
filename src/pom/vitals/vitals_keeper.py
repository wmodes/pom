"""The VitalsKeeper: keeps the vitals readings, one small file a month, and drops the months that are too old.

Design decisions, and why:
  * ONE CSV FILE A MONTH (2026-12.csv), only ever added to. Dropping what is old is deleting a file, so the SD card is never asked to
    rewrite a year of readings, and any spreadsheet can open one. A month goes when its last day is older than `keep_days`.
  * A POWER CUT CAN LEAVE HALF A ROW, and half a number still looks like a number (the 7 of 74). So a last line with no line end is never read,
    and the next reading removes it. Any other row that cannot be read is skipped with a warning.
  * EACH FILE HAS ITS OWN HEADER and is read by it, so a column added later leaves the older files readable.
  * Nothing here raises: a reading that cannot be kept is a warning, and the next one is tried as usual.
"""
import calendar
import csv
import os
import re
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import List, Optional

from pom.bookkeeper.bookkeeper import Bookkeeper
from pom.defaults import VitalsSettings
from pom.vitals.vitals_reading import VitalsReading

DEBUG = None   # None follows the project debug flag; True/False overrides it for this module

_MONTH = re.compile(r"^(\d{4})-(0[1-9]|1[0-2])\.csv$")


class VitalsKeeperError(ValueError):
    """Raised for any problem keeping the vitals, but only in strict mode (development and tests)."""


class VitalsKeeper:
    """The record of readings on disk.

    Attributes:
        logger: Where this class says what it has to say (a LogRecorder from the Bookkeeper).
        vitals: The `[vitals]` settings it was handed (it reads `keep_days`).
        folder: Where the files are.
    """

    def __init__(self, vitals: VitalsSettings, folder: Path, strict: Optional[bool] = None, bookkeeper: Optional[Bookkeeper] = None):
        """Args:
            vitals: The `[vitals]` section: `keep_days`, how long a reading is kept.
            folder: The folder the files are in; made when the first reading is kept.
            strict: Raise VitalsKeeperError on any problem instead of logging it; None (the default) follows the project's `strict` setting.
            bookkeeper: The Bookkeeper the entry point built; it hands this class its logger. None (a test or a tool) gives a plain one.
        """
        self.logger = (bookkeeper or Bookkeeper()).logger_for(__name__, VitalsKeeperError, DEBUG, strict)
        self.vitals = vitals
        self.folder = Path(folder)

    def keep(self, reading: VitalsReading) -> bool:
        """Adds a reading to its month's file and drops the months that are too old. False (and a warning) if it could not be written."""
        path = self.folder / f"{reading.local_time:%Y-%m}.csv"
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            held = path.read_bytes() if path.exists() else b""
            whole = held.rfind(b"\n") + 1                      # up to the end of the last whole line
            if whole < len(held):
                os.truncate(path, whole)
                self.logger.warning("vitals: the last row of %s was cut short and was removed", path.name)
            with path.open("a", encoding="utf-8", newline="") as handle:
                writer = csv.writer(handle, lineterminator="\n")
                if not whole:
                    writer.writerow(VitalsReading.columns())
                writer.writerow(reading.as_row())
        except OSError as problem:
            self.logger.warning("vitals: the reading could not be kept (%s)", type(problem).__name__)
            return False
        self._drop_old(reading.local_time)
        return True

    def readings(self) -> List[VitalsReading]:
        """Every reading kept, oldest first. A row or a file that cannot be read is skipped with a warning."""
        found: List[VitalsReading] = []
        for _, path in self._months():
            found += self._read(path)
        return sorted(found, key=lambda reading: reading.taken_at)

    def last(self) -> Optional[VitalsReading]:
        """The newest reading kept, or None if there is none."""
        for _, path in reversed(self._months()):
            found = self._read(path)
            if found:
                return max(found, key=lambda reading: reading.taken_at)
        return None

    def _months(self) -> list:
        """(the last day of the month, its file) for each file of the record, oldest first. Anything else in the folder is left alone."""
        months = []
        for path in (self.folder.iterdir() if self.folder.is_dir() else ()):
            name = _MONTH.match(path.name)
            if name:
                year, month = int(name.group(1)), int(name.group(2))
                if year:
                    months.append((date(year, month, calendar.monthrange(year, month)[1]), path))
        return sorted(months)

    def _read(self, path: Path) -> List[VitalsReading]:
        """The readings in one file, with one warning for all the rows that could not be read."""
        found, unreadable = [], 0
        try:
            with path.open(encoding="utf-8", errors="replace", newline="") as handle:
                for row in csv.DictReader(line for line in handle if line.endswith("\n")):
                    try:
                        found.append(VitalsReading.from_row(row))
                    except ValueError:
                        unreadable += 1
        except (OSError, csv.Error) as problem:
            self.logger.warning("vitals: %s could not be read (%s)", path.name, type(problem).__name__)
        if unreadable:
            self.logger.warning("vitals: %d row(s) of %s could not be read and were skipped", unreadable, path.name)
        return found

    def _drop_old(self, now: datetime) -> None:
        """Deletes each month whose last day is more than `keep_days` before `now`."""
        oldest_kept = now.date() - timedelta(days=self.vitals.keep_days)
        for last_day, path in self._months():
            if last_day < oldest_kept:
                try:
                    path.unlink()
                    self.logger.info("vitals: dropped %s, older than %d days", path.name, self.vitals.keep_days)
                except OSError as problem:
                    self.logger.warning("vitals: %s is too old but could not be dropped (%s)", path.name, type(problem).__name__)


__all__ = ["VitalsKeeper", "VitalsKeeperError"]
