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

    contestant_ours.py RUN_DIR --whisper-url http://127.0.0.1:8210
"""
import argparse
import dataclasses
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import AUDIO, ROOT, EventLog, write_meta  # noqa: E402

sys.path.insert(0, str(ROOT / "src"))
from pom.bookkeeper import Bookkeeper  # noqa: E402
from pom.config import Config  # noqa: E402
from pom.listening import Eavesdropper, MicDeck, WhisperModelClient  # noqa: E402

ARECORD = Path(__file__).resolve().parent / "arecord_from_wav.py"
from pom.modelcomms import ModelComms  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--whisper-url", required=True)
    args = parser.parse_args()

    config = Config.load(ROOT / "config" / "pom.toml")
    bookkeeper = Bookkeeper()
    bookkeeper.set_up("WARNING")
    listening = dataclasses.replace(config.listening, whisper_url=args.whisper_url)
    client = WhisperModelClient(listening, ModelComms(listening.whisper_url, config.modelcomms.health_timeout_seconds), bookkeeper=bookkeeper)
    write_meta(args.run_dir, contestant="ours", audio=str(AUDIO), deck="MicDeck", cut_every_seconds=listening.cut_every_seconds,
               hold_back_seconds=listening.hold_back_seconds, max_cut_seconds=listening.max_cut_seconds,
               buffer_seconds=listening.buffer_seconds)

    log = EventLog(args.run_dir)
    log.start()                                                # the stand-in arecord starts playing as the MicDeck is made
    deck = MicDeck(str(AUDIO), arecord=str(ARECORD), listening=listening, bookkeeper=bookkeeper)
    ears = Eavesdropper(deck, client, listening, bookkeeper=bookkeeper)
    for take in ears.hear():
        if take.words:
            log.write(take.words, end=take.ends_at)
    log.close()


if __name__ == "__main__":
    main()
