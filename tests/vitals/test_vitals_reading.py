"""Tests for pom.vitals.vitals_reading: a reading, its row in the record, and what two readings say about each other."""
import pytest

from pom.vitals.vitals_reading import VitalsReading

FULL = VitalsReading(1797347700, 7145, 5275, 3055, 391, 234, 1797347539, 7, 258690, 1119123.456789012)


def row(reading):
    return dict(zip(VitalsReading.columns(), reading.as_row()))


def test_a_reading_comes_back_from_its_row_exactly():
    assert VitalsReading.from_row(row(FULL)) == FULL


def test_what_could_not_be_had_is_an_empty_cell_and_comes_back_as_none():
    bare = VitalsReading(1797347700)
    assert row(bare)["oracle_mb"] == "" and VitalsReading.from_row(row(bare)) == bare


def test_nought_is_a_number_and_not_a_missing_one():
    reading = VitalsReading(1797347700, portents=0)
    assert row(reading)["portents"] == "0" and VitalsReading.from_row(row(reading)).portents == 0


def test_the_first_column_is_the_time_as_a_person_reads_it():
    assert VitalsReading.columns()[0] == "time" and row(FULL)["time"] == f"{FULL.local_time:%Y-%m-%d %H:%M}"


def test_a_column_an_older_file_does_not_have_is_none():
    cells = row(FULL)
    del cells["mic_stream_started"]
    assert VitalsReading.from_row(cells).mic_stream_started is None


@pytest.mark.parametrize("cells", [{"taken_at": ""}, {}, {"taken_at": "17973x"}, {"taken_at": "1797347700", "oracle_mb": "52.5.1"}, {"taken_at": "1797347700", "oracle_mb": None}])
def test_a_row_cut_short_or_spoiled_is_refused(cells):
    with pytest.raises(ValueError):
        VitalsReading.from_row(cells)


def later(**changes):
    return VitalsReading(**{**FULL.__dict__, "taken_at": FULL.taken_at + 600, **changes})


@pytest.mark.parametrize("began", [1119700.5, 12.5])
def test_a_stream_with_any_other_start_and_the_same_recorder_was_interrupted(began):
    assert later(mic_stream_started=began).mic_interrupted_since(FULL)


@pytest.mark.parametrize("changes", [{}, {"mic_recorder_pid": 999, "mic_stream_started": 1119700.5}, {"mic_stream_started": None},
                                     {"mic_recorder_pid": None, "mic_stream_started": None}])
def test_the_same_stream_a_new_recorder_or_a_missing_number_is_no_interruption(changes):
    assert not later(**changes).mic_interrupted_since(FULL)


def test_two_readings_with_no_microphone_are_no_interruption():
    nothing = VitalsReading(1, mic_recorder_pid=None, mic_stream_started=5.0)
    assert not VitalsReading(2, mic_recorder_pid=None, mic_stream_started=9.0).mic_interrupted_since(nothing)
    assert not later().mic_interrupted_since(VitalsReading(1, mic_recorder_pid=FULL.mic_recorder_pid))


def test_the_same_oracle_run_is_told_by_its_start():
    assert later().same_oracle_run(FULL)
    assert not later(oracle_started_at=1797350000).same_oracle_run(FULL)
    assert not VitalsReading(2).same_oracle_run(VitalsReading(1))
