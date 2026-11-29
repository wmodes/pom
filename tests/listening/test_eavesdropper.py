"""Tests for pom.listening.eavesdropper, with a scripted deck and a stand-in for whisper."""
import dataclasses
import threading

import pytest

from pom.defaults import ListeningSettings
from pom.listening.audio_format import BYTES_PER_SECOND, FRAME_BYTES, FRAME_SECONDS
from pom.listening.eavesdropper import Take, Eavesdropper, EavesdropperError
from pom.listening.rolling_cutter import RollingCutter, RollingCutterError
from pom.listening.whisper_model_client import Segment

NOTE = "♪"


class ScriptedDeck:
    """Gives out `seconds` of silence in frames, then ends. Remembers whether it was closed."""

    def __init__(self, seconds):
        self.count, self.closed, self.closes = round(seconds / FRAME_SECONDS), False, 0

    def frames(self):
        for _ in range(self.count):
            if self.closed:
                return
            yield bytes(FRAME_BYTES)

    def close(self):
        self.closed = True
        self.closes += 1


class FakeWhisper:
    """`segments` answers each round with the next reply; `text` (the room-tone pass) answers from `texts`."""

    def __init__(self, *rounds, texts=(), failing=()):
        self.rounds, self.texts, self.failing = list(rounds), list(texts), set(failing)
        self.calls, self.text_calls, self.error = [], [], None

    def segments(self, pcm, offset_s=0.0, vad=True):
        number = len(self.calls)
        self.calls.append((offset_s, len(pcm) / BYTES_PER_SECOND))
        if number in self.failing:
            self.error = "URLError"
            return []
        self.error = None
        return list(self.rounds[number]) if number < len(self.rounds) else []

    def text(self, pcm, vad=True):
        self.text_calls.append((len(pcm) / BYTES_PER_SECOND, vad))
        number = len(self.text_calls) - 1
        return self.texts[number] if number < len(self.texts) else ""


LISTENING = ListeningSettings()
SETTINGS = {f.name for f in dataclasses.fields(ListeningSettings)}


def listening_from(options: dict) -> ListeningSettings:
    """Takes the [listening] settings out of a test's options (what is left goes to the Eavesdropper as it is)."""
    return ListeningSettings(**{name: options.pop(name) for name in list(options) if name in SETTINGS})


def seg(start, end, text):
    return Segment(start, end, text)


def hear(eavesdropper):
    return list(eavesdropper.hear())


def make(seconds, *rounds, texts=(), failing=(), **options):
    deck, whisper = ScriptedDeck(seconds), FakeWhisper(*rounds, texts=texts, failing=failing)
    return Eavesdropper(deck, whisper, listening_from(options), **options), deck, whisper


class TestTheStreamClockCarriesOn:
    """A room built again after a failure begins its clock where the old one's would stand now, so stream time keeps matching real time."""

    def test_a_first_room_begins_at_zero(self):
        eavesdropper, _, whisper = make(7, [])
        hear(eavesdropper)
        assert whisper.calls[0][0] == 0.0

    def test_a_room_can_begin_its_clock_elsewhere(self):
        eavesdropper, _, whisper = make(7, [], start_seconds=100.0)
        hear(eavesdropper)
        assert whisper.calls[0][0] == 100.0                    # the first window begins at 100, and what whisper is told is stamped from there

    def test_the_time_a_segment_ends_is_on_the_carried_on_clock(self):
        eavesdropper, _, _ = make(7, [seg(100.5, 102.0, "Hello there.")], start_seconds=100.0)
        assert [t.ends_at for t in hear(eavesdropper)] == [102.0]

    def test_the_stream_time_is_the_audio_heard_plus_the_real_seconds_since_sound_last_arrived(self):
        now = [10.0]
        eavesdropper, _, _ = make(12, wall=lambda: now[0])
        hear(eavesdropper)                                     # twelve seconds of sound, the last of it at real time 10
        assert eavesdropper.stream_time_at(10.0) == pytest.approx(12.0, abs=0.05)
        assert eavesdropper.stream_time_at(17.0) == pytest.approx(19.0, abs=0.05)

    def test_real_time_moves_on_as_the_sound_arrives_as_it_does_live(self):
        """A deck that delivers each frame in real time, moving the wall clock on, with the room failing at the end of twelve seconds."""
        now = [100.0]

        class LiveDeck(ScriptedDeck):
            def frames(self):
                for frame in super().frames():
                    now[0] += FRAME_SECONDS
                    yield frame

        eavesdropper = Eavesdropper(LiveDeck(12), FakeWhisper(), LISTENING, wall=lambda: now[0])
        hear(eavesdropper)
        failed_at = now[0]                                         # 112 on the wall
        assert eavesdropper.stream_time_at(failed_at) == pytest.approx(12.0, abs=0.1)
        assert eavesdropper.stream_time_at(failed_at + 5.0) == pytest.approx(17.0, abs=0.1)            # five real seconds to build the next room

    def test_it_counts_from_where_the_clock_began(self):
        eavesdropper, _, _ = make(12, start_seconds=500.0, wall=lambda: 10.0)
        hear(eavesdropper)
        assert eavesdropper.stream_time_at(14.0) == pytest.approx(500.0 + 12.0 + 4.0, abs=0.05)

    def test_sound_that_went_by_unheard_while_paused_is_counted_too(self):
        eavesdropper, _, _ = make(3, wall=lambda: 5.0)
        eavesdropper.pause()
        hear(eavesdropper)                                     # three seconds arrive and are thrown away
        assert eavesdropper.stream_time_at(5.0) == pytest.approx(3.0, abs=0.05)

    def test_a_room_that_never_heard_anything_counts_from_when_it_was_made(self):
        eavesdropper, _, _ = make(0, start_seconds=40.0, wall=lambda: 100.0)
        assert eavesdropper.stream_time_at(100.0) == pytest.approx(40.0) and eavesdropper.stream_time_at(107.0) == pytest.approx(47.0)

    def test_a_wall_time_before_the_last_sound_adds_nothing(self):
        eavesdropper, _, _ = make(3, wall=lambda: 50.0)
        hear(eavesdropper)
        assert eavesdropper.stream_time_at(10.0) == pytest.approx(3.0, abs=0.05)

    @pytest.mark.parametrize("bad", [-1, "10", None, True, [5], float("nan"), float("inf")])
    def test_a_bad_start_is_the_stream_time_now_or_zero_with_a_warning(self, bad, logged):
        """Below 0 is 0; not a number is the stream time now (here 0, a first room's)."""
        eavesdropper, _, whisper = make(7, [], start_seconds=bad, stream_now=lambda: 0.0)
        hear(eavesdropper)
        assert whisper.calls[0][0] == 0.0 and len(logged.of(eavesdropper).warnings()) == 1 and "start_seconds" in logged.of(eavesdropper).warnings()[0]

    def test_strict_raises_on_a_bad_start(self):
        with pytest.raises(EavesdropperError):
            make(7, start_seconds=-5, strict=True)


class TestWhatIsHeard:
    def test_speech_comes_out_with_where_it_ended(self):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, "Hello there.")], [seg(4.0, 6.5, "How are you?")])
        assert hear(eavesdropper) == [Take("Hello there.", "speech", (), 3.0),
                                  Take("How are you?", "speech", (), 6.5)]

    def test_rounds_happen_every_step_and_once_more_at_the_end(self):
        eavesdropper, _, whisper = make(12.0)
        hear(eavesdropper)
        assert whisper.calls == [(0.0, pytest.approx(5.0)), (3.0, pytest.approx(7.0)), (8.0, pytest.approx(4.0))]
        # at 5 s, at 10 s, and the last of the 12 s at the end; a quiet buffer is trimmed to its last two seconds each time

    def test_the_audio_is_cut_as_the_cutter_cuts_it(self):
        eavesdropper, _, whisper = make(12, [seg(0.5, 3.0, "Hello there.")], [])
        hear(eavesdropper)
        assert whisper.calls[0] == (0.0, 5.0) and whisper.calls[1] == (3.0, 7.0)

    def test_what_whisper_had_not_yet_finished_comes_out_at_the_end(self):
        late = seg(3.5, 4.8, "Just as it ended.")
        eavesdropper, _, _ = make(5.0, [late], [late])
        assert [h.words for h in hear(eavesdropper)] == ["Just as it ended."]

    def test_silence_gives_nothing(self):
        eavesdropper, _, _ = make(12)
        assert hear(eavesdropper) == []

    def test_blanks_give_nothing(self):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, "[BLANK_AUDIO]")])
        assert hear(eavesdropper) == []

    def test_a_deck_that_gives_no_sound_gives_nothing_and_asks_nothing(self):
        eavesdropper, deck, whisper = make(0)
        assert hear(eavesdropper) == [] and whisper.calls == []


class TestRepeats:
    def test_the_same_words_twice_in_a_row_are_heard_once(self):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, "Thank you.")], [seg(4.0, 6.0, "Thank you.")])
        assert [h.words for h in hear(eavesdropper)] == ["Thank you."]

    def test_the_same_words_after_other_words_are_heard_again(self):
        eavesdropper, _, _ = make(17, [seg(0.5, 3.0, "Yes.")], [seg(4.0, 6.0, "No.")], [seg(9.0, 11.0, "Yes.")])
        assert [h.words for h in hear(eavesdropper)] == ["Yes.", "No.", "Yes."]

    def test_the_same_caption_twice_in_a_row_is_reported_once(self):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, "(dog barks)")], [seg(4.0, 6.0, "(dog barks)")])
        assert hear(eavesdropper) == [Take("", "", ("(dog barks)",), 3.0)]

    def test_a_caption_that_comes_back_after_another_is_reported_again(self):
        eavesdropper, _, _ = make(17, [seg(0.5, 3.0, "(dog barks)")], [seg(4.0, 6.0, "(door slams)")],
                              [seg(9.0, 11.0, "(dog barks)")])
        assert [h.room_tone for h in hear(eavesdropper)] == [("(dog barks)",), ("(door slams)",), ("(dog barks)",)]

    def test_words_and_captions_are_judged_separately(self):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, "(dog barks) Hello.")], [seg(4.0, 6.0, "(door slams) Hello.")])
        got = hear(eavesdropper)
        assert got == [Take("Hello.", "speech", ("(dog barks)",), 3.0), Take("", "", ("(door slams)",), 6.0)]

    def test_with_skip_repeats_off_the_same_words_twice_are_heard_twice(self):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, "Thank you.")], [seg(4.0, 6.0, "Thank you.")], skip_repeats=False)
        assert [h.words for h in hear(eavesdropper)] == ["Thank you.", "Thank you."]

    def test_with_skip_repeats_off_the_same_caption_twice_is_reported_and_remembered_twice(self):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, "(dog barks)")], [seg(4.0, 6.0, "(dog barks)")], skip_repeats=False)
        assert [h.room_tone for h in hear(eavesdropper)] == [("(dog barks)",), ("(dog barks)",)]
        assert eavesdropper.recent_room_tone == ("(dog barks)", "(dog barks)")

    def test_repeats_are_skipped_by_default(self):
        assert LISTENING.skip_repeats is True


class TestCaptionsAndLyrics:
    def test_captions_are_kept_apart_from_the_words(self):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, "(dog barks) Hello there.")])
        assert hear(eavesdropper) == [Take("Hello there.", "speech", ("(dog barks)",), 3.0)]

    def test_a_caption_alone_is_reported_with_no_words(self):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, "[Music]")])
        assert hear(eavesdropper) == [Take("", "", ("[Music]",), 3.0)]

    def test_lyrics_are_words_with_the_music_symbols_taken_out(self):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, f"{NOTE} la la la {NOTE}")])
        assert hear(eavesdropper) == [Take("la la la", "lyrics", (), 3.0)]

    def test_recent_captions_are_remembered_oldest_first(self):
        eavesdropper, _, _ = make(17, [seg(0.5, 3.0, "(dog barks)")], [seg(4.0, 6.0, "(door slams)")], [seg(9.0, 11.0, "[Music]")])
        hear(eavesdropper)
        assert eavesdropper.recent_room_tone == ("(dog barks)", "(door slams)", "[Music]")

    def test_only_the_last_few_captions_are_remembered(self):
        rounds = [[seg(5.0 * n + 0.5, 5.0 * n + 2.0, f"(sound {n})")] for n in range(5)]
        eavesdropper, _, _ = make(27, *rounds, room_tone_memory=3)
        hear(eavesdropper)
        assert eavesdropper.recent_room_tone == ("(sound 2)", "(sound 3)", "(sound 4)")

    def test_a_caption_repeated_straight_away_is_remembered_once(self):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, "(dog barks)")], [seg(4.0, 6.0, "(dog barks)")])
        hear(eavesdropper)
        assert eavesdropper.recent_room_tone == ("(dog barks)",)

    def test_nothing_is_remembered_before_anything_is_heard(self):
        assert make(5)[0].recent_room_tone == ()


class TestTheSoundPass:
    def test_after_three_rounds_with_no_speech_it_listens_for_lyrics_and_captions(self):
        eavesdropper, _, whisper = make(17, texts=[f"(crowd cheers) {NOTE} la la {NOTE}"])
        got = hear(eavesdropper)
        assert got == [Take("la la", "lyrics", ("(crowd cheers)",), pytest.approx(15.0, abs=0.05))]
        assert whisper.text_calls == [(pytest.approx(2.0), False)]             # voice detector off; see the next test

    def test_plain_text_from_the_room_tone_pass_is_thrown_away(self):
        eavesdropper, _, _ = make(17, texts=["Hello there, I invented this."])
        assert hear(eavesdropper) == []

    def test_the_pass_comes_every_third_quiet_round(self):
        eavesdropper, _, whisper = make(32, texts=[f"{NOTE} one {NOTE}", f"{NOTE} two {NOTE}"])
        got = hear(eavesdropper)
        assert [h.words for h in got] == ["one", "two"] and len(whisper.text_calls) == 2

    def test_speech_starts_the_count_again(self):
        rounds = [[], [seg(5.5, 7.0, "Hello.")], [], [], []]
        eavesdropper, _, whisper = make(27, *rounds, texts=[f"{NOTE} la {NOTE}"])
        got = hear(eavesdropper)
        assert [h.words for h in got] == ["Hello.", "la"] and len(whisper.text_calls) == 1
        assert got[1].ends_at == pytest.approx(25.0, abs=0.05)                  # three quiet rounds after the speech, not after the start

    def test_it_is_not_tried_while_speech_is_being_heard(self):
        rounds = [[seg(5.0 * n + 0.5, 5.0 * n + 2.0, f"Something said number {n}.")] for n in range(4)]
        eavesdropper, _, whisper = make(22, *rounds, texts=[f"{NOTE} la {NOTE}"] * 3)
        got = hear(eavesdropper)
        assert whisper.text_calls == [] and all(h.kind == "speech" for h in got) and len(got) == 4

    def test_it_can_be_switched_off(self):
        eavesdropper, _, whisper = make(32, texts=[f"{NOTE} la {NOTE}"] * 5, room_tone_pass_every=0)
        assert hear(eavesdropper) == [] and whisper.text_calls == []

    def test_it_listens_to_at_most_as_many_seconds_as_asked(self):
        eavesdropper, _, whisper = make(17, texts=[""], room_tone_pass_seconds=1.0)
        hear(eavesdropper)
        assert whisper.text_calls == [(pytest.approx(1.0), False)]

    def test_known_limit_it_only_hears_what_the_cutter_still_holds_about_two_seconds(self):
        # A stretch with no speech is trimmed to its last two seconds before the pass runs, so asking for ten seconds
        # still gives about two. The hearing-debug experiment behaves the same way.
        eavesdropper, _, whisper = make(17, texts=[""], room_tone_pass_seconds=10.0)
        hear(eavesdropper)
        assert whisper.text_calls == [(pytest.approx(2.0), False)]

    def test_it_is_not_tried_while_whisper_is_not_answering(self):
        eavesdropper, _, whisper = make(32, failing=range(0, 10), texts=[f"{NOTE} la {NOTE}"] * 5)
        hear(eavesdropper)
        assert whisper.text_calls == []

    def test_the_defaults_are_the_known_good_ones(self):
        assert (LISTENING.room_tone_pass_every, LISTENING.room_tone_pass_seconds, LISTENING.room_tone_memory) == (3, 10.0, 6)


class TestWhenWhisperIsDown:
    def test_it_is_warned_about_once_for_a_whole_outage(self, logged):
        eavesdropper, _, _ = make(22, failing=[0, 1, 2])
        hear(eavesdropper)
        assert len(logged.of(eavesdropper).warnings()) == 1 and "not answering" in logged.of(eavesdropper).warnings()[0]
        assert "URLError" in logged.of(eavesdropper).warnings()[0]

    def test_a_second_outage_is_warned_about_again(self, logged):
        eavesdropper, _, _ = make(32, failing=[0, 3])
        hear(eavesdropper)
        assert len(logged.of(eavesdropper).warnings()) == 2

    def test_the_audio_is_kept_and_heard_when_whisper_comes_back(self):
        eavesdropper, _, whisper = make(12, [], [seg(0.5, 3.0, "Said while whisper was down.")], failing=[0])
        assert [h.words for h in hear(eavesdropper)] == ["Said while whisper was down."]
        assert whisper.calls[1] == (0.0, 10.0)

    def test_coming_back_is_not_a_warning(self, logged):
        eavesdropper, _, _ = make(22, failing=[0])
        hear(eavesdropper)
        assert len(logged.of(eavesdropper).warnings()) == 1


class TestStopping:
    def test_the_deck_is_closed_when_the_sound_ends(self):
        eavesdropper, deck, _ = make(6)
        hear(eavesdropper)
        assert deck.closed

    def test_closing_stops_the_listening_and_still_gives_the_last_round(self):
        eavesdropper, deck, _ = make(60, [seg(0.5, 3.0, "Heard before I stopped.")])
        got = []
        for item in eavesdropper.hear():
            got.append(item)
            eavesdropper.close()
        assert [h.words for h in got] == ["Heard before I stopped."] and deck.closed

    def test_stopping_the_loop_early_still_closes_the_deck(self):
        eavesdropper, deck, _ = make(60, [seg(0.5, 3.0, "One.")])
        generator = eavesdropper.hear()
        assert next(generator).words == "One."
        generator.close()
        assert deck.closed

    def test_closing_twice_is_fine(self):
        eavesdropper, deck, _ = make(5)
        eavesdropper.close()
        eavesdropper.close()
        assert deck.closed


class TestSettings:
    def test_zero_room_tone_passes_is_allowed(self, logged):
        assert logged.of(make(5, room_tone_pass_every=0)[0]).ok()

    def test_the_hold_is_passed_to_the_cutter(self):
        close_to_the_end = seg(3.5, 4.4, "Close to the end.")
        eavesdropper, _, whisper = make(12, [close_to_the_end], hold_back_seconds=0.5)          # ends 0.6 s before the end of the first round
        assert [h.words for h in hear(eavesdropper)] == ["Close to the end."]
        assert whisper.calls[1][0] == 4.4                                      # kept at the first round, so the next starts there
        eavesdropper, _, whisper = make(12, [close_to_the_end], [close_to_the_end])    # the default hold of 2 s keeps it back
        assert [h.words for h in hear(eavesdropper)] == ["Close to the end."]
        assert whisper.calls[1][0] == 0.0                                      # held back at the first round: audio kept

    def test_the_rewind_is_passed_to_the_cutter(self):
        eavesdropper, _, whisper = make(12, [seg(0.5, 3.0, "A.")], [], rewind_seconds=1.0)
        hear(eavesdropper)
        assert whisper.calls[1][0] == 2.0

    def test_the_buffer_limit_is_passed_to_the_cutter(self):
        replies = [[seg(0.5, 5.0 * n, "A long thought.")] for n in range(1, 4)]
        eavesdropper, _, whisper = make(11.5, *replies, max_cut_seconds=10.0)
        assert [h.words for h in hear(eavesdropper)] == ["A long thought."]
        assert whisper.calls[2][0] == 10.0                                     # forced out at 10 s, so the last round starts there

    def test_a_cutter_can_be_given_instead_of_made(self):
        whisper = FakeWhisper()
        cutter = RollingCutter(whisper, ListeningSettings(cut_every_seconds=2.0))
        eavesdropper = Eavesdropper(ScriptedDeck(5.0), whisper, LISTENING, cutter=cutter)
        hear(eavesdropper)
        assert len(whisper.calls) == 3          # the given cutter's step of 2 s: rounds at 2 s and 4 s, and the last;
        # the Eavesdropper's own cutter (step 5 s) would have made two

    def test_the_cutters_settings_are_passed_on(self):
        eavesdropper, _, whisper = make(5, [], cut_every_seconds=2.0)
        hear(eavesdropper)
        assert len(whisper.calls) >= 3                                          # rounds at 2 s and 4 s, and the last

    def test_good_settings_are_quiet(self, logged):
        assert logged.of(make(5)[0]).ok()


class SlowWhisper(FakeWhisper):
    """A FakeWhisper whose every request takes `seconds` on the clock it was handed, as a real one takes real seconds on the Printer's clock."""

    def __init__(self, clock, seconds, *rounds, **options):
        super().__init__(*rounds, **options)
        self.clock, self.seconds = clock, seconds

    def segments(self, pcm, offset_s=0.0, vad=True):
        self.clock[0] += self.seconds
        return super().segments(pcm, offset_s, vad)

    def text(self, pcm, vad=True):
        self.clock[0] += self.seconds
        return super().text(pcm, vad)


class TestTheTimingLines:
    """Numbers only, for report_delays.py: where listening begins, and each whisper request's stream time and how long it took."""

    @staticmethod
    def timed(seconds, *rounds, texts=(), **options):
        clock = [100.0]
        whisper = SlowWhisper(clock, 2.5, *rounds, texts=texts)
        eavesdropper = Eavesdropper(ScriptedDeck(seconds), whisper, listening_from(options), stream_now=lambda: clock[0], **options)
        return eavesdropper

    def test_listening_says_where_on_the_stream_it_begins(self, logged):
        eavesdropper, _, _ = make(5, start_seconds=30.0)
        hear(eavesdropper)
        assert logged.of(eavesdropper).infos()[0] == "eavesdropper: listening begins at stream 30.0 s"

    def test_each_round_says_the_stream_time_it_reached_and_how_long_whisper_took(self, logged):
        eavesdropper = self.timed(5, [seg(0.5, 3.0, "Hello.")])
        hear(eavesdropper)
        rounds = [line for line in logged.of(eavesdropper).infos() if line.startswith("whisper: a round")]
        assert rounds[0] == "whisper: a round to stream 5.0 s answered in 2.5 s with 1 segment(s)"

    def test_the_room_tone_pass_says_how_long_it_took(self, logged):
        eavesdropper = self.timed(17, texts=[f"(crowd cheers) {NOTE} la la {NOTE}"])
        hear(eavesdropper)
        passes = [line for line in logged.of(eavesdropper).infos() if line.startswith("whisper: the room-tone pass")]
        assert passes == ["whisper: the room-tone pass at stream 15.0 s answered in 2.5 s"]


class TestPrivacy:
    def test_what_was_said_never_gets_into_the_report_or_the_log(self, logged):
        eavesdropper, _, _ = make(12, [seg(0.5, 3.0, "abracadabra says the room")], failing=[1])
        hear(eavesdropper)
        assert "abracadabra" not in " ".join(logged.of(eavesdropper).lines()) and "abracadabra" not in logged.text()


class TestWithARealCutterAndSorter:
    def test_a_longer_conversation_comes_out_in_order(self):
        rounds = [[seg(0.5, 3.0, "First thing said.")],
                  [seg(4.0, 6.0, "Second thing,"), seg(6.2, 7.5, "still going.")],
                  [seg(11.0, 13.0, "(dog barks)")],
                  [seg(15.0, 17.0, f"{NOTE} la la {NOTE}")]]
        eavesdropper, _, _ = make(25, *rounds)
        got = hear(eavesdropper)
        assert [(h.words, h.kind, h.room_tone) for h in got] == [
            ("First thing said.", "speech", ()), ("Second thing, still going.", "speech", ()),
            ("", "", ("(dog barks)",)), ("la la", "lyrics", ())]
        assert [h.ends_at for h in got] == sorted(h.ends_at for h in got)


class HookedDeck(ScriptedDeck):
    """A ScriptedDeck that runs a hook just before it gives out frame number n (counted from 0): a turn beginning or ending."""

    def __init__(self, seconds, hooks=None):
        super().__init__(seconds)
        self.hooks = dict(hooks or {})

    def frames(self):
        for number in range(self.count):
            if self.closed:
                return
            if number in self.hooks:
                self.hooks[number]()
            yield bytes(FRAME_BYTES)


def frame_at(seconds):
    return round(seconds / FRAME_SECONDS)


def make_hooked(seconds, *rounds, texts=(), **options):
    """An Eavesdropper over a HookedDeck; fill `deck.hooks` afterwards with calls on `eavesdropper`."""
    deck, whisper = HookedDeck(seconds), FakeWhisper(*rounds, texts=texts)
    return Eavesdropper(deck, whisper, listening_from(options), **options), deck, whisper


class TestPauseAndSkipAhead:
    def test_nothing_is_sent_to_whisper_while_paused_and_it_starts_fresh_after(self):
        eavesdropper, deck, whisper = make_hooked(14)
        deck.hooks = {frame_at(1): eavesdropper.pause, frame_at(11): eavesdropper.skip_ahead}
        hear(eavesdropper)
        # the 5 s and 10 s rounds were missed in the pause; only the last 3 s are heard, after the clock moved on to about 11
        assert len(whisper.calls) == 1
        offset, length = whisper.calls[0]
        assert offset == pytest.approx(11.0, abs=0.1) and length == pytest.approx(3.0, abs=0.1)

    def test_the_clock_matches_real_time_after_the_skip(self):
        eavesdropper, deck, _ = make_hooked(14)
        deck.hooks = {frame_at(1): eavesdropper.pause, frame_at(11): eavesdropper.skip_ahead}
        hear(eavesdropper)
        assert eavesdropper._cutter.total_seconds == pytest.approx(14.0, abs=0.1)

    def test_a_take_still_to_be_handed_on_when_the_pause_begins_is_dropped(self):
        eavesdropper, _, _ = make_hooked(12, [seg(0.2, 1.0, "First."), seg(1.2, 2.5, "Second.")])
        sounds = eavesdropper.hear()
        assert next(sounds).words == "First."
        eavesdropper.pause()
        assert list(sounds) == []

    def test_a_take_still_to_be_handed_on_when_the_pause_ends_is_dropped_too(self):
        eavesdropper, _, _ = make_hooked(12, [seg(0.2, 1.0, "First."), seg(1.2, 2.5, "Second.")])
        sounds = eavesdropper.hear()
        assert next(sounds).words == "First."
        eavesdropper.pause()
        eavesdropper.skip_ahead()
        assert [h.words for h in sounds] == []

    def test_the_same_words_after_the_skip_are_heard_again(self):
        eavesdropper, deck, whisper = make_hooked(20, [seg(0.5, 2.5, "Hello.")], [seg(10.0, 12.0, "Hello.")])
        deck.hooks = {frame_at(6): eavesdropper.pause, frame_at(9): eavesdropper.skip_ahead}
        assert [h.words for h in hear(eavesdropper)] == ["Hello.", "Hello."]

    def test_without_the_skip_the_same_words_are_still_heard_once(self):
        eavesdropper, _, _ = make_hooked(20, [seg(0.5, 2.5, "Hello.")], [seg(5.5, 7.0, "Hello.")])
        assert [h.words for h in hear(eavesdropper)] == ["Hello."]

    def test_the_room_tone_memory_survives_the_skip(self):
        eavesdropper, deck, _ = make_hooked(14, [seg(0.5, 2.5, "(dog barks)")])
        deck.hooks = {frame_at(6): eavesdropper.pause, frame_at(9): eavesdropper.skip_ahead}
        hear(eavesdropper)
        assert eavesdropper.recent_room_tone == ("(dog barks)",)

    def test_no_last_round_is_asked_of_whisper_if_the_sound_ends_during_a_pause(self):
        eavesdropper, deck, whisper = make_hooked(12, [seg(0.5, 2.5, "Before.")])
        deck.hooks = {frame_at(6): eavesdropper.pause}
        assert [h.words for h in hear(eavesdropper)] == ["Before."]
        assert len(whisper.calls) == 1               # the round at 5 s, and not the last one at the end

    def test_a_skip_with_no_pause_forgets_the_buffer_and_carries_on(self):
        eavesdropper, deck, whisper = make_hooked(14)
        deck.hooks = {frame_at(3): eavesdropper.skip_ahead}
        hear(eavesdropper)
        offset, length = whisper.calls[0]
        assert offset == pytest.approx(3.0, abs=0.1) and length == pytest.approx(5.0, abs=0.1)
        assert eavesdropper._cutter.total_seconds == pytest.approx(14.0, abs=0.1)

    def test_a_result_that_comes_back_after_a_pause_began_is_dropped(self):
        eavesdropper, _, whisper = make_hooked(12, [seg(0.5, 2.5, "Too late.")])
        original = whisper.segments

        def segments_then_a_turn_begins(pcm, offset_s=0.0, vad=True):
            found = original(pcm, offset_s, vad)
            eavesdropper.pause()
            return found
        whisper.segments = segments_then_a_turn_begins
        assert hear(eavesdropper) == []

    def test_the_room_tone_pass_is_not_tried_while_paused(self):
        eavesdropper, _, whisper = make_hooked(12, room_tone_pass_every=1, texts=["(dog barks)"])
        original = whisper.segments

        def nothing_found_and_a_turn_begins(pcm, offset_s=0.0, vad=True):
            original(pcm, offset_s, vad)
            eavesdropper.pause()
            return []
        whisper.segments = nothing_found_and_a_turn_begins
        hear(eavesdropper)
        assert whisper.text_calls == []

    def test_paused_says_whether_a_pause_is_on(self):
        eavesdropper, _, _ = make_hooked(1)
        assert not eavesdropper.paused
        eavesdropper.pause()
        assert eavesdropper.paused
        eavesdropper.skip_ahead()
        assert not eavesdropper.paused

    def test_both_calls_return_at_once_and_may_be_repeated_when_nothing_is_listening(self):
        eavesdropper, _, _ = make_hooked(1)
        done = threading.Thread(target=lambda: [eavesdropper.pause(), eavesdropper.pause(), eavesdropper.skip_ahead(),
                                                eavesdropper.skip_ahead()])
        done.start()
        done.join(timeout=2)
        assert not done.is_alive() and not eavesdropper.paused

    def test_a_skip_asked_for_from_another_thread_while_listening_is_done(self):
        eavesdropper, deck, whisper = make_hooked(14)

        def from_another_thread():
            worker = threading.Thread(target=lambda: (eavesdropper.pause(), eavesdropper.skip_ahead()))
            worker.start()
            worker.join(timeout=2)
        deck.hooks = {frame_at(3): from_another_thread}
        hear(eavesdropper)
        assert whisper.calls[0][0] == pytest.approx(3.0, abs=0.1)

    def test_two_turns_in_a_row_each_count_only_their_own_unheard_time(self):
        eavesdropper, deck, _ = make_hooked(30)
        deck.hooks = {frame_at(1): eavesdropper.pause, frame_at(6): eavesdropper.skip_ahead,
                      frame_at(10): eavesdropper.pause, frame_at(20): eavesdropper.skip_ahead}
        hear(eavesdropper)
        assert eavesdropper._cutter.total_seconds == pytest.approx(30.0, abs=0.1)
