# Whisper bake-off

**Status: built and run on the Mac, 2026-11-27. Results below.** Nothing here is part of the Printer.

**Phase 2** (2026-11-28) is designed, run and reported in `documentation/testing/Whisper Bakeoff.md`, which decides everything about
it. Its files here: `wb2.sh` (the driver, on pom1), `contestant_wb2.py` (the control and the switches for each run), `score_wb2.py`
(the twelve measures), `cut_slice.py` (cuts a slice sample for sample, without ffmpeg), `pick_slice.py` (the densest stretch of a
reference); `monitor.py` also samples throttling on a Pi. This file is phase 1's record.

## The question

On pom1 the Printer hears a busy room 3 to 5 minutes late: whisper rounds take 7 to 9 s while one is due every 5 s, so a
backlog builds (measured 2026-11-27 with `listening_to_portent.py` on the October 26 live-room recording). Wes also hears many
sentences cut off at the beginning. Wes's suspicion: our `RollingCutter` does not trust whisper to do what it does best, and
feeds it too cleverly. Research into how others do live transcription with whisper (2026-11-27) found four differences from
the established designs: the next pass runs when the last finishes (not on a fixed clock); a word is final when two passes
agree (not after a fixed hold-back); speech is padded by 0.4 to 1 s (whisper.cpp pads by 30 ms); the newest segment's audio is
never trimmed away. This bake-off plays the same 15 minutes of the live room into five ways of hearing and measures each.

## The contestants

All on whisper's `base.en` (the Printer's model), the CPU only, 4 threads, each in a venv of its own.

| | Contestant | How it feeds whisper | Engine |
|---|---|---|---|
| 1 | **Ours, as it is** (`contestant_ours.py`) | The Printer's own `MicDeck`, `Eavesdropper` and `RollingCutter` from `src/`, unchanged, with `config/pom.toml`: every 5 s of new audio, all of it since the last finished segment; kept once it ends 2 s before the end. The MicDeck's `arecord` is `arecord_from_wav.py`, which plays the slice by the wall clock | whisper-server |
| 2 | **whisper.cpp, done well** (`contestant_agreement.py`) | The research's best practices, as ÚFAL's `whisper_streaming` policy, ported: passes back to back (at least 1 s new); a word final when two passes agree (LocalAgreement-2); trimmed only inside confirmed text; confirmed text as the prompt; voice-detector padding 400 ms | whisper-server |
| 3 | **WhisperLive** (`contestant_whisperlive.py`) | Collabora's server, its defaults: re-reads from the last confirmed point continuously; every segment but the last is final, the last once it comes back the same 10 times; Silero VAD | faster-whisper, int8 |
| 4 | **RealtimeSTT** (`contestant_realtimestt.py`) | WebRTC + Silero voice detection finds whole utterances (0.6 s of quiet ends one; 1 s kept before speech, both its defaults); each read once, whole | faster-whisper, int8 |
| 5 | **whisper.cpp, trusted** (`contestant_trusted.py`) | Whisper's native unit: a whole 30 s window, sent once; every segment but the last taken; the next window starts at that last segment's start; the earlier text as the prompt; voice-detector padding 400 ms | whisper-server |

Contestants 6 to 9 take one practice at a time, so each differs from its base in one thing only (Wes, 2026-11-27):

| | Contestant | The one change | Engine |
|---|---|---|---|
| 6 | **Ours + padding** (`run.sh padded`) | Ours, with whisper's voice detector padding speech by 400 ms (the server's own setting, `-vp 400`) instead of 30 ms | whisper-server |
| 7 | **Ours + back to back** (`run.sh backtoback`) | Ours, with the next round as soon as the last has finished and at least 1 s is new, instead of every 5 s of audio (a small `RollingCutter` subclass in `contestant_ours.py`) | whisper-server |
| 8 | **Ours + agreement** | Ours, with a sentence final when two rounds agree instead of the 2 s hold-back. Not built: it needs a copy of `RollingCutter.cut()` with that one rule swapped, which waits for Wes's go | whisper-server |
| 9 | **Done well, detector off** (`run.sh novad`) | Contestant 2 with whisper's voice detector off for every request, as whisper_streaming runs by default | whisper-server |

## The measures

`score.py` lines each contestant's words up with the reference (jiwer's alignment) after a light normalization (lower case,
punctuation removed):

- **WER**: word error rate, (substitutions + deletions + insertions) / reference words.
- **Lost**: the share of reference words the contestant missed (deletions); **lost at start**: the same for the first three words
  after each pause of at least 0.5 s (the start of an utterance; 388 in the slice). Higher at the starts than overall means
  beginnings are being cut off.
- **Sentence delay**: for each of the reference's sentences (whisper's own, ended by `.`, `?` or `!`), when the contestant
  had written all of it that it got right, minus when the sentence ended in the recording: the mean and the median.
  Sentences it got none of are counted as missed.
- **Delay**: for each word it got right, when it wrote it minus when the reference says it was said: the median, the 90th
  percentile and the largest. **Backlog**: the median delay in each minute of the audio; a delay that keeps rising means it
  cannot keep up. **Tail**: how long after the audio ended its last words came.
- **Memory**: the engine's peak resident memory (the whisper or WhisperLive server, or RealtimeSTT's whole process tree);
  over budget if above twice whisper-server's, since whisper-server is known to fit on pom1 (329 MB there; the Mac's figures
  run higher but rank the same). **CPU/s**: CPU seconds used per second of audio, engine and client together.

**The reference** is whisper `large-v3-turbo` reading the whole slice at once on the Mac's GPU, with a time for each token
(`whisper-cli -ojf -dtw large.v3.turbo -nfa -mc 0`; DTW times need flash attention off). `-mc 0` (no earlier text as
context) is whisper's own remedy for dropping punctuation: without it, the reference had 55 sentence ends in 2,397 words;
with it, 126 in 2,239 words (median sentence 6 words, but one run of 515 words still unpunctuated). It is a model, not a
person: Wes spot-checks it by ear. The slice is minutes 61 to 76 of the October 26 live-room recording (`live-oct26.wav`), its densest 15 minutes by
words per minute (165 against about 140 overall).

## Running it

Everything under `data/bakeoffs/whisper/` is gitignored: the audio, the reference, the models, the venvs and the runs, since
the transcripts are the room's speech. Nothing here prints them.

```
experiments/whisper-bakeoff/run.sh trusted          # one contestant, the 15 minutes at real speed (BAKEOFF_AUDIO=... for a shorter clip)
data/bakeoffs/whisper/envs/score/bin/python experiments/whisper-bakeoff/score.py      # the latest run of each, scored
```

`run.sh` starts the contestant's engine fresh (whisper-server: `-ng -t 4` and pom1's voice-detector flags; WhisperLive's
server with its connection limit raised from 600 s), runs it, and watches its memory and CPU (`monitor.py`, which also stops a
contestant still running 15 minutes after the audio ends). The venvs: `ours` (the Printer's `requirements.txt`), `agreement`
and `trusted` (requests), `whisperlive` (`whisper-live`, `websocket-client`), `realtimestt` (`RealtimeSTT[faster-whisper]`,
`silero-vad`; its PyTorch Silero route stops to ask a question, so the package's ONNX model is used), `score` (jiwer, psutil).

## Credits

Contestant 2's `HypothesisBuffer` and processing loop are ported from ÚFAL's whisper_streaming
(https://github.com/ufal/whisper_streaming, `whisper_online.py`), MIT licence, Copyright (c) 2023 ÚFAL; Macháček, Dabre and
Bojar, "Turning Whisper into Real-Time Transcription System" (2023). WhisperLive (Collabora) and RealtimeSTT (Kolja Beigel)
are used as installed.

## Results

Run 2026-11-27 on the Mac (CPU only, 4 threads), minutes 61 to 76 of the October 26 live room at real speed, 2,239
reference words in 126 sentences. From `score.py` (`data/bakeoffs/whisper/results.json`):

| Contestant | Sentence delay mean | Median | Missed sentences | WER | Lost | Lost at start | Word delay median | Engine peak | CPU/s |
|---|---|---|---|---|---|---|---|---|---|
| 1 Ours, as it is | 9.5 s | 7.0 s | 26 | 28.6% | 12.8% | 11.3% | 8.2 s | 385 MB | 0.66 |
| 2 whisper.cpp, done well | **2.9 s** | **2.2 s** | 27 | 38.3% | 21.8% | 20.5% | 2.9 s | 525 MB | 3.40 |
| 3 WhisperLive | 3.5 s | 2.8 s | **16** | 25.9% | **6.9%** | **7.9%** | 4.3 s | 1,086 MB, over | 3.84 |
| 4 RealtimeSTT | 10.4 s | 6.0 s | 25 | 29.9% | 17.1% | 16.9% | 10.7 s | 1,386 MB, over | **0.16** |
| 5 whisper.cpp, trusted | 15.7 s | 16.0 s | 18 | **25.3%** | 9.5% | 8.3% | 16.6 s | 510 MB | 0.22 |
| 6 Ours + padding | 7.7 s | 6.3 s | 27 | 26.4% | 10.2% | 8.5% | 8.7 s | 382 MB | 0.70 |
| 7 Ours + back to back | 4.1 s | 3.5 s | 26 | 27.7% | 12.2% | 11.9% | 5.4 s | 418 MB | 3.53 |
| 9 Done well, detector off | 4.5 s | 2.7 s | 45 | 57.4% | 46.1% | 47.1% | 3.0 s | 531 MB | 3.39 |

The memory budget is twice ours' engine peak here, 770 MB. Word delay p90 / max / tail (s): ours 16.4 / 30.2 / 3.6,
done well 6.3 / 17.4 / 0.6, WhisperLive 9.0 / 27.0 / −9.6, RealtimeSTT 36.1 / 65.9 / 1.2, trusted 28.1 / 32.7 / 0.7,
ours + padding 20.2 / 28.2 / 3.6, ours + back to back 11.1 / 26.5 / 2.9, done well with the detector off 7.5 / 29.3 / −24.2.
Median word delay in each minute of the audio (s):

| Contestant | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 15 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 1 Ours | 8 | 8 | 7 | 10 | 8 | 10 | 7 | 13 | 8 | 7 | 7 | 7 | 8 | 9 | 15 |
| 2 Done well | 2 | 3 | 4 | 3 | 3 | 2 | 4 | 3 | 4 | 2 | 4 | 3 | 4 | 3 | 3 |
| 3 WhisperLive | 5 | 4 | 4 | 5 | 4 | 5 | 5 | 7 | 4 | 3 | 4 | 4 | 5 | 4 | 4 |
| 4 RealtimeSTT | 43 | 17 | 8 | 18 | 7 | 28 | 17 | 14 | 26 | 13 | 5 | 27 | 8 | 5 | 6 |
| 5 Trusted | 18 | 18 | 13 | 16 | 16 | 21 | 16 | 21 | 17 | 22 | 12 | 14 | 15 | 17 | 11 |
| 6 Ours + padding | 8 | 12 | 10 | 13 | 9 | 10 | 16 | 9 | 8 | 8 | 9 | 8 | 12 | 6 | 8 |
| 7 Ours + back to back | 4 | 6 | 5 | 6 | 7 | 8 | 6 | 7 | 5 | 5 | 5 | 5 | 5 | 5 | 5 |
| 9 Done well, detector off | 3 | 2 | 4 | 4 | 3 | 3 | 3 | 2 | 3 | 4 | 3 | 3 | 2 | 3 | 3 |

What the numbers say:

- **Trusted is the most accurate that fits**: the lowest word error rate, a quarter fewer words lost than ours, fewer
  sentences missed (18 against 26), and a third of ours' CPU (0.22 against 0.66 CPU seconds per second of audio). Its
  price is delay: a sentence comes about 16 s after it ends, against ours' 7 s, steady. The wait is mostly for its 30 s
  window to fill (a sentence waits about half a window); whisper's own work is the small part on the Mac.
- **None falls behind on the Mac**: every delay is flat across the 15 minutes. On pom1, ours' rounds take 7 to 9 s against
  its 5 s cadence (measured earlier); the CPU column is the guide to which would keep up there. Agreement and WhisperLive
  use five to six times ours' CPU, so would not; trusted uses a third.
- **No contestant cuts beginnings in particular**: for each, the words lost at the start of an utterance are about the
  same share as all words lost (or less). Ours loses 13% of everything, beginnings included. The words Wes hears missing look like
  general loss, not a cut at the start (by this measure, against a model's reference).
- **WhisperLive loses the fewest words** but uses more than twice the memory budget and the most CPU, and its last 10 s
  never came (its last segment is only final once repeated 10 times, and the audio ended first).
- **RealtimeSTT** is cheap on CPU but over the memory budget, and on dense speech its utterances run long (up to 66 s late).
- **One practice at a time, on ours (6 and 7):**
  - *Padding (6) is a small, free gain:* words lost 12.8% to 10.2%, lost at the start of an utterance 11.3% to 8.5% (the
    biggest drop), the same CPU and memory. It is one whisper-server setting.
  - *Back to back (7) halves the wait and costs five times the CPU:* a sentence 3.5 s after it ends instead of 7.0 s,
    accuracy unchanged, but 882 whisper requests instead of 181 (3.53 CPU seconds per second of audio against 0.66). The
    Mac can afford it; pom1, whose rounds already take longer than 5 s, cannot.
- **The voice detector was not what hurt done well (9):** with it off, done well lost 46% of the words instead of 22%, and
  its last 24 s never came. My suspicion was wrong; the detector helps. What is left to test is agreement itself on
  `base.en` (contestant 8, not yet built).
- **Done well** is fastest (a sentence 2 s after it ends) but the least accurate: whisper rereading a few seconds at a time loses context.

The first full run of ours used the `WavDeck`, which stops the recording while whisper works (its frames are handed out
by the same loop that runs the whisper rounds). It heard the slice at 0.75 times real speed, so its delay grew to 5
minutes; that measured the WavDeck, not the Printer. With the MicDeck (the sound keeps coming, as from the room) the same
words came back, on time. The same holds for any testbench that plays a recording through the WavDeck, at any speed: its delays include whisper's
time, added once per round.

Cautions: the Mac is faster than pom1, and its memory figures run higher; the reference is a larger whisper model, not a
person, so Wes spot-checks it by ear; one slice of one room.
