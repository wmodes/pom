"""Tests for pom.vitals.vitals_keeper: the record on disk, on real files."""
import os
from datetime import datetime

import pytest

from pom.defaults import VitalsSettings
from pom.vitals.vitals_keeper import VitalsKeeper, VitalsKeeperError
from pom.vitals.vitals_reading import VitalsReading


def at(*when, **numbers):
    return VitalsReading(int(datetime(*when).timestamp()), **numbers)


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "data" / "vitals"


def keeper(folder, keep_days=365, **kw):
    return VitalsKeeper(VitalsSettings(keep_days=keep_days), folder, **kw)


def test_readings_are_kept_a_file_a_month_and_come_back_in_order(folder, logged):
    kept = [at(2026, 12, 31, 23, 55, oracle_mb=5275), at(2027, 1, 1, 0, 5, oracle_mb=5276), at(2027, 1, 1, 0, 15)]
    record = keeper(folder)
    assert all(record.keep(reading) for reading in kept)
    assert sorted(p.name for p in folder.iterdir()) == ["2026-12.csv", "2027-01.csv"]
    assert keeper(folder).readings() == kept and keeper(folder).last() == kept[-1] and logged.warnings() == []


def test_a_clock_that_was_put_back_does_not_put_the_readings_out_of_order(folder):
    late, early = at(2026, 12, 15, 11, 25), at(2026, 12, 15, 11, 5)
    keeper(folder).keep(late), keeper(folder).keep(early)
    assert keeper(folder).readings() == [early, late] and keeper(folder).last() == late


def test_each_file_has_one_header(folder):
    for minute in (5, 15, 25):
        keeper(folder).keep(at(2026, 12, 15, 11, minute))
    lines = (folder / "2026-12.csv").read_text(encoding="utf-8").splitlines()
    assert len(lines) == 4 and lines[0] == ",".join(VitalsReading.columns()) and lines[1].startswith("2026-12-15 11:05,")


def test_no_record_yet_is_no_readings_and_no_warning(folder, logged):
    assert keeper(folder).readings() == [] and keeper(folder).last() is None and logged.warnings() == []


def test_a_row_cut_short_is_never_read_and_the_next_reading_removes_it(folder, logged):
    first, second = at(2026, 12, 15, 11, 5, portents=70), at(2026, 12, 15, 11, 25, portents=75)
    keeper(folder).keep(first)
    path = folder / "2026-12.csv"
    whole = path.read_text(encoding="utf-8")
    path.write_text(whole + ",".join(at(2026, 12, 15, 11, 15, portents=74).as_row())[:-5], encoding="utf-8")     # the power went here
    assert keeper(folder).readings() == [first]
    assert keeper(folder).keep(second) and keeper(folder).readings() == [first, second]
    assert logged.warnings() == ["vitals: the last row of 2026-12.csv was cut short and was removed"]
    assert path.read_text(encoding="utf-8").startswith(whole)


def test_a_header_cut_short_is_written_again(folder):
    folder.mkdir(parents=True)
    (folder / "2026-12.csv").write_text("time,tak", encoding="utf-8")
    reading = at(2026, 12, 15, 11, 5, portents=7)
    assert keeper(folder).keep(reading) and keeper(folder).readings() == [reading]


def test_spoiled_rows_are_skipped_with_one_warning_that_counts_them(folder, logged):
    good = at(2026, 12, 15, 11, 5)
    keeper(folder).keep(good)
    with (folder / "2026-12.csv").open("ab") as handle:
        handle.write(b"2026-12-15 11:15\n\x00\x00\x00\xff\xfe,junk\n")
    assert keeper(folder).readings() == [good]
    assert logged.warnings() == ["vitals: 2 row(s) of 2026-12.csv could not be read and were skipped"]


def test_the_last_reading_is_found_in_an_earlier_month_if_the_newest_file_has_none(folder):
    old = at(2026, 12, 15, 11, 5)
    keeper(folder).keep(old)
    (folder / "2027-01.csv").write_text(",".join(VitalsReading.columns()) + "\n", encoding="utf-8")
    assert keeper(folder).last() == old


class TestDroppingWhatIsOld:
    def months(self, folder):
        return sorted(p.name for p in folder.iterdir())

    def test_a_month_goes_only_when_its_last_day_is_too_old(self, folder):
        record = keeper(folder, keep_days=30)
        record.keep(at(2026, 11, 30, 12, 0))
        record.keep(at(2026, 12, 30, 12, 0))
        assert self.months(folder) == ["2026-11.csv", "2026-12.csv"]             # exactly 30 days: kept
        record.keep(at(2026, 12, 31, 12, 0))
        assert self.months(folder) == ["2026-12.csv"]

    def test_nothing_else_in_the_folder_is_touched(self, folder):
        folder.mkdir(parents=True)
        for name in ("notes.txt", "2020-13.csv", "2020-01.csv.bak", "0000-01.csv"):
            (folder / name).write_text("mine", encoding="utf-8")
        keeper(folder, keep_days=1).keep(at(2026, 12, 15, 12, 0))
        assert self.months(folder) == sorted(["notes.txt", "2020-13.csv", "2020-01.csv.bak", "0000-01.csv", "2026-12.csv"])


def test_a_folder_that_cannot_be_made_is_a_warning_and_false(tmp_path, logged):
    (tmp_path / "file").write_text("in the way", encoding="utf-8")
    assert keeper(tmp_path / "file" / "vitals").keep(at(2026, 12, 15, 12, 0)) is False
    assert len(logged.warnings()) == 1 and "could not be kept" in logged.warnings()[0]
    with pytest.raises(VitalsKeeperError):
        keeper(tmp_path / "file" / "vitals", strict=True).keep(at(2026, 12, 15, 12, 0))


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read anything")
def test_a_file_that_cannot_be_read_is_a_warning_and_the_others_are_read(folder, logged):
    one, two = at(2026, 12, 15, 12, 0), at(2027, 1, 15, 12, 0)
    keeper(folder).keep(one), keeper(folder).keep(two)
    (folder / "2026-12.csv").chmod(0)
    assert keeper(folder).readings() == [two] and "2026-12.csv could not be read" in logged.warnings()[0]
