#!/usr/bin/env python3
"""Contestant 5, whisper.cpp trusted: give whisper what it was built for, a whole 30 s window, and take what it gives back.

Whisper reads audio 30 s at a time (its encoder pays for a full 30 s window whatever the clip's length), finds the speech with
its own voice detector, punctuates, and uses the earlier text as context. So:

  * Wait until 30 s of audio has arrived past the window's start, then send that window once (the end of the audio: what is left).
  * Take every segment whisper returns except the last, which may run past the window's edge; the next window starts at that
    last segment's start, so it is read again, whole. (One segment: take it and start at its end. None: start 1 s before the
    window's end, so a sentence just beginning is not lost.)
  * The previous windows' text, its last 200 characters, goes in as the prompt.
  * Whisper's voice detector pads speech by 400 ms (faster-whisper's default), not whisper.cpp's 30 ms.
No re-sending of the same audio, no hold-back, no agreement rule: whisper decides.

    contestant_trusted.py RUN_DIR --whisper-url http://127.0.0.1:8210
"""
import argparse
import sys
import threading
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import AUDIO, SAMPLE_BYTES, SAMPLE_RATE, EventLog, parse_srt, play, read_pcm, wav_bytes, write_meta  # noqa: E402

WINDOW_SECONDS = 30.0
VAD_SPEECH_PAD_MS = 400
PROMPT_CHARS = 200
NO_SPEECH_OVERLAP_SECONDS = 1.0


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--whisper-url", required=True)
    args = parser.parse_args()
    url = args.whisper_url.rstrip("/") + "/inference"

    pcm = read_pcm()
    total = len(pcm) / SAMPLE_BYTES / SAMPLE_RATE
    arrived = [0]                                          # bytes of the audio that have arrived so far
    done = threading.Event()

    def send(chunk):
        arrived[0] += len(chunk)

    log = EventLog(args.run_dir)
    log.start()
    threading.Thread(target=lambda: (play(pcm, send, log), done.set()), daemon=True).start()

    start, said, requests_made, whisper_seconds = 0.0, "", 0, 0.0
    while start < total - 0.5:
        end = min(start + WINDOW_SECONDS, total)
        while arrived[0] / SAMPLE_BYTES / SAMPLE_RATE < end and not done.is_set():
            time.sleep(0.05)
        final = end >= total - 0.01
        window = pcm[int(start * SAMPLE_RATE) * SAMPLE_BYTES:int(end * SAMPLE_RATE) * SAMPLE_BYTES]
        fields = {"response_format": "srt", "prompt": said[-PROMPT_CHARS:], "vad": "true", "vad_speech_pad_ms": str(VAD_SPEECH_PAD_MS),
                  "temperature": "0.0", "max_len": "0", "split_on_word": "false"}      # every field every time (the server keeps them)
        began = time.monotonic()
        reply = requests.post(url, data=fields, files={"file": ("audio.wav", wav_bytes(window), "audio/wav")}, timeout=600)
        reply.raise_for_status()
        requests_made += 1
        whisper_seconds += time.monotonic() - began
        segments = [(start + a, start + b, t) for a, b, t in parse_srt(reply.content.decode("utf-8", "replace")) if t]
        if final:
            keep, start = segments, total
        elif len(segments) >= 2:
            keep, start = segments[:-1], segments[-1][0]
        elif len(segments) == 1:
            keep, start = segments, max(segments[0][1], start + 0.5)
        else:
            keep, start = [], max(end - NO_SPEECH_OVERLAP_SECONDS, start + 0.5)
        for a, b, text in keep:
            log.write(text, start=a, end=b)
            said = (said + " " + text)[-1000:]
    log.close()
    write_meta(args.run_dir, contestant="trusted", audio=str(AUDIO), window_seconds=WINDOW_SECONDS, vad_speech_pad_ms=VAD_SPEECH_PAD_MS,
               prompt_chars=PROMPT_CHARS, whisper_requests=requests_made, whisper_seconds=round(whisper_seconds, 1))


if __name__ == "__main__":
    main()
