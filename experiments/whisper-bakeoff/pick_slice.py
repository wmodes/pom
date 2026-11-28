#!/usr/bin/env python3
"""Picks a bakeoff slice: the stretch of whole minutes, `--minutes` long, with the most words, or the most sentence ends, in a
whole-recording reference.

Reads the reference (whisper-cli -ojf output: tokens with DTW times) with score.py's own reading of words and sentence ends (a word
ending in . ? or !), counts them by the minute each word starts in, and slides a window of whole minutes along the recording, ending
no later than the last whole minute (the last word's end). Prints
counts only, never the words. November 11's slice was picked `--by sentences`: its densest minutes by words had almost no punctuation.

    pick_slice.py REFERENCE.json [--minutes 15] [--by words|sentences]
"""
import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from score import reference_words  # noqa: E402


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("reference", type=Path)
    parser.add_argument("--minutes", type=int, default=15)
    parser.add_argument("--by", choices=["words", "sentences"], default="words")
    args = parser.parse_args()
    ref = reference_words(float("inf"), args.reference)
    minutes = int(max(start for _, start, *_ in ref) // 60) + 1
    words, sentences = [0] * minutes, [0] * minutes
    for _, start, _, ends_sentence, _ in ref:
        words[int(start // 60)] += 1
        sentences[int(start // 60)] += ends_sentence
    counts = sentences if args.by == "sentences" else words
    whole_minutes = int(max(end for _, _, end, *_ in ref) // 60)     # a window must end inside the recording
    best, first = max((sum(counts[m:m + args.minutes]), m) for m in range(whole_minutes - args.minutes + 1))
    last = first + args.minutes
    print(f"reference: {len(ref)} words, {sum(sentences)} sentence ends, over {minutes} minutes")
    print(f"most {args.by} in {args.minutes} minutes: minutes {first} to {last} ({first * 60} s to {last * 60} s): "
          f"{sum(words[first:last])} words, {sum(sentences[first:last])} sentence ends")


if __name__ == "__main__":
    main()
