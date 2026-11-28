#!/usr/bin/env python3
"""Stands in for `arecord` so the Printer's real MicDeck can hear a recording as it would hear the room.

MicDeck runs `arecord -q -D DEVICE -f S16_LE -r 16000 -c 1 -t raw` and reads raw samples from its standard output in a
thread of its own. This program takes the same arguments, treats DEVICE as the path of a 16 kHz mono 16-bit WAV file, and
writes its samples to standard output by the wall clock, the way a microphone delivers sound: the room does not wait while
whisper works. (The WavDeck, by contrast, pauses after each frame it hands out, so the recording stops while the
Eavesdropper is busy with a whisper round, and a slow round makes the whole recording play slower.) After the recording,
a few seconds of quiet, then it ends. Standard library only.

    arecord_from_wav.py -q -D AUDIO.wav -f S16_LE -r 16000 -c 1 -t raw
"""
import sys
import time
import wave

CHUNK_SECONDS = 0.03                                         # MicDeck reads 30 ms frames
QUIET_TAIL_SECONDS = 3.0                                     # quiet after the recording, so the last words can end


def main() -> None:
    path = sys.argv[sys.argv.index("-D") + 1]
    with wave.open(path, "rb") as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (16000, 1, 2), "need 16 kHz mono 16-bit"
        pcm = wav.readframes(wav.getnframes())
    pcm += bytes(int(QUIET_TAIL_SECONDS * 16000) * 2)
    step = int(CHUNK_SECONDS * 16000) * 2
    out = sys.stdout.buffer
    started = time.monotonic()
    for offset in range(0, len(pcm), step):
        wait = offset / 2 / 16000 - (time.monotonic() - started)   # each chunk when its time comes, never drifting
        if wait > 0:
            time.sleep(wait)
        out.write(pcm[offset:offset + step])
        out.flush()


if __name__ == "__main__":
    try:
        main()
    except BrokenPipeError:                                  # MicDeck closed the pipe: it has stopped listening
        pass
