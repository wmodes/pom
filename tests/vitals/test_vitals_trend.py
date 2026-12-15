"""Tests for pom.vitals.vitals_trend: the readings by day, and the table."""
from datetime import date, datetime

from pom.vitals.vitals_reading import VitalsReading
from pom.vitals.vitals_trend import VitalsDay, VitalsTrend


def at(day, hour, **numbers):
    return VitalsReading(int(datetime(2026, 12, day, hour).timestamp()),
                         **{"oracle_started_at": 100, "mic_recorder_pid": 898, "mic_stream_started": 5.5, **numbers})


def test_a_day_is_its_worst_memory_and_its_last_count():
    readings = [at(15, 9, portents=3, oracle_mb=5203, available_mb=7271), at(15, 12, portents=7, oracle_mb=5275, available_mb=6900),
                at(15, 20, portents=12, oracle_mb=5270, available_mb=7145), at(16, 9, portents=15, oracle_mb=5280, available_mb=7139)]
    assert VitalsTrend().days(readings) == [VitalsDay(date(2026, 12, 15), 12, 5275, 6900, 0, 0), VitalsDay(date(2026, 12, 16), 15, 5280, 7139, 0, 0)]


def test_an_interruption_is_counted_on_the_day_it_is_found_even_across_midnight():
    days = VitalsTrend().days([at(15, 23), at(16, 0, mic_stream_started=9.5), at(16, 1, mic_stream_started=9.5), at(16, 2, mic_stream_started=12.0)])
    assert [day.mic_restarts for day in days] == [0, 2]


def test_the_printer_opening_the_microphone_itself_is_not_one():
    (day,) = VitalsTrend().days([at(15, 9), at(15, 10, mic_recorder_pid=1234, mic_stream_started=9.5)])
    assert day.mic_restarts == 0


def test_an_oracle_that_started_again_is_counted_and_starred():
    readings = [at(15, 9, portents=74), at(15, 10, portents=0, oracle_started_at=200)]
    (day,) = VitalsTrend().days(readings)
    assert day.oracle_restarts == 1 and "0*" in VitalsTrend().table(readings).splitlines()[1]


def test_an_oracle_that_was_down_for_a_reading_is_not_a_restart_by_itself():
    (day,) = VitalsTrend().days([at(15, 9, portents=4), at(15, 10, oracle_started_at=None), at(15, 11, oracle_started_at=None)])
    assert day.oracle_restarts == 0 and day.portents == 4


def test_the_table_lines_up_and_a_missing_number_is_a_dash():
    table = VitalsTrend().table([at(5, 9, portents=12, oracle_mb=5275, available_mb=7145), at(16, 9)])
    assert table.splitlines()[:3] == ["Day     Portents  Oracle MB  Available MB  Mic restarts",
                                      "Dec 05        12       5275          7145             0",
                                      "Dec 16         -          -             -             0"]
    assert table.endswith(VitalsTrend.NOTE)
