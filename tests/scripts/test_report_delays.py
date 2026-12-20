"""Tests for scripts/dev/pipeline/report_delays.py: the Printer's timing lines joined into where the time goes, said to printed.

The messages here are the ones the TranscriptionPipeline, HingeFinder, Conductor and TurnTaker tests check word for word, so a change of wording on
either side shows up as a failing test.
"""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "dev" / "pipeline" / "report_delays.py"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location("report_delays", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def journal(clock: str, logger: str, message: str, level: str = "INFO") -> str:
    """One line as `journalctl -o short-iso-precise` writes it."""
    return f"2026-11-29T{clock}-0500 pom1 python[4242]: {level} {logger}: {message}\n"


ONE_TURN = [
    journal("14:00:00.000000", "pom.listening.transcription_pipeline", "transcription pipeline: listening begins at stream 0.0 s"),
    journal("14:00:10.500000", "pom.listening.transcription_pipeline", "whisper: a round to stream 10.0 s answered in 2.3 s with 1 segment(s)"),
    journal("14:00:13.000000", "pom.conductor.hinge_finder", "scored a speech of 5 words heard at stream 9.0 s in 1.5 s: qualified"),
    journal("14:00:13.100000", "pom.conductor.conductor", "conductor: the room's hinge heard at stream 9.0 s takes the floor (turn 1)"),
    journal("14:01:30.000000", "pom.conductor.turn_taker", "turn: a portent of 52 words was written in 76.0 s (1 attempt)"),
    journal("14:01:35.000000", "pom.conductor.turn_taker", "turn: printed (writing 76.0 s, printing 4.4 s, 52 words, 289 characters)"),
]


def read_all(script, lines):
    parser, reporter = script.JournalLineParser(), script.DelayReporter()
    for text in lines:
        line = parser.parse(text)
        if line is not None:
            reporter.read(line)
    return reporter


class TestReadingTheJournal:
    def test_a_printer_line_gives_its_wall_time_and_message(self, script):
        line = script.JournalLineParser().parse(ONE_TURN[0])
        assert line.message == "transcription pipeline: listening begins at stream 0.0 s" and line.wall > 0

    @pytest.mark.parametrize("text", ["2026-11-29T13:08:30.987047-0500 pom1 systemd[1]: Stopping pom.service - Printer of Mysteries...\n",
                                      "not a journal line at all\n", "2026-13-99T99:99:99.0-0500 pom1 python[1]: INFO pom.x: y\n"])
    def test_a_line_that_is_not_the_printer_s_is_skipped(self, script, text):
        assert script.JournalLineParser().parse(text) is None


class TestOneTurn:
    def test_the_scoring_line_with_its_score_bar_and_modes_is_timed_the_same(self, script):
        """Since 2026-12-20 the scoring line also says the score, the bar and the modes; the timings read from it are unchanged."""
        newer = [line.replace("in 1.5 s: qualified", "in 1.5 s: score 6.30 (×1.5 = 9.45) against a bar of 7.30: qualified (demo; silent)")
                 for line in ONE_TURN]
        assert newer != ONE_TURN
        old, new = read_all(script, ONE_TURN), read_all(script, newer)
        assert new.scoring_seconds == old.scoring_seconds == [1.5]
        assert vars(new.turns[0]) == vars(old.turns[0])

    def test_each_stage_of_the_turn_is_timed(self, script):
        turn = read_all(script, ONE_TURN).turns[0]
        assert (turn.turn, turn.who, turn.outcome) == (1, "room", "printed")
        assert turn.scoring_began - turn.said == pytest.approx(2.5)            # said at 14:00:09; scoring began at 14:00:11.5
        assert turn.scored - turn.scoring_began == pytest.approx(1.5)
        assert turn.floor - turn.scored == pytest.approx(0.1)
        assert (turn.writing_seconds, turn.printing_seconds) == (76.0, 4.4)
        assert turn.over - turn.said == pytest.approx(86.0)

    def test_how_far_behind_the_room_each_round_was(self, script):
        assert read_all(script, ONE_TURN).behind_seconds == [pytest.approx(0.5)]

    def test_the_requests_and_scorings_are_counted(self, script):
        reporter = read_all(script, ONE_TURN)
        assert (reporter.whisper_seconds, reporter.scoring_seconds) == ([2.3], [1.5])

    def test_the_report_has_the_turn_and_the_summaries(self, script):
        text = read_all(script, ONE_TURN).report()
        assert "   1  room      14:00:09         2.5      1.5       0.1     76.0       4.4          86.0  printed" in text
        assert "whisper requests: 1, median 2.3 s each" in text and "stretches of sound thrown away: 0" in text


class TestTheEdges:
    def test_a_room_that_begins_again_starts_the_clock_again(self, script):
        lines = ONE_TURN[:1] + [
            journal("14:10:00.000000", "pom.listening.transcription_pipeline", "transcription pipeline: listening begins at stream 590.0 s"),
            journal("14:10:12.000000", "pom.listening.transcription_pipeline", "whisper: a round to stream 600.0 s answered in 2.0 s with 0 segment(s)"),
        ]
        assert read_all(script, lines).behind_seconds == [pytest.approx(2.0)]

    def test_a_journal_from_before_the_rename_still_begins_the_room(self, script):
        lines = [journal("14:00:00.000000", "pom.listening.eavesdropper", "eavesdropper: listening begins at stream 0.0 s")] + ONE_TURN[1:2]
        assert read_all(script, lines).behind_seconds == [pytest.approx(0.5)]

    def test_a_hinge_before_any_room_began_has_no_said_time(self, script):
        reporter = read_all(script, ONE_TURN[3:])
        assert reporter.turns[0].said is None and "?" in reporter.report()

    def test_the_room_tone_pass_counts_as_a_whisper_request(self, script):
        lines = ONE_TURN[:1] + [journal("14:00:20.000000", "pom.listening.transcription_pipeline",
                                        "whisper: the room-tone pass at stream 15.0 s answered in 2.5 s")]
        assert read_all(script, lines).whisper_seconds == [2.5]

    def test_stretches_of_sound_thrown_away_are_counted(self, script):
        lines = [journal("14:00:05.000000", "pom.listening.mic_deck", "sound is arriving faster than it is used; dropping the oldest", "WARNING")]
        assert read_all(script, lines).dropping_stretches == 1

    def test_a_turn_line_after_the_turn_is_over_changes_nothing(self, script):
        stray = journal("14:05:00.000000", "pom.conductor.turn_taker", "turn: printed (writing 9.0 s, printing 9.0 s, 1 words, 1 characters)")
        turn = read_all(script, ONE_TURN + [stray]).turns[0]
        assert (turn.writing_seconds, turn.printing_seconds) == (76.0, 4.4) and turn.over - turn.said == pytest.approx(86.0)

    def test_said_is_on_the_journal_s_own_clock_wherever_this_runs(self, script):
        """Not this machine's time zone: a journal from far away reads as its own clock."""
        lines = [text.replace("-0500 ", "+0930 ") for text in ONE_TURN]
        assert "   1  room      14:00:09" in read_all(script, lines).report()

    def test_the_90th_percentile_is_the_value_nine_in_ten_are_under(self, script):
        reporter = script.DelayReporter(scoring_seconds=[float(n) for n in range(1, 11)])
        assert "scorings: 10, median 5.5 s each, 90th percentile 10.0, longest 10.0" in reporter.report()

    def test_no_turns_says_so(self, script):
        assert "(no turns)" in read_all(script, []).report()


def test_it_runs_on_a_saved_journal(script, tmp_path, capsys):
    saved = tmp_path / "journal.txt"
    saved.write_text("".join(ONE_TURN), encoding="utf-8")
    assert script.main([str(saved)]) == 0
    assert "86.0  printed" in capsys.readouterr().out
