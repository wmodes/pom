#!/usr/bin/env python3
"""Contestant 1, ours as it is: the Printer's own listening side, from src/, unchanged.

The real MicDeck hears the slice as it would hear the room, into the real Eavesdropper, whose RollingCutter asks a
whisper-server every `cut_every_seconds` about everything since the last finished segment (see
src/pom/listening/rolling_cutter.py). The MicDeck's `arecord` is `arecord_from_wav.py`, which plays the slice by the wall
clock, so the sound keeps coming while whisper works, and the MicDeck's own buffer (`buffer_seconds`) drops the oldest
sound if the Eavesdropper falls behind, exactly as live. (The first full run used the WavDeck, which pauses the recording
while whisper works; that run heard the slice at 0.75 times real speed, so its delays measured the WavDeck, not the
Printer.) Every setting is the Printer's, from config/pom.toml; only the whisper address is the bake-off's own server. No
interest scoring: this measures hearing only. Each take the Eavesdropper hands on is one event; the MicDeck's warnings
about dropped sound go to client.log.

Ours with one practice from the research added, each run as its own contestant (`--practice`):
  * `padded` (contestant 6): whisper's voice detector pads speech by 400 ms instead of whisper.cpp's 30 ms. Nothing changes
    here: run.sh starts the whisper-server with its own setting for it (`-vp 400`), and our client never sends that field.
  * `backtoback` (contestant 7): the next round runs as soon as the last one has finished and at least `MIN_NEW_SECONDS` of
    new audio has arrived (whisper_streaming's `min_chunk`), instead of every `cut_every_seconds` of audio. A small
    RollingCutter subclass, handed to the real Eavesdropper through its `cutter` argument; everything else is the
    RollingCutter's own.

    contestant_ours.py RUN_DIR --whisper-url http://127.0.0.1:8210 [--practice none|padded|backtoback]
"""
import argparse
import dataclasses
import sys
from pathlib import Path
from typing import Callable

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import AUDIO, ROOT, EventLog, write_meta  # noqa: E402

sys.path.insert(0, str(ROOT / "src"))
from pom.bookkeeper import Bookkeeper  # noqa: E402
from pom.config import Config  # noqa: E402
from pom.listening import TranscriptionPipeline, MicDeck, RollingCutter, WhisperModelClient  # noqa: E402

ARECORD = Path(__file__).resolve().parent / "arecord_from_wav.py"
MIN_NEW_SECONDS = 1.0                 # back to back: the least new audio worth a round (whisper_streaming's min_chunk)
CAUGHT_UP_SECONDS = 0.5               # back to back: the cutter has caught up with the room when it is this close to the wall clock


class BackToBackCutter(RollingCutter):
    """The RollingCutter, with its rounds run back to back instead of every `cut_every_seconds` of audio.

    A round is due once the audio that arrived while whisper worked has been fed in (the cutter has caught up with the room)
    and at least MIN_NEW_SECONDS of it is new. Each round then reads everything that has arrived; the rest is the
    RollingCutter's own (the hold-back, the trimming, the forced cut).
    """

    def __init__(self, *args, caught_up: Callable[[float], bool], **kwargs):
        super().__init__(*args, **kwargs)
        self._caught_up = caught_up
        self._last_cut_at = 0.0

    def due(self) -> bool:
        total = self.total_seconds
        return total - self._last_cut_at >= MIN_NEW_SECONDS and self._caught_up(total)

    def cut(self, final: bool = False):
        self._last_cut_at = self.total_seconds
        self._next = self._last_cut_at        # the RollingCutter reads up to its next due time: here, all that has arrived
        return super().cut(final=final)
from pom.modelcomms import ModelComms  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--whisper-url", required=True)
    parser.add_argument("--practice", choices=["none", "padded", "backtoback"], default="none")
    args = parser.parse_args()
    name = "ours" if args.practice == "none" else args.practice

    config = Config.load(ROOT / "config" / "pom.toml")
    bookkeeper = Bookkeeper()
    bookkeeper.set_up("WARNING")
    listening = dataclasses.replace(config.listening, whisper_url=args.whisper_url)
    client = WhisperModelClient(listening, ModelComms(listening.whisper_url, config.modelcomms.health_timeout_seconds), bookkeeper=bookkeeper)
    write_meta(args.run_dir, contestant=name, practice=args.practice, audio=str(AUDIO), deck="MicDeck",
               cut_every_seconds=listening.cut_every_seconds, hold_back_seconds=listening.hold_back_seconds,
               max_cut_seconds=listening.max_cut_seconds, buffer_seconds=listening.buffer_seconds,
               **({"min_new_seconds": MIN_NEW_SECONDS} if args.practice == "backtoback" else {}))

    log = EventLog(args.run_dir)
    log.start()                                                # the stand-in arecord starts playing as the MicDeck is made
    deck = MicDeck(str(AUDIO), arecord=str(ARECORD), listening=listening, bookkeeper=bookkeeper)
    cutter = None
    if args.practice == "backtoback":
        cutter = BackToBackCutter(client, listening, bookkeeper=bookkeeper,
                                  caught_up=lambda total: total >= log.now() - CAUGHT_UP_SECONDS)
    ears = TranscriptionPipeline(deck, client, listening, cutter=cutter, bookkeeper=bookkeeper)
    for take in ears.hear():
        if take.words:
            log.write(take.words, end=take.ends_at)
    log.close()


if __name__ == "__main__":
    main()
