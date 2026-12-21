"""Tests for pom.conductor.hinge_finder: sound in, hinges out.

The TranscriptionPipeline and the Scorer are small fakes (what they do is tested elsewhere); the TakeCutter and the
BarKeeper are the real ones, because how the finder joins them is the point.
"""

import pytest

from pom.defaults import ListeningSettings, QualifyingSettings
from pom.listening.transcription_pipeline import TranscriptionPipeline
from pom.listening.whisper_model_client import Segment
from pom.listening import ClipLevel, Take, TakeCutter
from pom.listening.take_cutter import Clip
from pom.conductor import HingeFinder
from pom.qualifying import Attempt, BarKeeper, PercentileBar, Ruling
from pom.qualifying.demo_mode_switch import DemoModeSwitch
from pom.qualifying.silent_mode_switch import SilentModeSwitch
from pom.scoring import ScoredBy, ScoredClip

QUIET = 2.0
LOUD = 9.0


class FakeTranscriptionPipeline:
    """Hears the segments it was given, then ends. A test sets `paused` (or an `on_each` hook does) to play a turn beginning."""

    def __init__(self, segments, on_each=None):
        self.segments, self.closed = list(segments), 0
        self.paused, self.on_each = False, on_each

    def hear(self):
        for number, heard in enumerate(self.segments):
            if self.on_each:
                self.on_each(self, number)         # a hook that plays what the Conductor does between takes
            yield heard

    def close(self):
        self.closed += 1


class FakeScorer:
    """Scores a text with the number it was told (3.0 if it was not told), and keeps a record of what it was asked."""

    def __init__(self, scores=None, scored_by=ScoredBy.MODEL):
        self.scores, self.scored_by, self.asked = dict(scores or {}), scored_by, []
        self.clips = []

    def score(self, clip):
        self.clips.append(clip)
        self.asked.append((clip.text, clip.heard_at))
        return ScoredClip(clip, self.scores.get(clip.text, 3.0), self.scored_by)

    def score_text(self, text, heard_at=0.0):
        return self.score(Clip(text, ClipLevel.SENTENCE, heard_at))


class FixedTakeCutter:
    """Cuts every text into the clips it was given."""

    def __init__(self, clips):
        self.clips = clips

    def split(self, text, heard_at=0.0):
        return list(self.clips)


def segment(words="", ends_at=10.0, kind="speech", room_tone=()):
    return Take(words if words else "", kind if words else "", tuple(room_tone), ends_at)


def bar_keeper(min_scores=3, cooldown=60.0):
    """A BarKeeper over a PercentileBar whose starting line is out of reach (1000), so nothing qualifies until `min_scores` scores are heard."""
    settings = QualifyingSettings(bar_percentile=100.0, window_seconds=300.0, min_scores=min_scores, starting_bar=1000.0, cooldown_seconds=cooldown)
    return BarKeeper(PercentileBar(settings), settings)


def finder(segments, scores=None, score_room_tone=False, take_cutter=None, scored_by=ScoredBy.MODEL, demo=None, qualifying=None,
           on_each=None, silent=None, **tracking):
    pipeline, scorer = FakeTranscriptionPipeline(segments, on_each=on_each), FakeScorer(scores, scored_by)
    made = HingeFinder(pipeline, take_cutter or TakeCutter(ListeningSettings()), scorer, bar_keeper(**tracking),
                       ListeningSettings(score_room_tone=score_room_tone), qualifying=qualifying, demo=demo, silent=silent)
    return made, pipeline, scorer


def found(made):
    return list(made.find())


class TestWhatIsYielded:
    def test_each_sentence_is_yielded_in_order_with_its_text_and_time(self):
        made, _, _ = finder([segment("It is late. The dog barks.", ends_at=12.5)])
        sentences = found(made)
        assert [(s.text, s.heard_at) for s in sentences] == [("It is late.", 12.5), ("The dog barks.", 12.5)]
        assert all(isinstance(s, Attempt) for s in sentences)

    def test_the_kind_of_the_words_is_passed_on(self):
        made, _, _ = finder([segment("Hello there.", kind="speech"), segment("Sing along.", ends_at=20.0, kind="lyrics")])
        assert [s.kind for s in found(made)] == ["speech", "lyrics"]

    def test_the_score_and_what_made_it_are_passed_on(self):
        made, _, _ = finder([segment("A strange line.")], scores={"A strange line.": 6.5})
        sentence = found(made)[0]
        assert sentence.score == 6.5 and sentence.scored_by is ScoredBy.MODEL

    def test_a_segment_with_nothing_in_it_yields_nothing(self):
        made, _, scorer = finder([segment()])
        assert found(made) == [] and scorer.asked == []

    def test_only_whole_sentences_are_scored(self):
        clips = [Clip("whole sentence here", ClipLevel.SENTENCE), Clip("a clause", ClipLevel.CLAUSE),
                     Clip("a phrase", ClipLevel.PHRASE)]
        made, _, scorer = finder([segment("whole sentence here, a clause")], take_cutter=FixedTakeCutter(clips))
        assert [s.text for s in found(made)] == ["whole sentence here"]
        assert [text for text, _ in scorer.asked] == ["whole sentence here"]

    def test_the_scorer_is_given_the_clip_the_take_cutter_cut(self):
        clip = Clip("whole sentence here", ClipLevel.SENTENCE, heard_at=5.0, sentence=2)
        made, _, scorer = finder([segment("whole sentence here")], take_cutter=FixedTakeCutter([clip]))
        found(made)
        assert scorer.clips == [clip] and scorer.clips[0] is clip

    def test_a_segment_with_no_words_is_not_cut_or_scored_at_all(self):
        clip = Clip("should not appear", ClipLevel.SENTENCE)
        made, _, scorer = finder([segment("")], take_cutter=FixedTakeCutter([clip]))
        assert found(made) == [] and scorer.asked == []

    def test_what_made_the_score_is_passed_on(self):
        made, _, _ = finder([segment("Hello there.")], scored_by=ScoredBy.CLIP_FILTER)
        assert found(made)[0].scored_by is ScoredBy.CLIP_FILTER

    def test_an_attempt_cannot_be_changed(self):
        made, _, _ = finder([segment("Hello there.")])
        sentence = found(made)[0]
        try:
            sentence.text = "other"
        except AttributeError:
            return
        raise AssertionError("an Attempt should be frozen")

    def test_the_scorer_is_given_the_time_the_words_ended(self):
        made, _, scorer = finder([segment("Hello there.", ends_at=33.0)])
        found(made)
        assert scorer.asked == [("Hello there.", 33.0)]

    def test_the_finding_ends_when_the_sound_ends(self):
        made, _, _ = finder([])
        assert found(made) == []


class TestQualifying:
    SEGMENTS = [segment("One.", 10.0), segment("Two.", 20.0), segment("Three.", 30.0), segment("Four.", 40.0)]

    def scored(self, **extra):
        scores = {"One.": QUIET, "Two.": QUIET, "Three.": QUIET, "Four.": LOUD}
        made, _, _ = finder(self.SEGMENTS, scores=scores, **extra)
        return found(made)

    def test_early_scores_are_counted_and_a_high_one_after_them_is_the_hinge(self):
        sentences = self.scored()
        assert [s.ruling for s in sentences] == [Ruling.DID_NOT_QUALIFY] * 3 + [Ruling.QUALIFIED]
        assert [s.is_hinge for s in sentences] == [False, False, False, True]

    def test_the_hinge_is_the_sentence_word_for_word(self):
        assert [s.text for s in self.scored() if s.is_hinge] == ["Four."]

    def test_the_bar_and_the_window_are_as_they_stood_before_the_score_joined(self):
        last = self.scored()[-1]
        assert last.window_size == 3 and last.bar == QUIET

    def test_the_first_score_meets_an_empty_window_and_the_starting_line(self):
        first = self.scored()[0]
        assert first.window_size == 0 and first.bar == 1000.0

    def test_the_count_includes_the_score_just_made(self):
        assert [s.counted for s in self.scored()] == [1, 2, 3, 4]

    def test_a_second_high_score_inside_the_cooldown_is_not_a_hinge(self):
        segments = self.SEGMENTS + [segment("Five.", 50.0)]
        made, _, _ = finder(segments, scores={"One.": QUIET, "Two.": QUIET, "Three.": QUIET, "Four.": LOUD, "Five.": LOUD + 0.5})
        last = found(made)[-1]
        assert last.ruling is Ruling.HELD and not last.is_hinge

    def test_a_high_score_after_the_cooldown_is_a_hinge_again(self):
        segments = self.SEGMENTS + [segment("Five.", 200.0)]
        made, _, _ = finder(segments, scores={"One.": QUIET, "Two.": QUIET, "Three.": QUIET, "Four.": LOUD, "Five.": LOUD + 0.5})
        assert found(made)[-1].is_hinge

    def test_a_sentence_that_could_not_be_scored_is_ignored_by_the_bar_keeper(self):
        made, _, _ = finder([segment("Hello there.")], scored_by=ScoredBy.UNSCORED, scores={"Hello there.": None})
        sentence = found(made)[0]
        assert sentence.score is None and sentence.ruling is Ruling.NO_MARK and not sentence.is_hinge

    def test_nothing_qualifies_before_the_bar_keeper_has_seen_enough_scores(self):
        made, _, _ = finder([segment("One.", 10.0), segment("Two.", 20.0)], scores={"One.": QUIET, "Two.": LOUD})
        assert not any(s.is_hinge for s in found(made))


class BrokenSwitch:
    """A switch that cannot be asked."""

    @property
    def on(self):
        raise RuntimeError("no switch here")


class TestDemoMode:
    """While the switch is on, each sentence is judged by its score times the typed lines' multiplier, with no cooldown; the bar learns the raw score."""
    QUIETS = [segment("One.", 10.0), segment("Two.", 20.0), segment("Three.", 30.0)]
    SCORES = {"One.": QUIET, "Two.": QUIET, "Three.": QUIET, "Four.": LOUD, "Five.": LOUD + 0.5, "Six.": QUIET}

    def scored(self, segments, on=True, on_from=0, **settings):
        """The sentences found, with the switch turned `on` from the take numbered `on_from` (the room's first takes are judged as usual)."""
        switch = DemoModeSwitch()
        made, _, _ = finder(segments, scores=self.SCORES, demo=switch, qualifying=QualifyingSettings(**settings),
                            on_each=lambda _, number: switch.turn(on and number >= on_from))
        return found(made)

    def test_the_score_is_multiplied_by_the_typed_lines_multiplier(self):
        sentence = self.scored([segment("Four.")], typed_lines_score_multiplier=1.5)[0]
        assert sentence.score == pytest.approx(LOUD * 1.5)

    def test_a_score_under_the_bar_is_multiplied_too(self):
        assert self.scored(self.QUIETS, typed_lines_score_multiplier=2.0)[0].score == pytest.approx(QUIET * 2.0)

    def test_the_kind_is_kept(self):
        sentences = self.scored([segment("Four.", kind="speech"), segment("Five.", 20.0, kind="lyrics")])
        assert [s.kind for s in sentences] == ["speech", "lyrics"]

    def test_two_strong_sentences_in_a_row_are_both_hinges(self):
        sentences = self.scored(self.QUIETS + [segment("Four.", 40.0), segment("Five.", 50.0)], on_from=3, typed_lines_score_multiplier=1.0)
        assert [s.ruling for s in sentences[-2:]] == [Ruling.QUALIFIED, Ruling.QUALIFIED]

    def test_with_the_switch_off_the_second_is_held_by_the_cooldown_as_before(self):
        sentences = self.scored(self.QUIETS + [segment("Four.", 40.0), segment("Five.", 50.0)], on=False, on_from=3, typed_lines_score_multiplier=1.0)
        assert [s.ruling for s in sentences[-2:]] == [Ruling.QUALIFIED, Ruling.HELD]
        assert sentences[-2].score == LOUD

    def test_a_demo_hinge_starts_no_cooldown_for_the_room(self):
        switch = DemoModeSwitch()

        def on_only_for_the_fourth(_, number):
            switch.turn(number == 3)
        made, _, _ = finder(self.QUIETS + [segment("Four.", 40.0), segment("Five.", 50.0)], scores=self.SCORES, demo=switch,
                            qualifying=QualifyingSettings(typed_lines_score_multiplier=1.0), on_each=on_only_for_the_fourth)
        sentences = found(made)
        assert [s.ruling for s in sentences[-2:]] == [Ruling.QUALIFIED, Ruling.QUALIFIED]

    def test_the_switch_is_asked_for_every_sentence(self):
        switch = DemoModeSwitch()
        made, _, _ = finder([segment("Four."), segment("Five.", 20.0)], scores=self.SCORES, demo=switch,
                            qualifying=QualifyingSettings(typed_lines_score_multiplier=2.0), on_each=lambda _, number: switch.turn(number == 1))
        assert [s.score for s in found(made)] == [LOUD, (LOUD + 0.5) * 2.0]

    @pytest.mark.parametrize("typed_influence", [0.0, 1.0])
    def test_the_bar_learns_the_raw_scores_as_with_demo_mode_off(self, typed_influence):
        """Whatever the multiplier and the typed lines' own influence, the bar at each sentence is the one demo mode off gives."""
        room = self.QUIETS + [segment("Four.", 40.0), segment("Six.", 50.0), segment("Five.", 60.0), segment("One.", 70.0)]
        settings = dict(typed_lines_score_multiplier=1.5, typed_lines_bar_influence=typed_influence)
        on, off = self.scored(room, **settings), self.scored(room, on=False, **settings)
        assert [a.bar for a in on] == [a.bar for a in off] and on[-1].bar > QUIET

    def test_a_score_over_the_bar_only_with_the_multiplier_is_a_hinge(self):
        scores = dict(self.SCORES, **{"Four.": QUIET * 0.8})
        made, _, _ = finder(self.QUIETS + [segment("Four.", 40.0)], scores=scores, demo=DemoModeSwitch(True),
                            qualifying=QualifyingSettings(typed_lines_score_multiplier=1.5))
        assert found(made)[-1].ruling is Ruling.QUALIFIED

    def test_an_unscored_sentence_is_still_ignored(self):
        made, _, _ = finder([segment("Hello there.")], scored_by=ScoredBy.UNSCORED, scores={"Hello there.": None},
                            demo=DemoModeSwitch(True))
        sentence = found(made)[0]
        assert sentence.score is None and sentence.ruling is Ruling.NO_MARK

    def test_the_timing_line_says_it_was_demo(self, logged):
        made, _, _ = finder([segment("The dog barks at ghosts.", ends_at=12.5)], demo=DemoModeSwitch(True))
        found(made)
        line = logged.of(made).infos()[0]
        assert line.startswith("scored a speech of 5 words heard at stream 12.5 s in ")
        assert line.endswith(": score 3.00 (×1.5 = 4.50) against a bar of 1000.00: did not qualify (demo)")

    def test_without_settings_it_uses_the_default_multiplier(self):
        made, _, _ = finder([segment("Four.")], scores=self.SCORES, demo=DemoModeSwitch(True))
        assert found(made)[0].score == pytest.approx(LOUD * QualifyingSettings().typed_lines_score_multiplier)

    def test_a_switch_that_cannot_be_asked_judges_as_usual_with_a_warning(self, logged):
        made, _, _ = finder([segment("Four.")], scores=self.SCORES, demo=BrokenSwitch())
        sentence = found(made)[0]
        assert sentence.score == LOUD and sentence.ruling is Ruling.DID_NOT_QUALIFY
        assert len(logged.of(made).warnings()) == 1 and "RuntimeError" in logged.of(made).warnings()[0]


class TestRoomToneSounds:
    CAPTIONS = segment("", ends_at=15.0, room_tone=("(dog barks)",))

    def test_a_caption_is_yielded_but_not_scored_by_default(self):
        made, _, scorer = finder([self.CAPTIONS])
        sentence = found(made)[0]
        assert (sentence.text, sentence.kind) == ("(dog barks)", "room_tone")
        assert sentence.score is None and sentence.scored_by is ScoredBy.UNSCORED and sentence.ruling is None
        assert scorer.asked == []

    def test_a_caption_that_is_not_considered_is_never_seen_by_the_bar_keeper(self):
        made, _, _ = finder([self.CAPTIONS, segment("Hello there.", 25.0)])
        sentences = found(made)
        assert sentences[0].counted == 0 and sentences[1].counted == 1

    def test_a_caption_that_is_not_considered_is_never_a_hinge(self):
        made, _, _ = finder([self.CAPTIONS], scores={"(dog barks)": LOUD})
        assert not found(made)[0].is_hinge

    def test_a_considered_caption_is_scored_at_the_time_it_was_heard(self):
        made, _, scorer = finder([self.CAPTIONS], scores={"(dog barks)": 4.0}, score_room_tone=True)
        sentence = found(made)[0]
        assert scorer.asked == [("(dog barks)", 15.0)]
        assert (sentence.kind, sentence.score, sentence.scored_by) == ("room_tone", 4.0, ScoredBy.MODEL)
        assert sentence.ruling is Ruling.DID_NOT_QUALIFY and sentence.counted == 1

    def test_a_considered_caption_can_be_the_hinge(self):
        segments = [segment("One.", 10.0), segment("Two.", 20.0), segment("Three.", 30.0),
                    segment("", ends_at=40.0, room_tone=("(a gunshot)",))]
        made, _, _ = finder(segments, scores={"One.": QUIET, "Two.": QUIET, "Three.": QUIET, "(a gunshot)": LOUD},
                            score_room_tone=True)
        hinges = [s for s in found(made) if s.is_hinge]
        assert [(h.text, h.kind) for h in hinges] == [("(a gunshot)", "room_tone")]

    def test_captions_come_before_the_words_of_the_same_segment(self):
        made, _, _ = finder([segment("Hello there.", 10.0, room_tone=("(door slams)",))])
        assert [s.text for s in found(made)] == ["(door slams)", "Hello there."]

    def test_every_caption_of_a_segment_is_yielded(self):
        made, _, _ = finder([segment("", 10.0, room_tone=("(door slams)", "(music)"))])
        assert [s.text for s in found(made)] == ["(door slams)", "(music)"]

    def test_the_words_are_scored_whether_or_not_sounds_are_considered(self):
        for flag in (False, True):
            made, _, scorer = finder([segment("Hello there.")], score_room_tone=flag)
            assert [s.score for s in found(made)] == [3.0]


class TestClosingAndReporting:
    def test_closing_closes_the_transcription_pipeline(self):
        made, pipeline, _ = finder([])
        made.close()
        assert pipeline.closed == 1

    def test_closing_twice_is_safe(self):
        made, pipeline, _ = finder([])
        made.close()
        made.close()
        assert pipeline.closed == 2

    def test_there_is_nothing_to_report_when_all_went_well(self, logged):
        made, _, _ = finder([segment("Hello there.")])
        found(made)
        assert logged.ok()


class SlowScorer(FakeScorer):
    """A FakeScorer whose every scoring takes `seconds` on the clock it was handed, as the scorer model takes real seconds on the Printer's clock."""

    def __init__(self, clock, seconds, scores=None):
        super().__init__(scores)
        self.clock, self.seconds = clock, seconds

    def score(self, clip):
        self.clock[0] += self.seconds
        return super().score(clip)


class TestTheTimingLine:
    """Each scoring logs one line, numbers only: the kind, the words counted, where it was heard, how long the Scorer took (report_delays.py
    reads these), the score (and the multiplied score in demo mode), the bar it was judged against, the ruling and the modes."""

    def line(self, logged, segments=None, **options):
        made, _, _ = finder(segments or [segment("The dog barks at ghosts.", ends_at=12.5)], **options)
        found(made)
        return logged.of(made).infos()[0].split(" s: ", 1)[1]         # what follows the timing

    def test_a_scoring_says_where_it_was_heard_and_how_long_it_took(self, logged):
        clock = [500.0]
        made = HingeFinder(FakeTranscriptionPipeline([segment("The dog barks at ghosts.", ends_at=12.5)]), TakeCutter(ListeningSettings()),
                           SlowScorer(clock, 1.75), bar_keeper(), ListeningSettings(), stream_now=lambda: clock[0])
        found(made)
        assert logged.of(made).infos() == ["scored a speech of 5 words heard at stream 12.5 s in 1.8 s: "
                                           "score 3.00 against a bar of 1000.00: did not qualify (normal)"]

    def test_a_qualifier_says_its_score_and_the_bar_it_beat(self, logged):
        sentences = [segment("One.", 10.0), segment("Two.", 20.0), segment("Three.", 30.0), segment("Four.", 40.0)]
        made, _, _ = finder(sentences, scores={"One.": 2.0, "Two.": 3.0, "Three.": 4.0, "Four.": 6.5})
        found(made)
        assert logged.of(made).infos()[-1].endswith("s: score 6.50 against a bar of 4.00: qualified (normal)")

    def test_in_demo_mode_it_says_the_multiplier_and_the_multiplied_score(self, logged):
        line = self.line(logged, demo=DemoModeSwitch(True), qualifying=QualifyingSettings(typed_lines_score_multiplier=2.0))
        assert line == "score 3.00 (×2 = 6.00) against a bar of 1000.00: did not qualify (demo)"

    @pytest.mark.parametrize("demo, modes", [(False, "normal; silent"), (True, "demo; silent")])
    def test_while_silent_mode_is_on_it_says_so(self, logged, demo, modes):
        line = self.line(logged, demo=DemoModeSwitch(demo), silent=SilentModeSwitch(True))
        assert line.endswith(f": did not qualify ({modes})")

    def test_with_silent_mode_off_it_says_nothing_of_it(self, logged):
        assert self.line(logged, silent=SilentModeSwitch(False)).endswith(": did not qualify (normal)")

    @pytest.mark.parametrize("demo, modes", [(False, "normal"), (True, "demo")])
    def test_an_unscored_sentence_says_none_and_no_multiplied_score(self, logged, demo, modes):
        line = self.line(logged, [segment("Hello there.")], scored_by=ScoredBy.UNSCORED, scores={"Hello there.": None}, demo=DemoModeSwitch(demo))
        assert line == f"score none against a bar of 1000.00: no mark ({modes})"

    def test_a_silent_switch_that_cannot_be_asked_counts_as_off_with_a_warning(self, logged):
        made, _, _ = finder([segment("The dog barks at ghosts.")], silent=BrokenSwitch())
        found(made)
        assert logged.of(made).infos()[0].endswith(": did not qualify (normal)")
        assert logged.of(made).warnings() == ["the silent mode switch could not be asked (RuntimeError); it counts as off"]

    def test_nothing_heard_is_in_the_line(self, logged):
        made, _, _ = finder([segment("My neighbor keeps a secret cellar.")], demo=DemoModeSwitch(True), silent=SilentModeSwitch(True))
        found(made)
        assert not any(word in "\n".join(logged.of(made).lines()) for word in ("neighbor", "secret", "cellar"))

    def test_room_tone_that_is_not_scored_logs_nothing(self, logged):
        made, _, _ = finder([segment(ends_at=3.0, room_tone=["(dog barks)"])])
        found(made)
        assert logged.of(made).infos() == []


class TestNothingSaidInTheRoomIsKept:
    def test_what_was_heard_reaches_neither_the_log_nor_the_report(self, logged):
        made, _, _ = finder([segment("My secret is the neighbor.", 10.0, room_tone=("(a secret gunshot)",))],
                            score_room_tone=True)
        found(made)
        text = logged.text()
        assert "secret" not in text and "neighbor" not in text and "gunshot" not in text


class TestWhilePaused:
    """While the TranscriptionPipeline is paused (a turn), nothing is scored: the rest of the take and any take that arrives are dropped."""

    def test_the_rest_of_a_take_is_not_scored(self):
        made, pipeline, scorer = finder([segment("One. Two. Three.")])
        sentences = made.find()
        assert next(sentences).text == "One."
        pipeline.paused = True
        assert list(sentences) == []
        assert [text for text, _ in scorer.asked] == ["One."]

    def test_the_rest_of_the_room_tone_is_not_yielded(self):
        made, pipeline, scorer = finder([segment(room_tone=("(a)", "(b)"))], score_room_tone=True)
        sounds = made.find()
        assert next(sounds).text == "(a)"
        pipeline.paused = True
        assert list(sounds) == []
        assert [text for text, _ in scorer.asked] == ["(a)"]

    def test_a_take_that_arrives_while_paused_is_not_scored(self):
        made, pipeline, scorer = finder([segment("One."), segment("Two.")])
        pipeline.paused = True
        assert found(made) == [] and scorer.asked == []

    def test_scoring_goes_on_once_the_pause_ends(self):
        def unpause_for_the_second_take(pipeline, number):
            pipeline.paused = number == 0
        made, pipeline, scorer = finder([segment("One."), segment("Two.")])
        pipeline.on_each = unpause_for_the_second_take
        # take 0 is heard while paused and dropped; take 1 arrives after the pause ended
        assert [a.text for a in found(made)] == ["Two."]

    def test_nothing_is_dropped_when_it_was_never_paused(self):
        made, _, scorer = finder([segment("One. Two. Three.")])
        assert [a.text for a in found(made)] == ["One.", "Two.", "Three."]


class TestARoomThatStartsAgain:
    """The real TranscriptionPipeline, HingeFinder and BarKeeper, with a stand-in for whisper that says a strong sentence in every round. The Conductor builds the
    room again when it fails; if the new room's clock began again at 0 the BarKeeper, which holds time at the latest it has seen, would stand still."""

    class StrongSentences:
        """Says a different strong sentence every round, stamped at the stream time the round's audio begins (as the real client does with `offset_s`)."""

        def __init__(self):
            self.rounds, self.error = 0, None

        def segments(self, pcm, offset_s=0.0, vad=True):
            self.rounds += 1
            return [Segment(offset_s + 0.5, offset_s + 3.0, f"A strong sentence number {self.rounds}.")]

        def text(self, pcm, vad=True):
            return ""

    class EverythingIsStrong(FakeScorer):
        def score(self, clip):
            self.clips.append(clip)
            return ScoredClip(clip, LOUD, ScoredBy.MODEL)

    @staticmethod
    def hear_for(seconds, keeper, start_seconds=0.0, now=0.0):
        """A room of `seconds` of sound that begins its clock at `start_seconds`; returns its TranscriptionPipeline and the attempts it gave."""
        from tests.listening.test_transcription_pipeline import ScriptedDeck
        ears = TranscriptionPipeline(ScriptedDeck(seconds), TestARoomThatStartsAgain.StrongSentences(), ListeningSettings(), start_seconds=start_seconds, wall=lambda: now)
        finder = HingeFinder(ears, TakeCutter(ListeningSettings()), TestARoomThatStartsAgain.EverythingIsStrong(), keeper, ListeningSettings())
        return ears, list(finder.find())

    @staticmethod
    def keeper():
        from pom.qualifying import DecayingQuantileBar
        settings = QualifyingSettings(cooldown_seconds=60, qualifier_bar_influence=0.0)          # a qualifier leaves the bar alone, so each strong score stands above it
        return BarKeeper(DecayingQuantileBar(settings), settings)

    def test_a_first_room_qualifies_once_a_cooldown(self):
        _, attempts = self.hear_for(200, self.keeper())
        qualified = [a for a in attempts if a.ruling is Ruling.QUALIFIED]
        assert 3 <= len(qualified) <= 4 and all(b.heard_at - a.heard_at >= 60 for a, b in zip(qualified, qualified[1:]))

    def test_after_a_restart_strong_scores_qualify_normally_once_the_cooldown_has_passed(self):
        keeper = self.keeper()
        old, before = self.hear_for(200, keeper, now=0.0)
        new, after = self.hear_for(200, keeper, start_seconds=old.stream_time_at(5.0), now=5.0)         # five real seconds to restart
        assert min(a.heard_at for a in after) > max(a.heard_at for a in before)                       # the clock did not go back
        qualified = [a for a in after if a.ruling is Ruling.QUALIFIED]
        assert 3 <= len(qualified) <= 4
        assert all(b.heard_at - a.heard_at >= 60 for a, b in zip(qualified, qualified[1:]))

    def test_a_restart_two_hours_in_loses_nothing(self):
        """The case that was found: the old clock at about two hours, the new one carried on from it."""
        keeper = self.keeper()
        old, _ = self.hear_for(200, keeper, start_seconds=7000.0, now=0.0)                                # a room that began at two hours, less a bit
        _, after = self.hear_for(200, keeper, start_seconds=old.stream_time_at(5.0), now=5.0)
        assert len([a for a in after if a.ruling is Ruling.QUALIFIED]) >= 3

    def test_without_carrying_the_clock_on_only_one_strong_score_qualifies_across_the_catch_up(self):
        """Why it matters: a restarted room whose clock began at 0 while the BarKeeper stood at 7,200 s, then 200 s of it heard."""
        keeper = self.keeper()
        self.hear_for(200, keeper, start_seconds=7000.0)
        _, after = self.hear_for(200, keeper)                                                           # begins again at 0
        assert len([a for a in after if a.ruling is Ruling.QUALIFIED]) <= 1


class TestAnAttemptCarriesCheckedValues:
    """The take's time and the score are checked before they go to the BarKeeper or into the Attempt (Design Audit 04 item 3)."""

    def test_a_take_time_that_is_not_a_number_is_the_stream_time_now(self, logged):
        pipeline = FakeTranscriptionPipeline([segment("The dog barks.", ends_at=float("nan"))])
        made = HingeFinder(pipeline, TakeCutter(ListeningSettings()), FakeScorer(), bar_keeper(), ListeningSettings(), stream_now=lambda: 77.0)
        assert [s.heard_at for s in found(made)] == [77.0]
        assert logged.of(made).warnings()[0].startswith("HingeFinder.find was given a heard_at of NaN")

    def test_a_score_that_is_not_a_number_is_unscored(self, logged):
        made, _, _ = finder([segment("The dog barks.")], scores={"The dog barks.": float("nan")})
        sentence = found(made)[0]
        assert (sentence.score, sentence.ruling) == (None, Ruling.NO_MARK)
        assert logged.of(made).warnings()[0].startswith("HingeFinder.find was given a score of NaN")

    def test_a_score_below_zero_is_zero(self):
        made, _, _ = finder([segment("The dog barks.")], scores={"The dog barks.": -1.0})
        assert found(made)[0].score == 0.0
