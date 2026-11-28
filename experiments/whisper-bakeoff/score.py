#!/usr/bin/env python3
"""Scores the whisper bake-off: each contestant's latest run against the reference. Runs in the score venv (jiwer). Prints numbers
only, never the room's words, and writes them to data/bakeoffs/whisper/results.json.

    score.py [--smoke]          the latest full runs (--smoke: the latest 60 s smoke runs)

The reference is whisper large-v3-turbo reading the whole slice at once (data/bakeoffs/whisper/reference/), with a time for every
word. Words are compared after a light normalization (lower case, punctuation removed, apostrophes kept), the same for all.
  * Accuracy: word error rate = (substitutions + deletions + insertions) / reference words, from jiwer's alignment.
  * Beginnings: of the first three words after each pause of at least 0.5 s in the reference (the start of an utterance), the share
    the contestant lost (deleted), against its loss rate over all words. A higher share at the starts is the "cut off at the
    beginning" problem. (Pauses, not sentences: the reference of this live room has almost no full stops.)
  * Delay: for each word the contestant got right, the time it was written minus when the reference says it was said (its end).
  * Backlog: the median delay over each minute of the audio; one that keeps rising means it cannot keep up. And how long after the
    audio ended the contestant's last words came.
  * Memory and CPU: from resources.json (the engine's peak; CPU seconds per second of audio). Over budget: an engine peak above
    twice whisper-server's (contestant 1's engine), since whisper-server is known to fit on the Pi.
"""
import argparse
import json
import re
import statistics
import sys
from pathlib import Path

import jiwer

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BAKEOFF, ROOT  # noqa: E402

CONTESTANTS = ["ours", "agreement", "whisperlive", "realtimestt", "trusted", "padded", "backtoback", "novad"]
NAMES = {"ours": "1 ours, as it is", "agreement": "2 whisper.cpp, done well", "whisperlive": "3 WhisperLive",
         "realtimestt": "4 RealtimeSTT", "trusted": "5 whisper.cpp, trusted", "padded": "6 ours + padding",
         "backtoback": "7 ours + back to back", "novad": "9 done well, detector off"}
REFERENCE = BAKEOFF / "reference" / "oct26-min61-76-dtw-mc0.json"     # large-v3-turbo, -dtw large.v3.turbo -nfa -mc 0: a time for each token
SENTENCE_END = re.compile(r"[.?!]$")                                    # whisper's own punctuation ends a sentence
BEGINNING_WORDS = 3
PAUSE_SECONDS = 0.5                                        # quiet before a word that makes it the start of an utterance


def normal(word: str) -> str:
    return re.sub(r"[^a-z0-9']", "", word.lower().replace("’", "'")).strip("'")


def reference_words(limit_seconds: float, reference: Path = None):
    """[(word, start, end, ends_sentence, begins_utterance)] from a reference's tokens (phase 1's, unless given), up to `limit_seconds` of audio."""
    data = json.loads((reference or REFERENCE).read_text(encoding="utf-8"))
    words = []                                             # [raw text, start, end]
    for segment in data["transcription"]:
        for token in segment["tokens"]:
            text = token["text"]
            if text.startswith("[_") or not text.strip():
                continue
            start = end = token["t_dtw"] / 100                # the token's aligned time, in centiseconds (the offsets leave no gaps)
            if text.startswith(" ") or not words:
                words.append([text.strip(), start, end])
            else:
                words[-1][0] += text
                words[-1][2] = end
    out, previous_end = [], None
    for raw, start, end in words:
        if start > limit_seconds:
            break
        word = normal(raw)
        if word:
            out.append((word, start, end, bool(SENTENCE_END.search(raw)), previous_end is None or start - previous_end >= PAUSE_SECONDS))
            previous_end = end
    return out


def hypothesis_words(run: Path):
    """[(word, time written)] in the order of the audio."""
    events = [json.loads(line) for line in (run / "events.jsonl").read_text(encoding="utf-8").splitlines() if line.strip()]
    if events and all(e.get("start") is not None for e in events):
        events.sort(key=lambda e: e["start"])
    return [(normal(w), e["t"]) for e in events for w in e["text"].split() if normal(w)]


def latest(contestant: str, smoke: bool):
    runs = sorted(BAKEOFF.glob(f"runs/{contestant}-*"), key=lambda p: p.name)
    runs = [r for r in runs if (r / "meta.json").exists() and ("smoke" in json.loads((r / "meta.json").read_text())["audio"]) == smoke
            and (r / "events.jsonl").exists() and (r / "resources.json").exists()]
    return runs[-1] if runs else None


def sentence_timing(ref, written_at):
    """Per sentence of the reference (whisper's own, ended by . ? or !): when the contestant had written all of it that it
    got right, minus when the sentence ended in the recording. Returns ([delay per sentence], sentences it got none of)."""
    delays, missed, first = [], 0, 0
    for i, (_, _, end, ends_sentence, _) in enumerate(ref):
        if ends_sentence or i == len(ref) - 1:
            got = [written_at[j] for j in range(first, i + 1) if j in written_at]
            if got:
                delays.append(max(got) - end)
            else:
                missed += 1
            first = i + 1
    return delays, missed


def score(run: Path, audio_seconds: float):
    ref = reference_words(audio_seconds)
    hyp = hypothesis_words(run)
    out = jiwer.process_words(" ".join(w for w, *_ in ref), " ".join(w for w, _ in hyp) or "empty")
    delays, deleted, written_at = [], set(), {}            # written_at: reference word index -> when the contestant wrote it
    for chunk in out.alignments[0]:
        if chunk.type == "equal":
            for k in range(chunk.ref_end_idx - chunk.ref_start_idx):
                written_at[chunk.ref_start_idx + k] = hyp[chunk.hyp_start_idx + k][1]
                delays.append((ref[chunk.ref_start_idx + k][2], hyp[chunk.hyp_start_idx + k][1] - ref[chunk.ref_start_idx + k][2]))
        elif chunk.type == "delete":
            deleted.update(range(chunk.ref_start_idx, chunk.ref_end_idx))
    sentence_delays, missed_sentences = sentence_timing(ref, written_at)
    starts = [i for i, (*_, begins) in enumerate(ref) if begins]
    beginnings = [i for s in starts for i in range(s, min(s + BEGINNING_WORDS, len(ref)))]
    by_minute = {}
    for said, delay in delays:
        by_minute.setdefault(int(said // 60), []).append(delay)
    resources = json.loads((run / "resources.json").read_text(encoding="utf-8"))
    last = max((t for _, t in hyp), default=0.0)
    values = [d for _, d in delays]
    return {
        "run": run.name, "reference_words": len(ref), "words_written": len(hyp),
        "wer": round(out.wer, 3), "substitutions": out.substitutions, "deletions": out.deletions, "insertions": out.insertions,
        "lost_overall": round(len(deleted) / len(ref), 3), "lost_at_beginnings": round(sum(i in deleted for i in beginnings) / max(1, len(beginnings)), 3),
        "sentences": len(sentence_delays) + missed_sentences, "missed_sentences": missed_sentences,
        "sentence_delay_mean_s": round(statistics.mean(sentence_delays), 1) if sentence_delays else None,
        "sentence_delay_median_s": round(statistics.median(sentence_delays), 1) if sentence_delays else None,
        "delay_median_s": round(statistics.median(values), 1) if values else None,
        "delay_p90_s": round(statistics.quantiles(values, n=10)[-1], 1) if len(values) > 10 else None,
        "delay_max_s": round(max(values), 1) if values else None,
        "delay_by_minute_s": [round(statistics.median(by_minute[m]), 1) if m in by_minute else None for m in range(int(audio_seconds // 60) + 1)],
        "last_words_after_audio_s": round(last - audio_seconds, 1),
        "engine_peak_mb": resources["peak_mb"]["engine"], "cpu_seconds_per_audio_second": round(sum(resources["cpu_seconds"].values()) / audio_seconds, 2),
        "stopped_at_limit": resources.get("stopped_at_limit", False),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    import wave
    results = {}
    for contestant in CONTESTANTS:
        run = latest(contestant, args.smoke)
        if run is None:
            print(f"{NAMES[contestant]}: no run")
            continue
        audio = ROOT / json.loads((run / "meta.json").read_text())["audio"]       # an absolute path stays as it is
        with wave.open(str(audio), "rb") as w:
            audio_seconds = w.getnframes() / w.getframerate()
        results[contestant] = score(run, audio_seconds)
    budget = 2 * results["ours"]["engine_peak_mb"] if "ours" in results else None
    print(f"{'contestant':28} {'WER':>5} {'lost':>5} {'lost@start':>10} {'delay med':>9} {'p90':>6} {'max':>6} {'tail':>6} {'peak MB':>8} {'CPU/s':>6}")
    for contestant, r in results.items():
        r["over_memory_budget"] = budget is not None and r["engine_peak_mb"] > budget
        flag = " OVER" if r["over_memory_budget"] else ""
        print(f"{NAMES[contestant]:28} {r['wer']:5.1%} {r['lost_overall']:5.1%} {r['lost_at_beginnings']:10.1%} {r['delay_median_s'] or 0:9.1f} "
              f"{r['delay_p90_s'] or 0:6.1f} {r['delay_max_s'] or 0:6.1f} {r['last_words_after_audio_s']:6.1f} {r['engine_peak_mb']:8.0f}{flag} "
              f"{r['cpu_seconds_per_audio_second']:6.2f}")
    print("\nsentence delay: from the end of each sentence in the recording to when the contestant had written it (s)")
    print(f"  {'contestant':28} {'mean':>6} {'median':>6} {'sentences':>9} {'missed':>6}")
    for contestant, r in results.items():
        print(f"  {NAMES[contestant]:28} {r['sentence_delay_mean_s'] or 0:6.1f} {r['sentence_delay_median_s'] or 0:6.1f} "
              f"{r['sentences']:9} {r['missed_sentences']:6}")
    print("\nmedian delay by minute of audio (s):")
    for contestant, r in results.items():
        print(f"  {NAMES[contestant]:28} " + " ".join("  -" if d is None else f"{d:3.0f}" for d in r["delay_by_minute_s"]))
    if budget:
        print(f"\nmemory budget: twice whisper-server's peak here, {budget:.0f} MB")
    (BAKEOFF / ("results-smoke.json" if args.smoke else "results.json")).write_text(json.dumps(results, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
