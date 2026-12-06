#!/usr/bin/env python3
"""Whisper Bakeoff phase 2: one run of the control with one change (documentation/testing/Whisper Bakeoff.md decides every value).

The Printer's own listening side from src/: the real MicDeck hears the slice through `arecord_from_wav.py`, which plays it by the wall
clock, so the sound keeps coming while whisper works, and the MicDeck's buffer drops the oldest sound if the hearing falls behind, as
live. The real Eavesdropper and RollingCutter do the hearing. Every setting is the Printer's, from config/pom.toml, except the control's
three (hold-back 0, repeat skip off, quiet-round pass off) and the one the run changes.

    contestant_wb2.py RUN_DIR --run N --audio SLICE.wav --whisper-url http://127.0.0.1:8210

The runs (N), each one change from the control:
   0  control
   1  padding 400 ms                 (the whisper-server's own setting; the driver starts it with -vp 400; nothing changes here)
   2  context                        each request carries, as whisper's `prompt`, the text kept in the latest round that kept any
   3  cadence 10 s                   4  cadence 15 s                   5  cadence 30 s
   6  fixed 5 s window               FixedWindowCutter: drop the last segment and start the next window at its start; one guard, counted
   7  hold-back 2 s                  the forced cut rides along; its fire count is recorded
   8  repeat skip on                 9  quiet-round pass on (every 3 empty rounds, 10 s)
  10  room-tone split off            PassThroughSplitter: whisper's text is the words, captions and all
  11  the three that helped, together (a follow-up, Wes 2026-11-28): padding 400 ms (the driver's -vp 400), hold-back 2 s, cadence 10 s

Writes RUN_DIR/events.jsonl (each Take's words and when, from the first frame) and RUN_DIR/meta.json (the run, every [listening] setting
in force, whisper requests and time, forced cut-offs, the guard's count, and the sound dropped with when). Nothing printed holds the
room's words.
"""
import argparse
import dataclasses
import sys
import threading
import time
import wave
from pathlib import Path
from typing import List

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import ROOT, EventLog, write_meta  # noqa: E402

sys.path.insert(0, str(ROOT / "src"))
from pom.bookkeeper import Bookkeeper  # noqa: E402
from pom.config import Config  # noqa: E402
from pom.listening import TranscriptionPipeline, MicDeck, RollingCutter, Segment, Tracks, WhisperModelClient  # noqa: E402
from pom.listening.audio_format import FRAME_SECONDS  # noqa: E402
from pom.listening.rolling_cutter import _NOISE_KEPT, _REHEARD_SLACK, _SHORTEST_WINDOW, join_unfinished  # noqa: E402  (held variables 14, 15, 19)
from pom.listening.track_splitter import KIND_NONE, KIND_SPEECH  # noqa: E402
from pom.modelcomms import ModelComms  # noqa: E402

ARECORD = Path(__file__).resolve().parent / "arecord_from_wav.py"
DROPS_SAMPLE_SECONDS = 1.0                 # how often the MicDeck's dropped-frame count is read, for when sound was lost

# The control (Wes, 2026-11-28): the Printer's settings with these three changed.
CONTROL = {"hold_back_seconds": 0.0, "skip_repeats": False, "room_tone_pass_every": 0}
# The runs that are the Printer's own code with one setting changed.
SETTING_RUNS = {3: {"cut_every_seconds": 10.0}, 4: {"cut_every_seconds": 15.0}, 5: {"cut_every_seconds": 30.0},
                7: {"hold_back_seconds": 2.0}, 8: {"skip_repeats": True}, 9: {"room_tone_pass_every": 3},
                11: {"hold_back_seconds": 2.0, "cut_every_seconds": 10.0}}      # run 11 also has the driver's -vp 400
RUNS = range(12)


class CountingClient(WhisperModelClient):
    """The real WhisperModelClient, counting its requests and the time whisper took. With `prompt` set (run 2), each request carries it."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.prompt = ""
        self.requests = 0
        self.whisper_seconds = 0.0

    def _ask(self, pcm, fields):
        if self.prompt:
            fields = dict(fields, prompt=self.prompt)
        began = time.monotonic()
        try:
            return super()._ask(pcm, fields)
        finally:
            self.requests += 1
            self.whisper_seconds += time.monotonic() - began


class ContextCutter(RollingCutter):
    """Run 2: the RollingCutter, handing the text it kept in a round to the client as the next requests' prompt.

    whisper-server has no switch for remembering the last request; the `prompt` field is its only way in (variables 10 and 11). The
    text of the latest round that kept anything is sent whole; whisper keeps only its own last 224 tokens of a prompt.
    """

    def cut(self, final: bool = False) -> List[Segment]:
        done = super().cut(final=final)
        if done:
            self._client.prompt = " ".join(s.text for s in done)
        return done


class FixedWindowCutter(RollingCutter):
    """Run 6: a fixed window instead of a rolling one; every other rule of the RollingCutter as it is.

    A round is due once `cut_every_seconds` of audio lies past the window's start, and sends exactly that stretch. Every segment whisper
    returns is kept except the last, which the window's edge may have cut; the next window starts at that last segment's start, so it is
    read again whole. The join (18), the shortest window (14), the noise trim (15) and the reheard slack (19) are the RollingCutter's,
    unchanged. The one guard: if the next start would not move forward (one segment that begins at the window's start, a sentence longer
    than the window), everything found is kept and the next window starts after it, so the same audio is never sent forever.
    `guard_fired` counts it.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.guard_fired = 0

    def due(self) -> bool:
        return self.total_seconds >= self._start + self.listening.cut_every_seconds

    def cut(self, final: bool = False) -> List[Segment]:
        total = self.total_seconds
        end = total if final else min(self._start + self.listening.cut_every_seconds, total)
        window = self._buffer_to(end)
        found: List[Segment] = []
        if end - self._start >= _SHORTEST_WINDOW:
            started = self._clock()
            try:
                found = join_unfinished(self._client.segments(window, self._start, vad=self._vad))
            except Exception as problem:
                self.logger.warning("whisper could not be asked for segments (%s)", type(problem).__name__)
                return []
            self.took = self._clock() - started
            if self._client.error:
                return []
        if not found:
            self._trim(end - _NOISE_KEPT)
            return []
        found = [s for s in found if s.end > self._last_end + _REHEARD_SLACK]
        if final:
            done, restart = found, end
        elif not found:                                   # only what was already kept: nothing new here
            done, restart = [], end
        else:
            done, restart = found[:-1], found[-1].start
            if restart <= self._start:                    # the guard
                done, restart = found, found[-1].end
                self.guard_fired += 1
        if done:
            self._last_end = done[-1].end
        self._trim(restart)
        return done


class PassThroughSplitter:
    """Run 10: no room-tone split. Whisper's text is the words, captions and blanks included."""

    def split(self, raw, plain_text: bool = True) -> Tracks:
        words = " ".join(raw.split()) if isinstance(raw, str) else ""
        return Tracks(words, (), KIND_SPEECH if words else KIND_NONE)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--run", type=int, required=True, choices=RUNS)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--whisper-url", required=True)
    args = parser.parse_args()

    config = Config.load(ROOT / "config" / "pom.toml")
    bookkeeper = Bookkeeper()
    bookkeeper.set_up("WARNING")
    settings = {**CONTROL, **SETTING_RUNS.get(args.run, {})}         # the run's own value wins over the control's
    listening = dataclasses.replace(config.listening, whisper_url=args.whisper_url, **settings)
    client = CountingClient(listening, ModelComms(listening.whisper_url, config.modelcomms.health_timeout_seconds), bookkeeper=bookkeeper)
    cutter_class = {2: ContextCutter, 6: FixedWindowCutter}.get(args.run, RollingCutter)
    cutter = cutter_class(client, listening, bookkeeper=bookkeeper)
    splitter = PassThroughSplitter() if args.run == 10 else None

    log = EventLog(args.run_dir)
    first_frame = threading.Event()

    def heard():                                              # the MicDeck's reader thread, once per frame
        if not first_frame.is_set():
            log.start()                                       # time zero is the first frame the MicDeck receives
            first_frame.set()

    deck = MicDeck(str(args.audio), arecord=str(ARECORD), listening=listening, heard=heard, bookkeeper=bookkeeper)
    drops, done = [], threading.Event()

    def watch_drops():
        seen = 0
        while not done.wait(DROPS_SAMPLE_SECONDS):
            if first_frame.is_set() and deck.dropped_frames != seen:
                seen = deck.dropped_frames
                drops.append({"t": round(log.now(), 1), "dropped_frames": seen})

    threading.Thread(target=watch_drops, daemon=True).start()
    ears = TranscriptionPipeline(deck, client, listening, splitter=splitter, cutter=cutter, bookkeeper=bookkeeper)
    for take in ears.hear():
        if take.words:
            log.write(take.words, end=take.ends_at)
    done.set()
    log.close()
    with wave.open(str(args.audio), "rb") as audio:
        audio_seconds = audio.getnframes() / audio.getframerate()
    write_meta(args.run_dir, run=args.run, audio=str(args.audio), audio_seconds=audio_seconds, deck="MicDeck",
               listening=dataclasses.asdict(listening),
               whisper_requests=client.requests, whisper_seconds=round(client.whisper_seconds, 1),
               forced_cut_offs=cutter.forced, guard_fired=getattr(cutter, "guard_fired", None),
               dropped_frames=deck.dropped_frames, seconds_lost=round(deck.dropped_frames * FRAME_SECONDS, 2), drops=drops)


if __name__ == "__main__":
    main()
