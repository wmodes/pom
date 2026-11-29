#!/usr/bin/env python3
"""Scores Whisper Bakeoff phase 2: the twelve measures of documentation/testing/Whisper Bakeoff.md, for each slice and each run.

Runs in the score venv (jiwer). Reads the latest folder of each run under data/bakeoffs/whisper/wb2/<slice>/ and scores it against
that slice's reference, with phase 1's own reading of words and sentences (score.py). Prints tables, numbers only, never the room's
words, and writes data/bakeoffs/whisper/wb2/results.json.

    score_wb2.py [--smoke]          the full runs (--smoke: the latest 60 s smoke runs, scored against the first 60 s)

Definitions, the same for every run:
  * Sentences transcribed: reference sentences (ended by whisper's . ? or !) with at least one word matched.
  * Lost, invented and wrong words: jiwer's deletions, insertions and substitutions, after phase 1's light normalization.
  * Lost starts: of the first three words after each pause of at least 0.5 s in the reference, the share lost.
  * Sentence delay: when the run had written the last matched word of a sentence, minus when the sentence ended in the recording;
    per minute: the median over the sentences that ended in that minute.
  * CPU: the whisper-server's and the contestant's CPU seconds, over the seconds of audio.
"""
import argparse
import json
import re
import statistics
import sys
from pathlib import Path

import jiwer

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BAKEOFF  # noqa: E402
from score import BEGINNING_WORDS, hypothesis_words, reference_words, sentence_timing  # noqa: E402

WB2 = BAKEOFF / "wb2"
REFERENCES = {"oct26-min61-76": BAKEOFF / "reference" / "oct26-min61-76-dtw-mc0.json",
              "nov11-min64-79": BAKEOFF / "reference" / "nov11-min64-79-dtw-mc0.json"}
RUN_NAMES = {0: "control", 1: "padding 400 ms", 2: "context", 3: "cadence 10 s", 4: "cadence 15 s", 5: "cadence 30 s",
             6: "fixed 5 s window", 7: "hold-back 2 s", 8: "repeat skip on", 9: "quiet-round pass on", 10: "room-tone split off",
             11: "padding + hold-back + cadence 10 s"}


def latest_runs(slice_name: str, smoke: bool):
    """{label: folder} for a slice: each run's latest complete folder, except the control (run 0), every one of whose runs is kept, the
    first as "0" and each repeat as "0 again" (and so on), so a replicate can be set beside the original."""
    by_run = {}
    for folder in sorted((WB2 / slice_name).glob("run*-*")):                   # names sort by run, then by time
        meta, resources = folder / "meta.json", folder / "resources.json"
        if not (meta.exists() and resources.exists() and (folder / "events.jsonl").exists()):
            continue
        if ("smoke" in json.loads(meta.read_text())["audio"]) != smoke:
            continue
        by_run.setdefault(int(re.match(r"run(\d+)-", folder.name).group(1)), []).append(folder)
    found = {}
    for n, folders in sorted(by_run.items()):
        if n == 0:
            for k, folder in enumerate(folders):
                found["0" + " again" * k] = folder
        else:
            found[str(n)] = folders[-1]
    return found


def sentence_delays_by_minute(ref, written_at, audio_seconds):
    """The median sentence delay over the sentences that ended in each minute of the audio (None for a minute with none)."""
    by_minute, first = {}, 0
    for i, (_, _, end, ends_sentence, _) in enumerate(ref):
        if ends_sentence or i == len(ref) - 1:
            got = [written_at[j] for j in range(first, i + 1) if j in written_at]
            if got:
                by_minute.setdefault(int(end // 60), []).append(max(got) - end)
            first = i + 1
    return [round(statistics.median(by_minute[m]), 1) if m in by_minute else None for m in range(int(audio_seconds // 60) + 1)]


def score(run: Path, reference: Path):
    meta = json.loads((run / "meta.json").read_text(encoding="utf-8"))
    resources = json.loads((run / "resources.json").read_text(encoding="utf-8"))
    audio_seconds = meta["audio_seconds"]                 # recorded on the machine that ran it; its audio path is that machine's
    ref = reference_words(audio_seconds, reference)
    hyp = hypothesis_words(run)
    out = jiwer.process_words(" ".join(w for w, *_ in ref), " ".join(w for w, _ in hyp) or "empty")
    written_at, deleted = {}, set()
    for chunk in out.alignments[0]:
        if chunk.type == "equal":
            for k in range(chunk.ref_end_idx - chunk.ref_start_idx):
                written_at[chunk.ref_start_idx + k] = hyp[chunk.hyp_start_idx + k][1]
        elif chunk.type == "delete":
            deleted.update(range(chunk.ref_start_idx, chunk.ref_end_idx))
    delays, missed = sentence_timing(ref, written_at)
    starts = [i for i, (*_, begins) in enumerate(ref) if begins]
    beginnings = [i for s in starts for i in range(s, min(s + BEGINNING_WORDS, len(ref)))]
    throttle = resources.get("throttle", {})
    drops = meta.get("drops", [])
    return {
        "run": run.name, "reference_words": len(ref), "reference_sentences": len(delays) + missed,
        "words_transcribed": len(hyp), "sentences_transcribed": len(delays),
        "lost_words": out.deletions, "lost_words_share": round(out.deletions / len(ref), 3),
        "lost_starts_share": round(sum(i in deleted for i in beginnings) / max(1, len(beginnings)), 3),
        "invented_words": out.insertions, "wrong_words": out.substitutions,
        "sentence_delay_median_s": round(statistics.median(delays), 1) if delays else None,
        "sentence_delay_by_minute_s": sentence_delays_by_minute(ref, written_at, audio_seconds),
        "cpu_seconds_per_audio_second": round(sum(resources["cpu_seconds"].values()) / audio_seconds, 2),
        "whisper_requests": meta["whisper_requests"], "whisper_seconds": meta["whisper_seconds"],
        "seconds_of_audio_lost": meta["seconds_lost"],
        "audio_lost_from_to_s": [drops[0]["t"], drops[-1]["t"]] if drops else None,
        "forced_cut_offs": meta["forced_cut_offs"], "guard_fired": meta["guard_fired"],
        "throttled": throttle.get("throttled"), "max_temp_c": throttle.get("max_temp_c"),
        "under_voltage": throttle.get("under_voltage"), "stopped_at_limit": resources.get("stopped_at_limit", False),
    }


def table(slice_name: str, results: dict) -> None:
    print(f"\n### {slice_name}\n")
    print("| Run | | Words | Sentences | Lost | Lost starts | Invented | Wrong | Sentence delay (median s) | CPU-s / audio-s | Requests "
          "| Audio lost (s) | Forced cut-offs | Throttled |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|---|---|")
    for label, r in results.items():
        n = int(label.split()[0])
        cut_offs = r["forced_cut_offs"] if r["guard_fired"] is None else f"{r['forced_cut_offs']} (guard {r['guard_fired']})"
        print(f"| {label} | {RUN_NAMES[n]} | {r['words_transcribed']} | {r['sentences_transcribed']} of {r['reference_sentences']} "
              f"| {r['lost_words']} ({r['lost_words_share']:.1%}) | {r['lost_starts_share']:.1%} | {r['invented_words']} | {r['wrong_words']} "
              f"| {r['sentence_delay_median_s']} | {r['cpu_seconds_per_audio_second']} | {r['whisper_requests']} | {r['seconds_of_audio_lost']} "
              f"| {cut_offs} | {'yes' if r['throttled'] else 'no' if r['throttled'] is not None else '?'} |")
    print(f"\nSentence delay by minute of audio (median s), {slice_name}:\n")
    for label, r in results.items():
        print(f"- {label} {RUN_NAMES[int(label.split()[0])]}: " + " ".join("-" if d is None else f"{d:.0f}" for d in r["sentence_delay_by_minute_s"]))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--smoke", action="store_true")
    args = parser.parse_args()
    everything = {}
    for slice_name, reference in REFERENCES.items():
        runs = latest_runs(slice_name, args.smoke)
        if not runs:
            print(f"{slice_name}: no runs")
            continue
        everything[slice_name] = {label: score(folder, reference) for label, folder in runs.items()}
        table(slice_name, everything[slice_name])
    (WB2 / ("results-smoke.json" if args.smoke else "results.json")).write_text(json.dumps(everything, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
