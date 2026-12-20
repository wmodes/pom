"""The HingeFinder: sound in, hinges out.

It joins the listening side to the BarKeeper. The TranscriptionPipeline says what was heard; the TakeCutter cuts the words into
sentences; the Scorer scores each sentence; the BarKeeper says whether a score stands out enough to answer.
`find()` yields one Attempt for each thing heard, and the one that qualified (`is_hinge`) is the hinge: the
sentence the oracle will be asked about, word for word.

Design decisions, and why:
  * `find()` is a plain generator, like the TranscriptionPipeline's `hear()`, so this module needs no threads. It blocks while it waits
    for sound and while the Scorer works. The Conductor runs it in a thread of its own, and a testbench can print every
    Attempt, which is why the ones that did not qualify are yielded too.
  * Time is the TranscriptionPipeline's: counted in audio received, so a recording replayed at any speed qualifies exactly as a live run.
  * Only whole sentences are scored; clauses and phrases are not (the same rule the hearing-debug experiment used).
  * ROOM TONE. Room tone like "(dog barks)" is yielded either way, so a testbench can show it. With
    `[listening] score_room_tone` off (the default) it is not scored and the BarKeeper never sees it: `score` is None and
    `ruling` is None. With it on, the room tone is scored like a sentence and counted by the BarKeeper, so a sound can be the
    hinge. How room tone scores is untried; whisper sometimes invents it.
  * Nothing here may stop the oracle (see pom/__init__.py). A Scorer that cannot score gives an unscored sentence, which the
    BarKeeper ignores; nothing is raised.
  * AN ATTEMPT CARRIES CHECKED VALUES. The time a take ended (from the TranscriptionPipeline) and the score (from the Scorer) are checked by the
    finder's ValueChecker before they go to the BarKeeper or into the Attempt (Design Audit 04 item 3), so every part downstream sees the
    same values: a time below 0 is 0 and one that is not a number is the stream time now (`stream_now`); a score below 0 is 0 and one that
    is not a number is None (unscored). Each with a warning.
  * What was heard is never logged: the sentences live only in the objects this yields. Each scoring logs numbers only, one line, so a night
    can be looked back on (and `scripts/dev/pipeline/report_delays.py` reads its timings): the kind, how many words, the stream time it was
    heard at, how long the Scorer took (on the Printer's one clock, `stream_now`), the score (in demo mode also the multiplied score it was
    judged by), the bar it was judged against, the ruling, and the modes: "demo" or "normal", and "; silent" while silent mode is on, as in
        scored a speech of 12 words heard at stream 486.1 s in 1.5 s: score 6.30 (×1.5 = 9.45) against a bar of 7.30: qualified (demo; silent)
    A score or bar that is missing is "none". The silent switch is asked only for this line; holding back is the Conductor's.
  * Every part is passed in, already built (the entry point takes their settings from Config); this module never reads Config.
  * DEMO MODE. While the DemoModeSwitch it is handed is on, each sentence is judged the way a typed line is: its score is
    multiplied by `[qualifying] typed_lines_score_multiplier` and ruled by the BarKeeper's `rule_typed` with `typed_lines_bar_influence`
    (the same bar, no cooldown, and none started). The Attempt carries the multiplied score, as a typed line's does, and keeps its own
    kind (speech or lyrics). The log line for the scoring says "demo" and the multiplied score. Without a switch, or with it off, nothing changes.
  * Pausing while the oracle writes and the typewriter prints is the Conductor's job: it calls the TranscriptionPipeline's `pause()`
    when a turn begins and `skip_ahead()` when it ends. The consumer keeps taking from `find()` the whole time, and while the
    TranscriptionPipeline is paused the rest of the take being cut is dropped unscored, so nothing is sent to the Scorer during a turn.
"""
from typing import Callable, Iterator, Optional

from pom.listening.take_cutter import ClipLevel
from pom.bookkeeper.bookkeeper import Bookkeeper
from pom.defaults import ListeningSettings, QualifyingSettings
from pom.qualifying.attempt import Attempt
from pom.scoring.clip_scorer import ScoredBy
from pom.value_checker import ValueChecker

DEBUG = None   # None follows the project debug flag; True/False overrides it for this module

ROOM_TONE = "room_tone"


def _two_places(value: Optional[float]) -> str:
    """A score or a bar for the log line: two decimal places, or "none"."""
    return "none" if value is None else f"{value:.2f}"


class HingeFinder:
    """Finds the sentences worth answering in what the room says.

    Attributes:
        listening: The `[listening]` settings it was handed (it reads `score_room_tone`).
        qualifying: The `[qualifying]` settings it was handed (it reads the two `typed_lines_` settings, for demo mode).
        demo: The DemoModeSwitch it asks about each sentence, or None (demo mode is never on).
        silent: The SilentModeSwitch it asks about each sentence, only to say so in the log line, or None (never silent).
    """

    def __init__(self, transcription_pipeline, take_cutter, scorer, bar_keeper, listening: ListeningSettings, bookkeeper: Optional[Bookkeeper] = None,
                 stream_now: Optional[Callable[[], float]] = None, qualifying: Optional[QualifyingSettings] = None, demo=None,
                 silent=None):
        """Args:
            transcription_pipeline: A TranscriptionPipeline (anything with hear(), paused and close()).
            take cutter: A TakeCutter that cuts words into sentences.
            scorer: A Scorer that scores a clip, or plain text with score_text().
            bar_keeper: A BarKeeper that says whether a score is a qualifier.
            listening: The `[listening]` section: `score_room_tone`, True lets room tone be scored and become hinges, False leaves it unscored.
            bookkeeper: The Bookkeeper the entry point built; it hands this class its logger. None (a test or a tool) gives a plain one.
            stream_now: The stream time now (the Printer's Timekeeper's `now`): the fallback value for a take's time that is not a number,
                and the clock that times each scoring for the log. None (a test or a tool) gives a Timekeeper of its own, which runs on real
                seconds from now.
            qualifying: The `[qualifying]` section: `typed_lines_score_multiplier` and `typed_lines_bar_influence`, used while demo mode is
                on. None (a test or a tool) gives the defaults.
            demo: The DemoModeSwitch (anything with `on`), asked about each sentence. None means demo mode is never on.
            silent: The SilentModeSwitch (anything with `on`), asked about each sentence for the log line only. None means never silent.
        """
        self.logger = (bookkeeper or Bookkeeper()).logger_for(__name__, debug=DEBUG)
        self.check = ValueChecker(self.logger, "HingeFinder", stream_now)
        self._stream_now = self.check.stream_now           # the Printer's one clock, for how long each scoring took
        self._transcription_pipeline = transcription_pipeline
        self._take_cutter = take_cutter
        self._scorer = scorer
        self._bar_keeper = bar_keeper
        self.listening = listening
        self.qualifying = qualifying if qualifying is not None else QualifyingSettings()
        self.demo = demo
        self.silent = silent

    def find(self) -> Iterator[Attempt]:
        """Yields an Attempt for each thing heard, as it is scored. Blocks while waiting for sound.

        Ends when the TranscriptionPipeline's sound ends or the finder is closed.
        """
        for heard in self._transcription_pipeline.hear():
            for tone in heard.room_tone:
                if self._transcription_pipeline.paused:
                    break
                yield self._sentence(tone, ROOM_TONE, heard.ends_at, score_it=self.listening.score_room_tone)
            if not heard.words:
                continue
            for clip in self._take_cutter.split(heard.words, heard_at=heard.ends_at):
                if self._transcription_pipeline.paused:
                    break                  # a turn began: the rest of this take was said before it
                if clip.level is ClipLevel.SENTENCE:
                    yield self._sentence(clip.text, heard.kind, heard.ends_at, clip=clip)

    def _sentence(self, text: str, kind: str, now: float, clip=None, score_it: bool = True) -> Attempt:
        """Scores the text (unless it is room tone that is not to be considered) and asks the BarKeeper about it."""
        now = self.check.stream_time(now, method="find", argument="heard_at")
        bar, held = self._bar_keeper.bar_at(now), self._bar_keeper.window_size_at(now)
        if not score_it:
            return Attempt(text, kind, None, ScoredBy.UNSCORED, None, now, bar, held, self._bar_keeper.counted)
        started = self._stream_now()
        result = self._scorer.score(clip) if clip is not None else self._scorer.score_text(text, now)
        scoring_seconds = self._stream_now() - started
        raw = score = self.check.score(result.score, method="find")
        demo = self._on(self.demo, "demo mode")
        multiplier = self.qualifying.typed_lines_score_multiplier
        if demo:                    # judged as if typed to the Printer: the typed lines' bump and ruling, no cooldown
            score = None if score is None else score * multiplier
            ruling = self._bar_keeper.rule_typed(score, now, bar_influence=self.qualifying.typed_lines_bar_influence)
        else:
            ruling = self._bar_keeper.rule(score, now)
        boosted = f" (×{multiplier:g} = {_two_places(score)})" if demo and raw is not None else ""
        self.logger.info("scored a %s of %d words heard at stream %.1f s in %.1f s: score %s%s against a bar of %s: %s (%s%s)", kind,
                         len(text.split()), now, scoring_seconds, _two_places(raw), boosted, _two_places(bar), ruling.value,
                         "demo" if demo else "normal", "; silent" if self._on(self.silent, "silent mode") else "")
        return Attempt(text, kind, score, result.scored_by, ruling, now, bar, held, self._bar_keeper.counted)

    def _on(self, switch, mode: str) -> bool:
        """True while a mode's switch says it is on. A switch that cannot be asked counts as off, with a warning: a helper never stops
        the hearing."""
        if switch is None:
            return False
        try:
            return switch.on is True
        except Exception as problem:
            self.logger.warning("the %s switch could not be asked (%s); it counts as off", mode, type(problem).__name__)
            return False

    def close(self) -> None:
        """Stops listening. Safe to call more than once."""
        self._transcription_pipeline.close()
