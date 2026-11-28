#!/usr/bin/env python3
"""Cuts a bakeoff slice out of a 16 kHz mono 16-bit WAV, sample for sample, and prints the MD5 of its samples.

Standard library only, so it runs on pom1, which has no ffmpeg. A cut at whole seconds of a PCM WAV is exact, so the same cut made
on two machines gives the same samples; the MD5 says whether it did (phase 1's October 26 slice, minutes 61 to 76, is
ff5845771298cbcc559bc744e1600add).

    cut_slice.py SOURCE.wav OUT.wav --start-seconds 3660 --seconds 900
"""
import argparse
import hashlib
import wave

SAMPLE_RATE, CHANNELS, SAMPLE_BYTES = 16000, 1, 2


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("source")
    parser.add_argument("out")
    parser.add_argument("--start-seconds", type=int, required=True)
    parser.add_argument("--seconds", type=int, required=True)
    args = parser.parse_args()
    with wave.open(args.source, "rb") as source:
        assert (source.getframerate(), source.getnchannels(), source.getsampwidth()) == (SAMPLE_RATE, CHANNELS, SAMPLE_BYTES), \
            "need 16 kHz mono 16-bit"
        source.setpos(args.start_seconds * SAMPLE_RATE)
        samples = source.readframes(args.seconds * SAMPLE_RATE)
    assert len(samples) == args.seconds * SAMPLE_RATE * SAMPLE_BYTES, "the source is shorter than the slice"
    with wave.open(args.out, "wb") as out:
        out.setnchannels(CHANNELS)
        out.setsampwidth(SAMPLE_BYTES)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(samples)
    print(hashlib.md5(samples).hexdigest())


if __name__ == "__main__":
    main()
