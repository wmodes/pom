#!/usr/bin/env python3
"""Contestant 4, RealtimeSTT (faster-whisper underneath): one whole utterance at a time, as its voice detectors find them.

WebRTC and Silero voice detectors find where speech starts and ends; 0.6 s of quiet ends an utterance
(`post_speech_silence_duration`) and 1 s of sound before speech is kept (`pre_recording_buffer_duration`); both are its own
defaults. Each utterance is transcribed once, whole: no re-reading. Settings changed from its defaults, all for the bake-off's
fair conditions: the CPU (its default is CUDA) with int8, base.en, English, no microphone (the slice is fed at real speed with
`feed_audio`), and no spinner or log file. Its optional second "real-time preview" model stays off. Each utterance is one event.

    contestant_realtimestt.py RUN_DIR
"""
import argparse
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import AUDIO, SAMPLE_BYTES, SAMPLE_RATE, EventLog, play, read_pcm, write_meta  # noqa: E402

SETTINGS = {"model": "base.en", "language": "en", "device": "cpu", "compute_type": "int8", "use_microphone": False, "spinner": False,
            "enable_realtime_transcription": False, "post_speech_silence_duration": 0.6, "pre_recording_buffer_duration": 1.0,
            "no_log_file": True}
QUIET_TAIL_SECONDS = 3.0
QUIET_WAIT_SECONDS = 60                                     # after the audio, give up once nothing has come for this long
TAIL_SECONDS = 300


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("run_dir", type=Path)
    args = parser.parse_args()
    from RealtimeSTT import AudioToTextRecorder

    write_meta(args.run_dir, contestant="realtimestt", audio=str(AUDIO), settings=SETTINGS)
    pcm = read_pcm()
    recorder = AudioToTextRecorder(**SETTINGS)
    log = EventLog(args.run_dir)
    last_text, stopping = [0.0], threading.Event()

    def listen():
        while not stopping.is_set():
            text = recorder.text()
            if text:
                log.write(text)
                last_text[0] = log.now()

    log.start()
    threading.Thread(target=listen, daemon=True).start()
    play(pcm, lambda chunk: recorder.feed_audio(chunk, SAMPLE_RATE), log)
    end_of_audio = len(pcm) / SAMPLE_BYTES / SAMPLE_RATE
    quiet = bytes(int(0.1 * SAMPLE_RATE) * SAMPLE_BYTES)
    for _ in range(int(QUIET_TAIL_SECONDS / 0.1)):        # a little quiet at real speed, so its detector ends the last utterance
        recorder.feed_audio(quiet, SAMPLE_RATE)
        time.sleep(0.1)
    while log.now() < end_of_audio + TAIL_SECONDS and (log.now() - max(last_text[0], end_of_audio)) < QUIET_WAIT_SECONDS:
        time.sleep(0.5)                                     # wait for the last utterances to be transcribed
    stopping.set()
    log.close()
    recorder.shutdown()


if __name__ == "__main__":
    main()
