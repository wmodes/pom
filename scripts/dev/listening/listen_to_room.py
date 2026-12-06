#!/usr/bin/env python3
"""Play with the whole listening side: the microphone (or a recording) through the TranscriptionPipeline, the ClipScorer and the BarKeeper.

It is the real HingeFinder (the TranscriptionPipeline, the TakeCutter, the ClipScorer and the BarKeeper joined) and nothing
else: every sentence it hears is shown with its score and where the bar stands, and the ones that would qualify as the
Printer are marked. It needs a whisper-server running (the address is `listening.whisper_url`) and the scorer model's
llama-server; the settings are all in config/pom.toml.

Nothing you say is kept. The words are shown here and nowhere else, so do not redirect this output to a file.

Usage:
    listen_to_room.py                              # listen to the microphone (on the Pi)
    listen_to_room.py --wav meeting.wav            # play a 16 kHz mono recording (ffmpeg -i in -ar 16000 -ac 1 out.wav)
    listen_to_room.py --wav meeting.wav --speed 0  # as fast as possible; the answers are the same as a live run's

To start whisper the way that worked in the room:
    whisper-server -m ggml-base.en.bin --vad -vm ggml-silero-v6.2.0.bin -vt 0.5 --port 8110 -t 4
"""
import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))

from pom.bookkeeper import Bookkeeper  # noqa: E402
from pom.conductor import NoSoundSource  # noqa: E402
from pom.config import Config  # noqa: E402
from pom.printer_builder import Options, PrinterBuilder  # noqa: E402
from pom.qualifying import Ruling  # noqa: E402


def stamp(seconds: float) -> str:
    """A place in the audio stream as +hh:mm:ss."""
    whole = int(seconds)
    return f"+{whole // 3600:02d}:{whole % 3600 // 60:02d}:{whole % 60:02d}"


def standing(sentence) -> str:
    """Where a score stands, for the end of its line."""
    if sentence.ruling is Ruling.NO_MARK or sentence.bar is None:
        return "[no score]"
    return (("<-- would qualify  " if sentence.is_hinge else "") +
            f"[window {sentence.window_size} scores, bar {sentence.bar:.2f}" +
            ("; held" if sentence.ruling is Ruling.HELD else "") + "]")


def make_builder(args, config: Config, bookkeeper: Bookkeeper = None) -> PrinterBuilder:
    """The Printer's own builder for this run: the recording at its speed, or the microphone."""
    return PrinterBuilder(config, Options(config_path=args.config, wav=args.wav, speed=args.speed), root=ROOT, bookkeeper=bookkeeper)


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--config", default=str(ROOT / "config" / "pom.toml"), help="the config file to read")
    parser.add_argument("--wav", help="play this 16 kHz mono recording instead of listening to the microphone")
    parser.add_argument("--speed", type=float, default=1.0, help="recording speed: 1 is real time, 0 is as fast as possible")
    args = parser.parse_args()

    config = Config.load(args.config)
    bookkeeper = Bookkeeper(strict=config.strict)
    bookkeeper.set_up("WARNING", debug=config.debug)
    listening, qualifying, settings = config.listening, config.qualifying, config.scorer
    builder = make_builder(args, config, bookkeeper)
    if not builder.whisper_comms.is_up():
        sys.exit(f"the whisper-server is not answering at {listening.whisper_url}; see the top of this file for how to start it")
    try:
        finder, _ = builder.make_room()                  # the Printer's own room: the deck, the TranscriptionPipeline and the HingeFinder ("auto" finds the card)
    except NoSoundSource:
        sys.exit("no sound card was found (the log above says what was looked for)")
    scorer, bar_keeper = builder.scorer, builder.bar_keeper

    print("hear: what you say is shown here and kept nowhere. Do not redirect this output to a file.")
    print(f"  whisper at {listening.whisper_url}; scorer at {settings.url}")
    print(f"  listening to {'the recording ' + args.wav if args.wav else 'the microphone (' + listening.device + ')'}; "
          f"a whisper run every {listening.cut_every_seconds:g} s")
    print(f"  qualifying ({qualifying.algorithm}): a score above {bar_keeper.describe()}")
    print(f"  room tone {'is' if listening.score_room_tone else 'is not'} scored")
    print(f"  scorer model: {'ready' if scorer.warm_up() else 'NOT answering (sentences will go unscored)'}")
    print("  Listening. ctrl-C quits.", flush=True)

    try:
        for sentence in finder.find():
            when = stamp(sentence.heard_at)
            if sentence.score is None and sentence.ruling is None:
                print(f"\n[{when}] room tone, not scored: {sentence.text}", flush=True)
                continue
            shown = f"{sentence.score:5.2f}" if sentence.score is not None else "  -  "
            print(f"\n[{when}] {sentence.kind:<7} {shown}  {sentence.scored_by.value:<16} {sentence.text}   "
                  f"{standing(sentence)}", flush=True)
    except KeyboardInterrupt:
        print()
    finally:
        finder.close()
    # every part's problems were logged as they happened, above


if __name__ == "__main__":
    main()
