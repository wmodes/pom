#!/usr/bin/env python3
"""Contestant 3, WhisperLive (Collabora, faster-whisper backend), as its authors run it, with its defaults.

Two parts in WhisperLive's own venv:
    contestant_whisperlive.py serve --port 9090             the server: faster-whisper base.en, CPU, int8 (its CPU default), one model
    contestant_whisperlive.py RUN_DIR --port 9090           the client: the slice at real speed over its websocket

Its policy (whisper_live/backend/base.py): it re-transcribes from the last confirmed point to now, over and over; every segment
but the last is final, and the last becomes final once it comes back the same `same_output_threshold` (10) times. Silero VAD skips
silence. A segment is recorded the first time it arrives marked `completed`. The client speaks WhisperLive's protocol as its own
client.py does (a JSON handshake, SERVER_READY, float32 frames, END_OF_AUDIO); it is written here only to pace the audio at real
speed and time each segment. The server's connection limit is raised from 600 s, since the slice is 900 s.
"""
import argparse
import json
import sys
import threading
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import AUDIO, SAMPLE_BYTES, EventLog, play, read_pcm, write_meta  # noqa: E402

OPTIONS = {"language": "en", "task": "transcribe", "model": "base.en", "use_vad": True, "send_last_n_segments": 10, "no_speech_thresh": 0.45,
           "clip_audio": False, "same_output_threshold": 10}       # client.py's defaults
TAIL_SECONDS = 60


def serve(port: int) -> None:
    from whisper_live.server import TranscriptionServer
    TranscriptionServer().run("127.0.0.1", port=port, backend="faster_whisper", single_model=True, max_connection_time=7200)


def client(run_dir: Path, port: int) -> None:
    import numpy as np
    import websocket

    write_meta(run_dir, contestant="whisperlive", audio=str(AUDIO), options=OPTIONS)
    pcm = read_pcm()
    log = EventLog(run_dir)
    ready, last_message = threading.Event(), [time.monotonic()]
    seen = set()

    def on_message(ws, message):
        last_message[0] = time.monotonic()
        data = json.loads(message)
        if data.get("message") == "SERVER_READY":
            ready.set()
            return
        for segment in data.get("segments", []):
            key = (segment.get("start"), segment.get("end"), segment.get("text"))
            if segment.get("completed") and key not in seen:
                seen.add(key)
                log.write(segment["text"], start=float(segment["start"]), end=float(segment["end"]))

    uid = str(uuid.uuid4())
    ws = websocket.WebSocketApp(f"ws://127.0.0.1:{port}", on_message=on_message,
                                on_open=lambda w: w.send(json.dumps({"uid": uid, **OPTIONS})))
    threading.Thread(target=ws.run_forever, daemon=True).start()
    if not ready.wait(300):
        sys.exit("WhisperLive did not say SERVER_READY")
    log.start()
    play(pcm, lambda chunk: ws.send((np.frombuffer(chunk, dtype=np.int16).astype(np.float32) / 32768.0).tobytes(),
                                    opcode=websocket.ABNF.OPCODE_BINARY), log)
    ws.send(b"END_OF_AUDIO", opcode=websocket.ABNF.OPCODE_BINARY)
    while time.monotonic() - last_message[0] < 10 and log.now() < len(pcm) / SAMPLE_BYTES / 16000 + TAIL_SECONDS:
        time.sleep(0.5)                                     # wait for the last segments
    ws.close()
    log.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("run_dir", help="the run's folder, or `serve` to run the server")
    parser.add_argument("--port", type=int, default=9090)
    args = parser.parse_args()
    if args.run_dir == "serve":
        serve(args.port)
    else:
        client(Path(args.run_dir), args.port)


if __name__ == "__main__":
    main()
