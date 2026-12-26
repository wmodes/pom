"""Tests for pom.monitor.turn_history: the last hour of turns, in memory only."""
import threading

import pytest

from pom.defaults import MonitorSettings
from pom.library import Passage
from pom.monitor import TurnHistory, TurnHistoryError, TurnRecord
from pom.writing import Portent

MONITOR = MonitorSettings()


class Clock:
    """A clock the test moves by hand."""

    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


def portent(text="The ghosts keep the hours."):
    return Portent(text, (Passage("book#1", "book", "verse", "an exemplar", 2),), 1.5, False)


def history(clock=None, **options):
    return TurnHistory(MonitorSettings(history_seconds=options.pop("max_age_seconds", MONITOR.history_seconds),
                                history_max_turns=options.pop("max_records", MONITOR.history_max_turns)), clock=clock or Clock(), **options)


def add(h, hinge="The dog barks at ghosts.", **extra):
    values = dict(score=7.0, bar=6.5, window_size=120, heard_at=300.0)
    values.update(extra)
    return h.add(hinge, **values)


class TestTheDefaults:
    def test_the_starting_values(self):
        assert (MONITOR.history_seconds, MONITOR.history_max_turns) == (3600.0, 500)

    def test_good_settings_are_quiet(self, logged):
        assert logged.of(history()).ok()
        assert logged.of(history(max_age_seconds=0.001, max_records=1)).ok()

    def test_the_age_limit_can_be_read(self):
        assert history(max_age_seconds=900).max_age_seconds == 900.0
        assert history().max_age_seconds == 3600.0

    def test_it_starts_empty(self):
        h = history()
        assert h.recent() == [] and h.total_added == 0 and h.get(1) is None


class TestRecording:
    def test_a_turn_becomes_a_record_with_everything_given(self):
        clock = Clock(5000.0)
        h = history(clock)
        record = add(h, "Hello there.", score=8.25, bar=7.5, window_size=42, heard_at=61.5, portent=portent())
        assert isinstance(record, TurnRecord)
        assert (record.id, record.at, record.heard_at) == (1, 5000.0, 61.5)
        assert (record.hinge, record.score, record.bar, record.window_size) == ("Hello there.", 8.25, 7.5, 42)
        assert record.portent == portent()

    def test_the_hinge_is_kept_word_for_word_but_trimmed(self):
        assert add(history(), "  Hello,  there!\n").hinge == "Hello,  there!"

    def test_numbers_only_go_up_from_one(self):
        h = history()
        assert [add(h).id for _ in range(3)] == [1, 2, 3]

    def test_a_turn_without_a_portent_is_still_recorded(self):
        assert add(history(), portent=None).portent is None

    def test_a_turn_with_no_bar_yet_is_recorded(self):
        assert add(history(), bar=None).bar is None

    def test_the_total_counts_what_was_accepted(self):
        h = history()
        add(h)
        add(h, "")
        add(h)
        assert h.total_added == 2

    def test_a_record_cannot_be_changed(self):
        record = add(history())
        with pytest.raises(AttributeError):
            record.hinge = "other"

    def test_the_time_is_the_clocks_when_it_was_added(self):
        clock = Clock(100.0)
        h = history(clock)
        first = add(h)
        clock.now = 160.0
        second = add(h)
        assert (first.at, second.at) == (100.0, 160.0)

    @pytest.mark.parametrize("bar", ["6", float("nan"), float("inf"), True, [1]])
    def test_a_bar_that_is_not_a_number_is_none(self, bar):
        assert add(history(), bar=bar).bar is None

    @pytest.mark.parametrize("window_size", [None, "5", 2.5, True])
    def test_a_window_size_that_is_not_a_whole_number_is_zero(self, window_size):
        assert add(history(), window_size=window_size).window_size == 0

    @pytest.mark.parametrize("heard_at", [None, "7", float("nan"), True])
    def test_a_place_in_the_audio_that_is_not_a_number_is_the_stream_time_now(self, heard_at, logged):
        """Printing has priority: a turn with no usable time is taken as heard now, so it is fresh, and its dot lands where the room is."""
        h = history(stream_now=lambda: 42.0)
        assert add(h, heard_at=heard_at).heard_at == 42.0
        assert logged.of(h).warnings()[0].startswith("TurnHistory.add was given a heard_at of")

    def test_a_place_in_the_audio_below_zero_is_zero(self):
        assert add(history(), heard_at=-4.0).heard_at == 0.0

    def test_a_bar_that_is_not_a_number_is_no_bar_yet(self, logged):
        h = history()
        assert add(h, bar="high").bar is None and len(logged.of(h).warnings()) == 1

    def test_no_bar_yet_is_in_spec_and_quiet(self, logged):
        h = history()
        assert add(h, bar=None).bar is None and logged.of(h).ok()

    @pytest.mark.parametrize("kind", ["typed", "speech", "lyrics", "room_tone"])
    def test_where_the_hinge_came_from_is_kept_quietly(self, kind, logged):
        h = history()
        assert add(h, kind=kind).kind == kind and logged.of(h).ok()

    def test_a_kind_is_kept_without_the_spaces_round_it(self):
        assert add(history(), kind="  typed ").kind == "typed"

    def test_no_kind_is_in_spec_and_quiet(self, logged):
        h = history()
        assert add(h).kind is None and add(h, kind=None).kind is None and logged.of(h).ok()

    @pytest.mark.parametrize("kind", ["", "   ", 3, b"typed", ["typed"]])
    def test_a_kind_that_is_not_a_word_is_not_said_and_warns(self, kind, logged):
        h = history()
        record = add(h, kind=kind)
        assert record is not None and record.kind is None and len(logged.of(h).warnings()) == 1

    def test_a_kind_that_is_not_a_word_raises_in_strict_mode(self):
        with pytest.raises(TurnHistoryError):
            add(history(strict=True), kind=3)

    def test_a_score_is_stored_as_a_float(self):
        assert isinstance(add(history(), score=7).score, float)


class TestWhatCannotBeRecorded:
    @pytest.mark.parametrize("hinge", ["", "   ", "\n", None, 5, ["x"]])
    def test_a_missing_hinge_is_not_recorded(self, hinge, logged):
        h = history()
        assert add(h, hinge) is None
        assert h.recent() == [] and len(logged.of(h).warnings()) == 1

    @pytest.mark.parametrize("score", [None, "7", float("nan"), float("inf"), True, [7]])
    def test_a_score_that_is_not_a_number_is_not_recorded(self, score, logged):
        h = history()
        assert add(h, score=score) is None
        assert h.recent() == [] and len(logged.of(h).warnings()) == 1

    def test_strict_mode_raises_for_them(self):
        with pytest.raises(TurnHistoryError):
            add(history(strict=True), "")
        with pytest.raises(TurnHistoryError):
            add(history(strict=True), score="x")

    def test_a_zero_score_is_a_real_score(self):
        assert add(history(), score=0).score == 0.0


class TestReading:
    def test_the_newest_comes_first(self):
        h = history()
        for text in ("one", "two", "three"):
            add(h, text)
        assert [r.hinge for r in h.recent()] == ["three", "two", "one"]

    def test_the_list_is_a_copy(self):
        h = history()
        add(h)
        h.recent().clear()
        assert len(h.recent()) == 1

    def test_a_record_is_found_by_its_number(self):
        h = history()
        add(h, "one")
        second = add(h, "two")
        assert h.get(2) == second and h.get(1).hinge == "one"

    def test_an_unknown_number_finds_nothing(self):
        h = history()
        add(h)
        assert h.get(2) is None and h.get(0) is None and h.get(-1) is None and h.get("1") is None


class TestForgetting:
    def test_records_older_than_the_limit_are_dropped(self):
        clock = Clock()
        h = history(clock, max_age_seconds=3600)
        add(h, "old")
        clock.now += 1800
        add(h, "newer")
        clock.now += 1801                                  # the first is now 3601 s old, the second 1801
        assert [r.hinge for r in h.recent()] == ["newer"]

    def test_a_record_exactly_at_the_limit_is_still_kept(self):
        clock = Clock()
        h = history(clock, max_age_seconds=3600)
        add(h)
        clock.now += 3600
        assert len(h.recent()) == 1
        clock.now += 0.001
        assert h.recent() == []

    def test_an_expired_record_cannot_be_fetched_either(self):
        clock = Clock()
        h = history(clock, max_age_seconds=60)
        record = add(h)
        clock.now += 61
        assert h.get(record.id) is None

    def test_expiry_does_not_disturb_the_numbering(self):
        clock = Clock()
        h = history(clock, max_age_seconds=60)
        add(h)
        clock.now += 100
        assert add(h).id == 2

    def test_the_oldest_go_first_when_there_are_too_many(self):
        h = history(max_records=3)
        for i in range(5):
            add(h, f"hinge {i}")
        assert [r.hinge for r in h.recent()] == ["hinge 4", "hinge 3", "hinge 2"]
        assert h.total_added == 5

    def test_a_clock_that_steps_back_does_not_drop_records(self):
        clock = Clock(1000.0)
        h = history(clock, max_age_seconds=60)
        add(h)
        clock.now = 500.0
        assert len(h.recent()) == 1

    def test_the_age_limit_is_a_setting(self):
        clock = Clock()
        h = history(clock, max_age_seconds=10)
        add(h)
        clock.now += 11
        assert h.recent() == []


class TestKeepingATurnWhileItsDotIsOnTheChart:
    """A turn heard at or after `keep_heard_since()` is kept whatever its age: the chart still shows its qualifier dot."""

    def test_an_old_turn_stays_while_the_function_keeps_it(self):
        clock = Clock()
        h = history(clock, max_age_seconds=60, keep_heard_since=lambda: 100.0)
        add(h, heard_at=150.0)
        clock.now += 10_000
        assert len(h.recent()) == 1

    def test_it_goes_once_the_function_moves_past_it(self):
        reach, clock = [100.0], Clock()
        h = history(clock, max_age_seconds=60, keep_heard_since=lambda: reach[0])
        add(h, heard_at=150.0)
        clock.now += 10_000
        assert len(h.recent()) == 1
        reach[0] = 151.0
        assert h.recent() == []

    def test_the_limit_on_how_many_turns_still_holds_after_old_ones_are_dropped(self):
        clock = Clock()
        h = history(clock, max_age_seconds=60, max_records=3, keep_heard_since=lambda: 1000.0)
        add(h, "gone", heard_at=1.0)                       # old, and before the chart's reach: dropped when the clock moves on
        clock.now += 10_000
        h.recent()                                          # the drop rebuilds the list; the cap must survive it
        for index in range(5):
            add(h, f"turn {index}", heard_at=2000.0 + index)
        assert [record.hinge for record in h.recent()] == ["turn 4", "turn 3", "turn 2"]

    def test_a_turn_heard_exactly_at_that_time_is_kept(self):
        clock = Clock()
        h = history(clock, max_age_seconds=60, keep_heard_since=lambda: 150.0)
        add(h, heard_at=150.0)
        clock.now += 10_000
        assert len(h.recent()) == 1

    def test_a_turn_heard_before_it_goes_by_age(self):
        clock = Clock()
        h = history(clock, max_age_seconds=60, keep_heard_since=lambda: 150.0)
        add(h, heard_at=149.0)
        clock.now += 10_000
        assert h.recent() == []

    def test_a_turn_within_the_age_limit_is_kept_either_way(self):
        h = history(max_age_seconds=3600, keep_heard_since=lambda: 10 ** 9)
        add(h, heard_at=5.0)
        assert len(h.recent()) == 1

    def test_only_the_old_turns_the_chart_has_lost_go(self):
        clock = Clock()
        h = history(clock, max_age_seconds=60, keep_heard_since=lambda: 200.0)
        add(h, "on the chart", heard_at=250.0)
        add(h, "off the chart", heard_at=100.0)
        add(h, "also on the chart", heard_at=300.0)
        clock.now += 10_000
        assert [r.hinge for r in h.recent()] == ["also on the chart", "on the chart"]

    def test_a_kept_turn_can_be_fetched_and_given_an_outcome(self):
        clock = Clock()
        h = history(clock, max_age_seconds=60, keep_heard_since=lambda: 0.0)
        record = add(h, heard_at=150.0)
        clock.now += 10_000
        assert h.get(record.id) is not None and h.set_outcome(record.id, "printed") is True and h.get(record.id).outcome == "printed"

    def test_the_numbering_is_undisturbed(self):
        clock = Clock()
        h = history(clock, max_age_seconds=60, keep_heard_since=lambda: 0.0)
        add(h)
        clock.now += 10_000
        assert add(h).id == 2

    def test_the_most_turns_limit_still_applies(self):
        h = history(max_records=2, keep_heard_since=lambda: 0.0)
        for i in range(4):
            add(h, f"hinge {i}", heard_at=10.0 + i)
        assert [r.hinge for r in h.recent()] == ["hinge 3", "hinge 2"]

    def test_without_a_function_only_age_counts(self):
        clock = Clock()
        h = history(clock, max_age_seconds=60)
        add(h, heard_at=150.0)
        clock.now += 10_000
        assert h.recent() == []

    def test_no_time_means_only_age_counts(self, logged):
        clock = Clock()
        h = history(clock, max_age_seconds=60, keep_heard_since=lambda: None)
        add(h, heard_at=150.0)
        clock.now += 10_000
        assert h.recent() == [] and logged.of(h).ok()

    @pytest.mark.parametrize("bad", ["100", True, [1], float("nan"), float("inf")])
    def test_something_that_is_not_a_number_means_only_age_counts(self, bad):
        clock = Clock()
        h = history(clock, max_age_seconds=60, keep_heard_since=lambda: bad)
        add(h, heard_at=150.0)
        clock.now += 10_000
        assert h.recent() == []

    def test_a_function_that_fails_is_a_warning_and_only_age_counts(self, logged):
        def broken():
            raise RuntimeError("the secret hinge")
        clock = Clock()
        h = history(clock, max_age_seconds=60, keep_heard_since=broken)
        add(h, heard_at=150.0)
        clock.now += 10_000
        assert h.recent() == [] and len(logged.of(h).warnings()) >= 1
        assert "secret" not in "\n".join(logged.of(h).lines())

    def test_the_function_is_asked_without_the_lock_held(self):
        seen = []
        h = history(keep_heard_since=lambda: seen.append(h._lock.locked()) or None)
        add(h)
        h.recent()
        h.get(1)
        h.set_outcome(1, "printed")
        assert seen and not any(seen)


class TestWhenSeveralThreadsUseIt:
    def test_many_adders_and_a_reader_leave_every_record_whole(self):
        h = history(max_records=1000)
        errors = []

        def adder(name):
            for i in range(100):
                if add(h, f"{name} {i}") is None:
                    errors.append("not recorded")

        def reader():
            for _ in range(200):
                h.recent()

        threads = [threading.Thread(target=adder, args=(f"t{n}",)) for n in range(8)] + [threading.Thread(target=reader)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        records = h.recent()
        assert not errors and len(records) == 800 and h.total_added == 800
        assert sorted(r.id for r in records) == list(range(1, 801))


class TestTheLockAndTheMemory:
    def test_every_change_and_read_takes_the_lock(self):
        class SpyLock:
            entered = 0

            def __enter__(self):
                SpyLock.entered += 1

            def __exit__(self, *exc):
                return False

        h = history()
        h._lock = SpyLock()
        add(h)
        assert SpyLock.entered == 1
        h.recent()
        assert SpyLock.entered == 2
        h.get(1)
        assert SpyLock.entered == 3

    def test_old_records_are_dropped_when_a_new_one_arrives_even_if_nobody_reads(self):
        clock = Clock()
        h = history(clock, max_age_seconds=60)
        add(h, "old")
        clock.now += 100
        add(h, "new")
        assert len(h._records) == 1


class TestBadSettings:
    def test_strict_mode_with_good_settings_does_not_raise(self, logged):
        assert logged.of(history(strict=True)).ok()


class TestNothingSaidInTheRoomIsKept:
    def test_neither_the_hinge_nor_the_portent_reaches_the_log_or_the_report(self, logged):
        h = history()
        add(h, "My secret is the neighbor.", portent=portent("the neighbor keeps secret hours"))
        add(h, "", portent=None)
        add(h, "A hinge.", score="not a number")
        text = logged.text() + "\n".join(logged.of(h).lines())
        assert "secret" not in text and "neighbor" not in text and "hinge" not in text.replace("without a hinge", "")


class TestTheOutcome:
    """A record is added when the portent is written; how the turn ended is set afterwards."""

    def test_a_new_record_has_no_outcome_yet(self):
        assert add(history()).outcome is None

    def test_setting_it_keeps_everything_else_in_the_record(self):
        h = history()
        record = add(h, portent=portent("The ghosts."))
        assert h.set_outcome(record.id, "printed") is True
        again = h.get(record.id)
        assert again.outcome == "printed" and (again.id, again.at, again.hinge, again.score, again.bar, again.window_size, again.portent) == \
            (record.id, record.at, record.hinge, record.score, record.bar, record.window_size, record.portent)

    def test_it_is_set_on_the_right_record_and_the_order_is_unchanged(self):
        h = history()
        first, second, third = add(h), add(h), add(h)
        h.set_outcome(second.id, "too late to print")
        assert [r.outcome for r in h.recent()] == [None, "too late to print", None]
        assert [r.id for r in h.recent()] == [third.id, second.id, first.id]

    def test_the_outcome_can_be_changed(self):
        h = history()
        record = add(h)
        h.set_outcome(record.id, "waiting for the printer")
        h.set_outcome(record.id, "printed")
        assert h.get(record.id).outcome == "printed"

    def test_an_outcome_is_trimmed(self):
        h = history()
        record = add(h)
        h.set_outcome(record.id, "  printed ")
        assert h.get(record.id).outcome == "printed"

    def test_a_record_that_has_expired_or_never_was_changes_nothing(self, logged):
        clock = Clock()
        h = history(clock)
        record = add(h)
        clock.now += MONITOR.history_seconds + 1
        assert h.set_outcome(record.id, "printed") is False and h.set_outcome(999, "printed") is False
        assert h.recent() == [] and logged.of(h).ok()

    @pytest.mark.parametrize("bad", ["", "   ", None, 5, ["printed"]])
    def test_an_outcome_that_is_not_a_label_is_refused_with_a_warning(self, bad, logged):
        h = history()
        record = add(h)
        assert h.set_outcome(record.id, bad) is False
        assert h.get(record.id).outcome is None and len(logged.of(h).warnings()) == 1

    def test_in_strict_mode_a_bad_outcome_raises(self):
        h = history(strict=True)
        record = add(h)
        with pytest.raises(TurnHistoryError):
            h.set_outcome(record.id, "")

    def test_setting_outcomes_from_two_threads_loses_none(self):
        h = history()
        records = [add(h) for _ in range(40)]

        def label(subset, name):
            for record in subset:
                h.set_outcome(record.id, name)
        threads = [threading.Thread(target=label, args=(records[:20], "a")), threading.Thread(target=label, args=(records[20:], "b"))]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=5)
        assert sorted(r.outcome for r in h.recent()) == ["a"] * 20 + ["b"] * 20
