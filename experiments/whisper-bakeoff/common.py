"""What every contestant in the whisper bake-off shares: the audio played at real speed, and the record of what it wrote and when.

Standard library only, so each contestant's own venv can import it (each contestant has a venv of its own; see README.md).

The record (`events.jsonl` in the run's folder) has one line per piece of text a contestant settled on:
    {"t": seconds since the audio began playing, "text": "...", "start": audio seconds or null, "end": audio seconds or null}
`t` is the wall clock; `start`/`end` are where in the audio the contestant says the words were (some contestants do not say).
The text is the room's speech, so the folder is under data/ (gitignored) and nothing here prints it.
"""
import json
import os
import threading
import time
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BAKEOFF = ROOT / "data" / "bakeoffs" / "whisper"
AUDIO = Path(os.environ.get("BAKEOFF_AUDIO", BAKEOFF / "audio" / "oct26-min61-76.wav"))     # BAKEOFF_AUDIO: a shorter clip, for a smoke test
SAMPLE_RATE = 16000
SAMPLE_BYTES = 2


def read_pcm(path: Path = AUDIO) -> bytes:
    """The recording's samples: 16 kHz, mono, 16-bit."""
    with wave.open(str(path), "rb") as wav:
        assert (wav.getframerate(), wav.getnchannels(), wav.getsampwidth()) == (SAMPLE_RATE, 1, SAMPLE_BYTES), "need 16 kHz mono 16-bit"
        return wav.readframes(wav.getnframes())


class EventLog:
    """Writes what a contestant settled on, with the time since the audio began."""

    def __init__(self, run_dir: Path):
        run_dir.mkdir(parents=True, exist_ok=True)
        self._file = open(run_dir / "events.jsonl", "w", encoding="utf-8")
        self._lock = threading.Lock()
        self.t0 = None

    def start(self) -> None:
        """The moment the audio begins playing."""
        self.t0 = time.monotonic()

    def now(self) -> float:
        return time.monotonic() - self.t0

    def write(self, text: str, start=None, end=None) -> None:
        text = (text or "").strip()
        if not text:
            return
        with self._lock:
            self._file.write(json.dumps({"t": round(self.now(), 3), "text": text, "start": start, "end": end}) + "\n")
            self._file.flush()

    def close(self) -> None:
        self._file.close()


def play(pcm: bytes, send, log: EventLog, chunk_seconds: float = 0.1, speed: float = 1.0) -> None:
    """Hands `send` the audio a chunk at a time, at real speed (each chunk when its time comes, by the wall clock from log.t0)."""
    step = int(chunk_seconds * SAMPLE_RATE) * SAMPLE_BYTES
    for offset in range(0, len(pcm), step):
        due = (offset / SAMPLE_BYTES / SAMPLE_RATE) / speed
        wait = due - log.now()
        if wait > 0:
            time.sleep(wait)
        send(pcm[offset:offset + step])


def write_meta(run_dir: Path, **meta) -> None:
    (run_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")


def parse_srt(text: str):
    """[(start, end, text)] from an SRT reply, in seconds."""
    import re
    entry = re.compile(r"(\d+):(\d\d):(\d\d)[,.](\d\d\d)\s*-->\s*(\d+):(\d\d):(\d\d)[,.](\d\d\d)[^\n]*\n(.*?)(?:\n\s*\n|\Z)", re.DOTALL)
    out = []
    for h1, m1, s1, ms1, h2, m2, s2, ms2, words in entry.findall(text.replace("\r\n", "\n")):
        out.append((int(h1) * 3600 + int(m1) * 60 + int(s1) + int(ms1) / 1000,
                    int(h2) * 3600 + int(m2) * 60 + int(s2) + int(ms2) / 1000, " ".join(words.split())))
    return out


def wav_bytes(pcm: bytes) -> bytes:
    """Samples as the bytes of a WAV file, made in memory."""
    import io
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as out:
        out.setnchannels(1)
        out.setsampwidth(SAMPLE_BYTES)
        out.setframerate(SAMPLE_RATE)
        out.writeframes(pcm)
    return buffer.getvalue()
