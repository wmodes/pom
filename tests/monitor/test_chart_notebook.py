"""Tests for pom.monitor.chart_notebook: every attempt as numbers, in memory only."""
import threading

import pytest

from pom.defaults import ChartSettings, MonitorSettings
from pom.monitor.chart_notebook import (ChartNotebook, ChartNotebookError, NotebookEntry)
from pom.monitor.silence_compressor import SilenceShape


def shaped(options):
    """The tests say a silence in plain terms, `longest_silence_seconds` and `head_seconds` (how much of its start is drawn at true scale); the notebook is
    given the one SilenceShape those make: the cut takes what the two sides leave of the longest silence."""
    if "longest_silence_seconds" in options or "head_seconds" in options:
        longest, head = options.pop("longest_silence_seconds", 300.0), options.pop("head_seconds", 0.0)
        options["silence_shape"] = SilenceShape(longest, longest - 2.0 * head)
    chart = ChartSettings(window_minutes=options.pop("max_age_seconds") / 60.0) if "max_age_seconds" in options else ChartSettings()
    monitor = MonitorSettings(chart_notebook_max_entries=options.pop("max_entries")) if "max_entries" in options else MonitorSettings()
    return dict(options, chart=chart, monitor=monitor)


def notebook(**options):
    return ChartNotebook(**shaped(options))


def feed(t, scores, start=0.0, step=1.0, bar=5.0):
    for i, score in enumerate(scores):
        t.add(score, bar, start + i * step)


class TestTheDefaults:
    def test_the_starting_values(self):
        assert (ChartSettings().window_minutes * 60.0, MonitorSettings().chart_notebook_max_entries) == (1800.0, 5000)

    def test_good_settings_are_quiet(self, logged):
        assert logged.of(notebook()).ok() and logged.of(notebook(max_age_seconds=0.001, max_entries=1)).ok()

    def test_it_starts_empty(self):
        t = notebook()
        assert t.recent() == [] and t.latest_at is None


class TestAdding:
    def test_a_point_keeps_the_numbers_given(self):
        t = notebook()
        assert t.add(6.5, 6.2, 12.5, True) is True
        assert t.recent() == [NotebookEntry(12.5, 6.5, 6.2, True)]

    def test_an_attempt_keeps_what_was_heard(self):
        t = notebook()
        t.add(6.5, 6.2, 12.5, True, "a fish this big")
        assert t.recent() == [NotebookEntry(12.5, 6.5, 6.2, True, text="a fish this big")]

    def test_an_attempt_given_no_words_has_none(self):
        t = notebook()
        t.add(3.0, 5.0, 1.0)
        assert t.recent()[0].text == ""

    def test_a_point_is_not_a_qualifier_unless_said_so(self):
        t = notebook()
        t.add(3.0, 5.0, 1.0)
        assert t.recent()[0].qualified is False

    def test_a_sentence_with_no_bar_yet_is_kept(self):
        t = notebook()
        t.add(3.0, None, 1.0)
        assert t.recent()[0].bar is None

    @pytest.mark.parametrize("bar", ["5", float("nan"), float("inf"), True, [1]])
    def test_a_bar_that_is_not_a_number_is_none(self, bar):
        t = notebook()
        t.add(3.0, bar, 1.0)
        assert t.recent()[0].bar is None

    def test_numbers_are_stored_as_floats(self):
        t = notebook()
        t.add(3, 5, 1)
        p = t.recent()[0]
        assert all(isinstance(v, float) for v in (p.at, p.score, p.bar))

    def test_a_zero_score_is_a_real_score(self):
        t = notebook()
        assert t.add(0, 0, 0) is True and len(t.recent()) == 1

    def test_the_points_come_back_oldest_first(self):
        t = notebook()
        feed(t, [1, 2, 3])
        assert [p.score for p in t.recent()] == [1.0, 2.0, 3.0]

    def test_the_list_is_a_copy(self):
        t = notebook()
        feed(t, [1, 2])
        t.recent().clear()
        assert len(t.recent()) == 2

    def test_a_point_cannot_be_changed(self):
        t = notebook()
        t.add(1, 1, 1)
        with pytest.raises(AttributeError):
            t.recent()[0].score = 9.0

    def test_the_newest_audio_time_is_known(self):
        t = notebook()
        feed(t, [1, 2, 3], start=10.0, step=5.0)
        assert t.latest_at == 20.0


class TestWhatCannotBeKept:
    @pytest.mark.parametrize("score", [None, "7", float("nan"), float("inf"), True, [7]])
    def test_a_score_that_is_not_a_number_is_not_kept(self, score, logged):
        t = notebook()
        assert t.add(score, 5.0, 1.0) is False
        assert t.recent() == [] and len(logged.of(t).warnings()) == 1

    @pytest.mark.parametrize("at", [None, "7", float("nan"), float("inf"), True, [7]])
    def test_a_time_that_is_not_a_number_is_the_stream_time_now(self, at, logged):
        """The dot is drawn where the room is, not thrown away."""
        t = notebook(stream_now=lambda: 42.0)
        assert t.add(5.0, 5.0, at) is True
        assert [entry.at for entry in t.recent()] == [42.0] and len(logged.of(t).warnings()) == 1
        assert logged.of(t).warnings()[0].startswith("ChartNotebook.add was given an at of")

    @pytest.mark.parametrize("text", [None, 7, b"words", ["words"]])
    def test_text_that_is_not_a_string_is_kept_as_no_words(self, text, logged):
        """The dot is still drawn; only its words are lost."""
        t = notebook()
        assert t.add(5.0, 5.0, 1.0, False, text) is True
        assert [entry.text for entry in t.recent()] == [""] and len(logged.of(t).warnings()) == 1
        assert logged.of(t).warnings()[0].startswith("ChartNotebook.add was given a text")

    def test_a_score_below_zero_is_zero(self):
        t = notebook()
        t.add(-2.0, 5.0, 1.0)
        assert [entry.score for entry in t.recent()] == [0.0]

    def test_strict_mode_raises_for_it(self):
        with pytest.raises(ChartNotebookError):
            notebook(strict=True).add("x", 5.0, 1.0)


class TestForgetting:
    def test_points_older_than_the_limit_before_the_newest_are_dropped(self):
        t = notebook(max_age_seconds=60)
        feed(t, [1, 2, 3], start=0.0, step=1.0)
        t.add(4.0, 5.0, 100.0)
        assert [p.score for p in t.recent()] == [4.0]

    def test_a_point_exactly_at_the_limit_is_kept(self):
        t = notebook(max_age_seconds=60)
        t.add(1.0, 5.0, 0.0)
        t.add(2.0, 5.0, 60.0)
        assert len(t.recent()) == 2
        t.add(3.0, 5.0, 60.5)
        assert [p.score for p in t.recent()] == [2.0, 3.0]

    def test_time_is_the_audio_time_not_the_wall_clock(self):
        t = notebook(max_age_seconds=60)
        t.add(1.0, 5.0, 0.0)
        t.add(2.0, 5.0, 30.0)                                # a fast replay: no wall-clock time passes at all
        assert len(t.recent()) == 2

    def test_the_oldest_go_first_when_there_are_too_many(self):
        t = notebook(max_entries=3)
        feed(t, [1, 2, 3, 4, 5])
        assert [p.score for p in t.recent()] == [3.0, 4.0, 5.0]

    def test_the_age_limit_is_a_setting(self):
        t = notebook(max_age_seconds=10)
        feed(t, [1, 2], start=0.0, step=11.0)
        assert [p.score for p in t.recent()] == [2.0]


class TestAskingForAStretch:
    def test_only_the_last_so_many_seconds_before_the_newest_point(self):
        t = notebook()
        feed(t, list(range(11)), start=0.0, step=1.0)
        assert [p.score for p in t.recent(3)] == [7.0, 8.0, 9.0, 10.0]

    def test_a_stretch_longer_than_everything_gives_everything(self):
        t = notebook()
        feed(t, [1, 2, 3])
        assert len(t.recent(1000)) == 3

    def test_a_stretch_of_nothing_when_empty_is_empty(self):
        assert notebook().recent(30) == []

    def test_no_stretch_means_everything_kept(self):
        t = notebook()
        feed(t, [1, 2, 3])
        assert len(t.recent(None)) == 3


class TestWhenSeveralThreadsUseIt:
    def test_many_adders_and_a_reader_leave_every_point_whole(self):
        t = notebook(max_entries=2000, max_age_seconds=10 ** 9)
        errors = []

        def adder(base):
            for i in range(100):
                if not t.add(float(i % 9), 5.0, base + i):
                    errors.append("not kept")

        def reader():
            for _ in range(200):
                t.recent(50)

        threads = [threading.Thread(target=adder, args=(n * 1000,)) for n in range(8)] + [threading.Thread(target=reader)]
        for th in threads:
            th.start()
        for th in threads:
            th.join()
        assert not errors and len(t.recent()) == 800


class TestTheLockAndTheMemory:
    def test_every_change_and_read_takes_the_lock(self):
        class SpyLock:
            entered = 0

            def __enter__(self):
                SpyLock.entered += 1

            def __exit__(self, *exc):
                return False

        t = notebook()
        t._lock = SpyLock()
        t.add(1, 1, 1)
        assert SpyLock.entered == 1
        t.recent()
        assert SpyLock.entered == 2
        t.latest_at
        assert SpyLock.entered == 3
        t.earliest_at
        assert SpyLock.entered == 4

    def test_old_points_are_dropped_as_new_ones_arrive_even_if_nobody_reads(self):
        t = notebook(max_age_seconds=60)
        t.add(1, 1, 0.0)
        t.add(2, 1, 100.0)
        assert len(t._entries) == 1


class TestBadSettings:
    def test_strict_mode_with_good_settings_does_not_raise(self, logged):
        assert logged.of(notebook(strict=True)).ok()


class TestNothingIsLogged:
    def test_no_value_reaches_the_log_or_the_report(self, logged):
        t = notebook()
        t.add(7.123456, 6.654321, 99.0, True, "a secret sentence")
        t.add("secret", 1.0, 1.0)
        t.add(3.0, 1.0, 100.0, False, b"secret bytes")
        assert "7.123456" not in logged.text() + "\n".join(logged.of(t).lines())
        assert "secret" not in logged.text() + "\n".join(logged.of(t).lines())


class TestEarliestAt:
    """`earliest_at` is how far back the chart can reach: the oldest attempt held (the turn history keeps a turn while its dot is that recent)."""

    def test_an_empty_notebook_has_none(self):
        assert notebook().earliest_at is None

    def test_it_is_the_oldest_attempt(self):
        t = notebook()
        t.add(3.0, 5.0, 40.0)
        t.add(4.0, 5.0, 90.0)
        assert t.earliest_at == 40.0

    def test_a_tick_before_the_first_attempt_is_not_an_attempt(self):
        t = with_ticks(began_at=0.0)
        t.add(3.0, 5.0, 100.0)                                       # the tick at 60 is written before it
        assert t.ticks()[0].at == 60.0 and t.earliest_at == 100.0

    def test_it_moves_up_as_the_oldest_is_forgotten(self):
        t = notebook(max_age_seconds=60, longest_silence_seconds=10 ** 9)
        t.add(3.0, 5.0, 0.0)
        t.add(3.0, 5.0, 100.0)
        assert t.earliest_at == 100.0


class TestHoldsEverything:
    """`holds_everything` is True while no attempt has been forgotten, so the chart knows the notebook reaches back to the stream's start."""

    def test_an_empty_notebook_holds_everything(self):
        assert notebook().holds_everything is True

    def test_after_some_attempts_it_still_does(self):
        t = notebook()
        feed(t, [1, 2, 3])
        assert t.holds_everything is True

    def test_an_attempt_forgotten_for_age_ends_it(self):
        t = notebook(max_age_seconds=60)
        feed(t, [1, 2, 3], start=0.0)
        t.add(4.0, 5.0, 100.0)
        assert t.holds_everything is False

    def test_an_attempt_forgotten_for_room_ends_it(self):
        t = notebook(max_entries=3)
        feed(t, [1, 2, 3])
        assert t.holds_everything is True
        t.add(4.0, 5.0, 10.0)
        assert t.holds_everything is False

    def test_it_stays_false(self):
        t = notebook(max_entries=2)
        feed(t, [1, 2, 3, 4])
        feed(t, [5], start=100.0)
        assert t.holds_everything is False

    def test_a_point_that_could_not_be_kept_does_not_count_as_forgotten(self):
        t = notebook()
        t.add("x", 5.0, 1.0)
        assert t.holds_everything is True and t.recent() == []

    def test_it_takes_the_lock(self):
        t = notebook()
        t._lock.acquire()
        asker = threading.Thread(target=lambda: t.holds_everything)
        try:
            asker.start()
            asker.join(0.2)
            assert asker.is_alive()
        finally:
            t._lock.release()
            asker.join(2)


def grid(interval=60.0, anchor=5.85, bar=lambda at: 6.0, asked=None):
    """A stand-in for the bar's `ticks_between`: a tick every `interval` seconds from 0, as the real one has (the start's own tick included when it falls on one)."""
    def source(start, end):
        if asked is not None:
            asked.append((start, end))
        first = int(-(-start // interval))
        return [(k * interval, anchor, bar(k * interval)) for k in range(first, int(end // interval) + 1)]
    return source


def with_ticks(**options):
    options.setdefault("ticks_source", grid())
    options.setdefault("began_at", 0.0)
    return ChartNotebook(**shaped(options))


class TestTicksAreEntriesToo:
    """The ticks since the previous attempt are written down, with the bar at each, when the next attempt arrives."""

    def test_an_attempt_writes_the_ticks_since_the_one_before(self):
        t = with_ticks()
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 200.0)
        assert [tick.at for tick in t.ticks()] == [60.0, 120.0, 180.0]

    def test_a_tick_hears_nothing_whatever_the_attempts_around_it_heard(self):
        t = with_ticks()
        t.add(3.0, 5.0, 10.0, False, "a fish")
        t.add(4.0, 5.0, 200.0, False, "a whale")
        assert {tick.text for tick in t.ticks()} == {""} and [a.text for a in t.recent()] == ["a fish", "a whale"]

    def test_a_tick_carries_the_anchor_score_and_the_bar_at_that_tick(self):
        t = with_ticks(ticks_source=grid(anchor=5.85, bar=lambda at: 7.0 - at / 100.0))
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 130.0)
        assert t.ticks() == [NotebookEntry(60.0, 5.85, 6.4, False, "tick"), NotebookEntry(120.0, 5.85, 5.8, False, "tick")]

    def test_a_tick_is_never_a_qualifier(self):
        t = with_ticks()
        t.add(9.0, 5.0, 10.0, True)
        t.add(9.0, 5.0, 100.0, True)
        assert not any(tick.qualified for tick in t.ticks())

    def test_a_tick_with_no_bar_yet_is_kept_with_none(self):
        t = with_ticks(ticks_source=grid(bar=lambda at: None))
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 100.0)
        assert [tick.bar for tick in t.ticks()] == [None]

    def test_the_attempts_and_the_ticks_are_kept_apart(self):
        t = with_ticks()
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 200.0)
        assert [e.kind for e in t.recent()] == ["attempt", "attempt"] and {e.kind for e in t.ticks()} == {"tick"}

    def test_the_ticks_come_before_the_attempt_in_time_order(self):
        t = with_ticks()
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 200.0)
        assert [e.at for e in t._entries] == sorted(e.at for e in t._entries)

    def test_the_source_is_asked_from_the_previous_attempt_to_this_one(self):
        asked = []
        t = with_ticks(ticks_source=grid(asked=asked))
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 200.0)
        assert asked == [(0.0, 10.0), (10.0, 200.0)]

    def test_before_the_first_attempt_it_starts_from_the_streams_start(self):
        t = with_ticks(began_at=0.0)
        t.add(3.0, 5.0, 150.0)
        assert [tick.at for tick in t.ticks()] == [60.0, 120.0]

    def test_with_no_start_known_the_first_attempt_has_no_ticks_before_it(self):
        asked = []
        t = ChartNotebook(ChartSettings(), MonitorSettings(), ticks_source=grid(asked=asked))
        t.add(3.0, 5.0, 150.0)
        assert t.ticks() == [] and asked == []

    def test_a_tick_that_falls_on_an_attempt_is_written_once(self):
        t = with_ticks()
        t.add(3.0, 5.0, 60.0)
        t.add(3.0, 5.0, 190.0)
        assert [tick.at for tick in t.ticks()] == [60.0, 120.0, 180.0]

    def test_a_tick_that_falls_on_the_attempt_is_written_before_it(self):
        t = with_ticks()
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 120.0)
        assert [tick.at for tick in t.ticks()] == [60.0, 120.0]

    def test_without_a_ticks_source_there_are_none(self):
        t = ChartNotebook(ChartSettings(), MonitorSettings(), began_at=0.0)
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 200.0)
        assert t.ticks() == []

    def test_a_tick_is_not_a_latest_attempt(self):
        t = with_ticks()
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 200.0)
        assert t.latest_at == 200.0

    def test_an_attempt_that_is_refused_writes_no_ticks(self):
        asked = []
        t = with_ticks(ticks_source=grid(asked=asked))
        t.add(3.0, 5.0, 10.0)
        assert t.add("x", 5.0, 200.0) is False
        assert t.ticks() == [] and len(asked) == 1


class TestNoTicksForASilence:
    """A stretch longer than the longest silence is drawn as a break, with what is inside hidden, so nothing is written for it."""

    def test_a_silence_between_attempts_gets_no_ticks(self):
        t = with_ticks(longest_silence_seconds=300.0)
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 10.0 + 53_000.0)                           # fifteen hours quiet
        assert t.ticks() == []

    def test_and_the_bar_is_not_even_asked(self):
        asked = []
        t = with_ticks(longest_silence_seconds=300.0, ticks_source=grid(asked=asked))
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 5000.0)
        assert asked == [(0.0, 10.0)]

    def test_exactly_the_longest_silence_is_not_a_silence(self):
        t = with_ticks(longest_silence_seconds=300.0)
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 310.0)
        assert [tick.at for tick in t.ticks()] == [60.0, 120.0, 180.0, 240.0, 300.0]

    def test_a_second_over_is(self):
        t = with_ticks(longest_silence_seconds=300.0)
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 311.0)
        assert t.ticks() == []

    def test_a_quiet_start_is_a_silence_too(self):
        t = with_ticks(longest_silence_seconds=300.0, began_at=0.0)
        t.add(3.0, 5.0, 4000.0)
        assert t.ticks() == []

    def test_after_a_silence_the_next_gap_gets_its_ticks_again(self):
        t = with_ticks(longest_silence_seconds=300.0)
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 5000.0)
        t.add(3.0, 5.0, 5200.0)
        assert [tick.at for tick in t.ticks()] == [5040.0, 5100.0, 5160.0]

    def test_two_attempts_at_the_same_moment_do_not_ask_the_bar_again(self):
        asked = []
        t = with_ticks(ticks_source=grid(asked=asked))
        t.add(3.0, 5.0, 100.0)
        t.add(4.0, 5.0, 100.0)
        assert asked == [(0.0, 100.0)]

    def test_the_longest_silence_is_the_one_given(self):
        t = with_ticks(longest_silence_seconds=100.0)
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 200.0)
        assert t.ticks() == []


class TestTicksAndTheLimits:
    def test_ticks_are_forgotten_with_the_attempts_by_age(self):
        t = with_ticks(max_age_seconds=100.0)
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 250.0)                                      # ticks 60 .. 240 are written; the newest entry is 250, so those before 150 go
        assert [tick.at for tick in t.ticks()] == [180.0, 240.0]

    def test_in_a_long_silence_nothing_is_forgotten_ticks_included(self):
        t = with_ticks(longest_silence_seconds=1000.0)
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 400.0)
        before = (len(t.recent()), len(t.ticks()))
        assert before == (2, 6) and (len(t.recent()), len(t.ticks())) == before

    def test_the_limit_counts_ticks_too(self):
        t = with_ticks(max_entries=4, longest_silence_seconds=1000.0)
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 400.0)
        assert len(t._entries) == 4 and t.holds_everything is False

    def test_it_holds_everything_while_nothing_is_forgotten_ticks_included(self):
        t = with_ticks()
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 200.0)
        assert t.holds_everything is True


class TestWhenTheBarCannotBeAsked:
    def test_a_failing_source_is_a_warning_and_the_attempt_is_kept(self, logged):
        def broken(start, end):
            raise RuntimeError("the secret in the room")
        t = with_ticks(ticks_source=broken, began_at=None)
        t.add(3.0, 5.0, 10.0)
        assert t.add(4.0, 5.0, 200.0) is True and t.ticks() == [] and len(t.recent()) == 2
        assert logged.of(t).warnings() and "secret" not in " ".join(logged.of(t).warnings())

    def test_in_strict_mode_it_raises(self):
        def broken(start, end):
            raise RuntimeError("x")
        t = with_ticks(ticks_source=broken, strict=True, began_at=None)
        t.add(3.0, 5.0, 10.0)
        with pytest.raises(ChartNotebookError):
            t.add(4.0, 5.0, 200.0)

    def test_a_tick_without_a_number_is_skipped_with_a_warning(self, logged):
        t = with_ticks(ticks_source=lambda start, end: [("x", 5.0, 6.0), (60.0, "y", 6.0), (90.0, 5.0, 6.0), "junk"], began_at=None)
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 200.0)
        assert [tick.at for tick in t.ticks()] == [90.0] and len(logged.of(t).warnings()) == 3

    def test_ticks_outside_the_stretch_asked_for_are_not_kept(self):
        t = with_ticks(ticks_source=lambda start, end: [(5.0, 5.0, 6.0), (100.0, 5.0, 6.0), (999.0, 5.0, 6.0)], began_at=None)
        t.add(3.0, 5.0, 10.0)
        t.add(4.0, 5.0, 200.0)
        assert [tick.at for tick in t.ticks()] == [100.0]

    def test_the_bar_is_asked_without_the_lock_held(self):
        seen = []
        t = ChartNotebook(ChartSettings(), MonitorSettings(), ticks_source=lambda start, end: seen.append(len(t.recent())) or [], began_at=0.0)          # would hang if `add` still held the lock
        asker = threading.Thread(target=lambda: t.add(3.0, 5.0, 10.0))
        asker.start()
        asker.join(2)
        assert not asker.is_alive() and seen == [0]

    @pytest.mark.parametrize("bad", [300, "x", (300.0, 0.0), 0, object()])
    def test_a_silence_shape_that_is_not_one_is_a_warning_and_the_default(self, bad, logged):
        t = with_ticks(silence_shape=bad)
        assert len(logged.of(t).warnings()) == 1 and "silence_shape" in logged.of(t).warnings()[0]
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 310.0)
        t.add(3.0, 5.0, 700.0)
        assert [tick.at for tick in t.ticks()][-1] == 300.0 and 360.0 not in [tick.at for tick in t.ticks()]


class TestTheFirstMinutesOfASilence:
    """An attempt works out the ticks for the first `head_seconds` after it while the bar holds its scores; they are written only if a silence follows."""

    def test_an_attempt_holds_the_ticks_for_its_first_minutes(self):
        t = with_ticks(head_seconds=150.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        assert [tick.at for tick in t.head_ticks()] == [60.0, 120.0] and all(tick.kind == "tick" for tick in t.head_ticks())

    def test_they_are_not_written_yet(self):
        t = with_ticks(head_seconds=150.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        assert t.ticks() == []

    def test_with_no_head_there_are_none(self):
        t = with_ticks(head_seconds=0.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        assert t.head_ticks() == []

    def test_the_next_attempt_replaces_them_with_its_own(self):
        t = with_ticks(head_seconds=150.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 100.0)
        assert [tick.at for tick in t.head_ticks()] == [120.0, 180.0, 240.0]                  # 100 to 250

    def test_a_silence_writes_only_the_first_minutes(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 50_000.0)
        assert [tick.at for tick in t.ticks()] == [60.0, 120.0, 49_860.0, 49_920.0, 49_980.0]       # its first 150 s and its last 150 s: nothing between

    def test_and_the_bar_is_not_asked_for_the_cut(self):
        asked = []
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, ticks_source=grid(asked=asked), began_at=None)
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 50_000.0)
        assert asked == [(10.0, 160.0), (49_850.0, 50_000.0), (50_000.0, 50_150.0)]            # the first attempt's first minutes, the silence's last, the next's first

    def test_a_gap_that_is_not_a_silence_writes_every_tick_between_instead(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        t.add(3.0, 5.0, 250.0)
        assert [tick.at for tick in t.ticks()] == [60.0, 120.0, 180.0, 240.0]

    def test_after_a_quiet_start_the_first_minutes_run_from_the_streams_start(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, began_at=0.0)
        t.add(3.0, 5.0, 4000.0)
        assert [tick.at for tick in t.ticks()] == [60.0, 120.0, 3900.0, 3960.0]                    # the start's first 150 s and the 150 s before the attempt

    def test_with_no_shape_given_a_silence_has_no_true_scale_sides_and_nothing_is_said(self, logged):
        t = with_ticks()
        t.add(3.0, 5.0, 10.0)
        assert logged.of(t).ok() and t.head_ticks() == []


class TestReadingTheTicksAsOfNow:
    """`ticks_up_to` is all the page asks: the ones written, the first minutes of a silence under way, and the last minutes before now, worked out fresh."""

    def test_a_short_quiet_stretch_is_every_tick_since_the_attempt(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        assert [tick.at for tick in t.ticks_up_to(200.0)] == [60.0, 120.0, 180.0]

    def test_a_silence_is_its_first_minutes_and_its_last_and_nothing_between(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        assert [tick.at for tick in t.ticks_up_to(10_010.0)] == [60.0, 120.0, 9900.0, 9960.0]

    def test_the_ticks_written_before_are_first(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, began_at=0.0)
        t.add(3.0, 5.0, 130.0)
        t.add(3.0, 5.0, 30_000.0)
        got = [tick.at for tick in t.ticks_up_to(30_100.0)]
        assert got[:2] == [60.0, 120.0] and got == sorted(got) and got[-1] == 30_060.0

    def test_looking_writes_nothing(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        t.ticks_up_to(10_010.0)
        assert t.ticks() == [] and len(t._entries) == 1

    def test_a_quiet_start_that_is_short_is_every_tick_since_the_start(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, began_at=0.0)
        assert [tick.at for tick in t.ticks_up_to(200.0)] == [60.0, 120.0, 180.0]

    def test_a_quiet_start_that_is_long_is_its_first_and_last_minutes(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, began_at=0.0)
        assert [tick.at for tick in t.ticks_up_to(10_010.0)] == [60.0, 120.0, 9900.0, 9960.0]

    def test_with_no_start_known_and_no_attempt_there_is_nothing(self):
        t = with_ticks(began_at=None)
        assert t.ticks_up_to(500.0) == []

    def test_without_a_ticks_source_only_what_was_written(self):
        t = ChartNotebook(ChartSettings(), MonitorSettings(), began_at=0.0)
        t.add(3.0, 5.0, 10.0)
        assert t.ticks_up_to(500.0) == []

    @pytest.mark.parametrize("now", ["x", None, float("nan")])
    def test_a_time_that_is_not_a_number_gives_what_was_written(self, now):
        t = with_ticks(head_seconds=150.0, began_at=0.0)
        t.add(3.0, 5.0, 130.0)
        assert [tick.at for tick in t.ticks_up_to(now)] == [60.0, 120.0]

    def test_a_clock_before_the_newest_attempt_gives_what_was_written(self):
        t = with_ticks(began_at=0.0)
        t.add(3.0, 5.0, 130.0)
        assert [tick.at for tick in t.ticks_up_to(50.0)] == [60.0, 120.0]

    def test_with_no_head_a_silence_has_only_what_was_written(self):
        t = with_ticks(head_seconds=0.0, longest_silence_seconds=300.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        assert t.ticks_up_to(10_010.0) == []

    def test_a_silence_just_over_the_limit_does_not_draw_a_tick_twice(self):
        t = with_ticks(head_seconds=100.0, longest_silence_seconds=300.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        got = [tick.at for tick in t.ticks_up_to(320.0)]
        assert got == sorted(set(got)) and got == [60.0, 240.0, 300.0]

    def test_a_failing_source_is_a_warning_and_what_was_written(self, logged):
        calls = []

        def source(start, end):
            calls.append(1)
            if len(calls) > 1:
                raise RuntimeError("the secret in the room")
            return []
        t = with_ticks(ticks_source=source, began_at=None, head_seconds=100.0)
        t.add(3.0, 5.0, 10.0)
        assert t.ticks_up_to(200.0) == [] and logged.of(t).warnings() and "secret" not in " ".join(logged.of(t).warnings())


class TestWhatTheNotebookKeeps:
    """Retention is in drawn time: a silence counts as the width the chart draws it, however long it was."""

    def test_reading_exactly_the_longest_silence_after_an_attempt_is_still_every_tick(self):
        t = with_ticks(head_seconds=100.0, longest_silence_seconds=300.0, began_at=None)
        t.add(3.0, 5.0, 10.0)
        assert [tick.at for tick in t.ticks_up_to(310.0)] == [60.0, 120.0, 180.0, 240.0, 300.0]

    def test_an_attempt_before_the_cutoff_stays_while_the_silence_after_it_reaches_into_the_chart(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, max_age_seconds=150.0, began_at=None)
        t.add(3.0, 5.0, 0.0)
        t.add(3.0, 5.0, 5000.0)                                    # a silence: drawn 300 wide, so the first attempt is 300 back, over the 150 kept
        t.add(3.0, 5.0, 5100.0)
        assert 0.0 in [entry.at for entry in t.recent()]           # but its silence reaches into the chart, so the chart needs it to draw the break

    def test_but_not_when_the_silence_is_wholly_off_the_chart(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, max_age_seconds=150.0, began_at=None)
        t.add(3.0, 5.0, 0.0)
        t.add(3.0, 5.0, 5000.0)
        for at in (5100.0, 5200.0, 5300.0, 5400.0):                 # 400 s more: the silence ended more than 150 drawn seconds ago
            t.add(3.0, 5.0, at)
        assert 0.0 not in [entry.at for entry in t.recent()]

    def test_the_first_minutes_of_a_silence_stay_with_the_attempt_that_begins_it(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, max_age_seconds=290.0, began_at=None)
        t.add(3.0, 5.0, 0.0)
        t.add(3.0, 5.0, 5000.0)
        t.add(3.0, 5.0, 5100.0)                                    # drawn 400: the cutoff is 110, past the tick at 60, but the silence reaches in
        assert [tick.at for tick in t.ticks() if tick.at < 1000.0] == [60.0, 120.0]

    def test_a_long_silence_does_not_push_the_history_before_it_out(self):
        t = with_ticks(head_seconds=150.0, longest_silence_seconds=300.0, max_age_seconds=1800.0, began_at=None)
        for at in (0.0, 100.0, 200.0):
            t.add(3.0, 5.0, at)
        t.add(3.0, 5.0, 15 * 3600.0)                               # fifteen hours of quiet, and the attempts before it are still there
        assert [entry.at for entry in t.recent()][:3] == [0.0, 100.0, 200.0]


class TestTheTicksAreAskedAtACheckedTime:
    def test_a_time_that_is_not_a_number_is_the_stream_time_now_with_a_warning(self, logged):
        t = notebook(stream_now=lambda: 42.0)
        t.ticks_up_to(float("nan"))
        assert logged.of(t).warnings() == ["ChartNotebook.ticks_up_to was given a now of NaN, which is not a number of at least 0; using 42"]

    def test_the_tick_writer_is_handed_the_notebooks_stream_clock(self, logged):
        t = notebook(began_at="soon", stream_now=lambda: 42.0)
        assert logged.of(t).warnings() == ["TickWriter.__init__ was given a began_at of a str, which is not a number of at least 0; using 42"]
