#!/usr/bin/env python3
"""Contestant 2, whisper.cpp done well: whisper_streaming's policy (LocalAgreement-2) on our whisper-server.

The policy and its code are ÚFAL's whisper_streaming (https://github.com/ufal/whisper_streaming, whisper_online.py, MIT licence,
Copyright (c) 2023 ÚFAL; Macháček, Dabre and Bojar, "Turning Whisper into Real-Time Transcription System", 2023). HypothesisBuffer
and the loop of OnlineASRProcessor are ported as they are; what is ours is only the engine underneath (a whisper-server instead of
faster-whisper) and the trimming rule that engine allows:

  * Passes run back to back: each takes whatever audio arrived during the last one (at least `--min-chunk` seconds, 1 by default).
  * Each pass re-reads the whole unconfirmed buffer, with the last 200 characters of confirmed text that left it as the prompt.
  * A word is final when two passes in a row agree on it (the longest common prefix of the last two hypotheses).
  * The buffer is trimmed only inside confirmed text: past 15 s, at the end of the second-to-last confirmed sentence (their
    "sentence" option). whisper.cpp gives word timing only by splitting segments into single words (max_len 1), so segment ends
    are not available and their "segment" option cannot be used; their 30 s safety trim is kept, at the last confirmed word.
  * Whisper's own voice detector pads speech by 400 ms (faster-whisper's default), not whisper.cpp's 30 ms.

Contestant 9 is the same with `--vad off`: whisper's voice detector off for every request, as whisper_streaming runs by
default. The one question it answers: did the detector, trimming each re-sent buffer a little differently, keep passes
from agreeing?

    contestant_agreement.py RUN_DIR --whisper-url http://127.0.0.1:8210 [--vad on|off]
"""
import argparse
import re
import sys
import threading
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import AUDIO, SAMPLE_BYTES, SAMPLE_RATE, EventLog, parse_srt, play, read_pcm, wav_bytes, write_meta  # noqa: E402

VAD_SPEECH_PAD_MS = 400
TRIM_SECONDS = 15
SAFETY_TRIM_SECONDS = 30
_SENTENCE_END = re.compile(r"[.?!][\"')\]]*$")


class WhisperServerASR:
    """Asks a whisper-server for words with their times: [(start, end, word)], relative to the audio sent."""
    sep = " "

    def __init__(self, url: str, vad: bool = True):
        self.url = url.rstrip("/") + "/inference"
        self.vad = vad
        self.requests = 0
        self.seconds = 0.0

    def transcribe(self, pcm: bytes, init_prompt: str = ""):
        fields = {"response_format": "srt", "max_len": "1", "split_on_word": "true", "prompt": init_prompt, "vad": "true" if self.vad else "false",
                  "vad_speech_pad_ms": str(VAD_SPEECH_PAD_MS), "temperature": "0.0"}     # every field every time (the server keeps them)
        started = time.monotonic()
        reply = requests.post(self.url, data=fields, files={"file": ("audio.wav", wav_bytes(pcm), "audio/wav")}, timeout=600)
        reply.raise_for_status()
        self.requests += 1
        self.seconds += time.monotonic() - started
        return [(a, b, w) for a, b, w in parse_srt(reply.content.decode("utf-8", "replace")) if w]


# --- Ported from ÚFAL whisper_streaming (whisper_online.py), MIT licence --------------------------------------------------------

class HypothesisBuffer:
    def __init__(self):
        self.commited_in_buffer = []
        self.buffer = []
        self.new = []
        self.last_commited_time = 0
        self.last_commited_word = None

    def insert(self, new, offset):
        # compare self.commited_in_buffer and new. It inserts only the words in new that extend the commited_in_buffer,
        # it means they are roughly behind last_commited_time and new in content; the new tail is added to self.new
        new = [(a + offset, b + offset, t) for a, b, t in new]
        self.new = [(a, b, t) for a, b, t in new if a > self.last_commited_time - 0.1]
        if len(self.new) >= 1:
            a, b, t = self.new[0]
            if abs(a - self.last_commited_time) < 1:
                if self.commited_in_buffer:
                    # search for 1, 2, ..., 5 consecutive words (n-grams) that are identical in commited and new; if so, drop them
                    cn = len(self.commited_in_buffer)
                    nn = len(self.new)
                    for i in range(1, min(min(cn, nn), 5) + 1):
                        c = " ".join([self.commited_in_buffer[-j][2] for j in range(1, i + 1)][::-1])
                        tail = " ".join(self.new[j - 1][2] for j in range(1, i + 1))
                        if c == tail:
                            for j in range(i):
                                self.new.pop(0)
                            break

    def flush(self):
        # returns commited chunk = the longest common prefix of 2 last inserts
        commit = []
        while self.new:
            na, nb, nt = self.new[0]
            if len(self.buffer) == 0:
                break
            if nt == self.buffer[0][2]:
                commit.append((na, nb, nt))
                self.last_commited_word = nt
                self.last_commited_time = nb
                self.buffer.pop(0)
                self.new.pop(0)
            else:
                break
        self.buffer = self.new
        self.new = []
        self.commited_in_buffer.extend(commit)
        return commit

    def pop_commited(self, time_):
        while self.commited_in_buffer and self.commited_in_buffer[0][1] <= time_:
            self.commited_in_buffer.pop(0)

    def complete(self):
        return self.buffer


class OnlineASRProcessor:
    def __init__(self, asr):
        self.asr = asr
        self.audio_buffer = b""
        self.transcript_buffer = HypothesisBuffer()
        self.buffer_time_offset = 0.0
        self.commited = []

    def insert_audio_chunk(self, pcm: bytes):
        self.audio_buffer += pcm

    def seconds(self) -> float:
        return len(self.audio_buffer) / SAMPLE_BYTES / SAMPLE_RATE

    def prompt(self):
        """A 200-character suffix of commited text that is inside of the scrolled away part of the audio buffer."""
        k = max(0, len(self.commited) - 1)
        while k > 0 and self.commited[k - 1][1] > self.buffer_time_offset:
            k -= 1
        p = [t for _, _, t in self.commited[:k]]
        prompt, length = [], 0
        while p and length < 200:
            x = p.pop(-1)
            length += len(x) + 1
            prompt.append(x)
        return self.asr.sep.join(prompt[::-1])

    def process_iter(self):
        """Runs on the current audio buffer; returns the newly confirmed words [(start, end, word)]."""
        tsw = self.asr.transcribe(self.audio_buffer, init_prompt=self.prompt())
        self.transcript_buffer.insert(tsw, self.buffer_time_offset)
        o = self.transcript_buffer.flush()
        self.commited.extend(o)
        if o and self.seconds() > TRIM_SECONDS:            # their "sentence" trimming
            self.chunk_completed_sentence()
        if self.seconds() > SAFETY_TRIM_SECONDS and self.commited:      # their 30 s rule, at the last confirmed word (no segments here)
            self.chunk_at(self.commited[-1][1])
        return o

    def chunk_completed_sentence(self):
        sents = self.words_to_sentences(self.commited)
        if len(sents) < 2:
            return
        self.chunk_at(sents[-2][1])                        # continue at the end of the second-to-last confirmed sentence

    def words_to_sentences(self, words):
        """[(start, end, sentence)] from confirmed words, split where a word ends like a sentence (whisper_streaming uses a tokenizer)."""
        out, begin, text = [], None, []
        for a, b, w in words:
            begin = a if begin is None else begin
            text.append(w)
            if _SENTENCE_END.search(w):
                out.append((begin, b, " ".join(text)))
                begin, text = None, []
        return out

    def chunk_at(self, time_):
        """Trims the hypothesis and the audio buffer at `time_`."""
        if time_ <= self.buffer_time_offset:
            return
        self.transcript_buffer.pop_commited(time_)
        cut = int((time_ - self.buffer_time_offset) * SAMPLE_RATE) * SAMPLE_BYTES
        self.audio_buffer = self.audio_buffer[cut:]
        self.buffer_time_offset = time_

    def finish(self):
        """The incomplete text when the whole processing ends."""
        return self.transcript_buffer.complete()

# --- end of the ported code -------------------------------------------------------------------------------------------------------


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("--whisper-url", required=True)
    parser.add_argument("--min-chunk", type=float, default=1.0, help="the least new audio, in seconds, before a pass (theirs: 1.0)")
    parser.add_argument("--vad", choices=["on", "off"], default="on", help="whisper's voice detector for every request (off: contestant 9)")
    args = parser.parse_args()
    name = "agreement" if args.vad == "on" else "novad"
    settings = dict(contestant=name, audio=str(AUDIO), min_chunk_seconds=args.min_chunk, vad=args.vad,
                    vad_speech_pad_ms=VAD_SPEECH_PAD_MS if args.vad == "on" else None,
                    trim_seconds=TRIM_SECONDS, safety_trim_seconds=SAFETY_TRIM_SECONDS)
    write_meta(args.run_dir, **settings)

    pcm = read_pcm()
    arrived, lock, done = bytearray(), threading.Lock(), threading.Event()

    def send(chunk):
        with lock:
            arrived.extend(chunk)

    log = EventLog(args.run_dir)
    asr = WhisperServerASR(args.whisper_url, vad=args.vad == "on")
    online = OnlineASRProcessor(asr)
    log.start()
    player = threading.Thread(target=lambda: (play(pcm, send, log), done.set()), daemon=True)
    player.start()
    while True:                                            # back to back: each pass takes what arrived during the last
        with lock:
            have = len(arrived) / SAMPLE_BYTES / SAMPLE_RATE
        if have < args.min_chunk and not done.is_set():
            time.sleep(0.05)
            continue
        with lock:
            chunk, arrived[:] = bytes(arrived), b""
        if not chunk and done.is_set():
            break
        online.insert_audio_chunk(chunk)
        for a, b, w in online.process_iter():
            log.write(w, start=a, end=b)
    for a, b, w in online.finish():
        log.write(w, start=a, end=b)
    log.close()
    write_meta(args.run_dir, **settings, whisper_requests=asr.requests, whisper_seconds=round(asr.seconds, 1))


if __name__ == "__main__":
    main()
