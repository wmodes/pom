# Whisper Bakeoff

The Printer hears the room through whisper and a layer of our own rules around it (the RollingCutter and the Eavesdropper). Those rules
were written before any problem with whisper alone had been observed, and none has been measured against whisper without them. This
bakeoff measures them. The method: name every variable that can change the result, hold all but one at a fixed value (the control), change
one variable per run, and compare each run with the control on the same recordings with the same measures. Runs are additive, not
multiplicative: eleven runs, one change each, not every combination, each made on two recordings.

## Variables

Everything that can differ between runs and change the result. The value given is the Printer's as it is now.

### Whisper-server (set once, on its command line, when it starts)

1. **Model: `base.en`**
   Which whisper network reads the audio; bigger ones hear better and cost more.
2. **Threads: 4** (default)
   How many CPU cores one request may use.
3. **Voice detector: on**
   Silero marks which stretches of the audio are speech; whisper reads only those.
4. **Detector threshold: 0.5** (default)
   How sure Silero must be before a stretch counts as speech; higher drops quiet or mumbled speech.
5. **Detector padding: 30 ms** (default)
   How much audio is kept on each side of a speech stretch; too little clips the soft start and end of words.
6. **Detector minimum speech: 250 ms** (default)
   A speech stretch shorter than this is thrown away as a blip.
7. **Detector minimum silence: 100 ms** (default)
   A gap shorter than this does not split one speech stretch into two.
8. **Decoding candidates kept: 2** (server default; whisper-cli keeps 5)
   How many alternative readings whisper weighs for each stretch of text before choosing.
9. **Temperature fallback: on** (default)
   When a reading decodes badly, whisper tries again with more randomness, at extra CPU.
10. **Text context across requests: none** (server default)
    Whether whisper remembers the text of the previous request when reading the next; off means every request starts cold.
11. **Prompt: none**
    Text handed to whisper before the audio to steer its vocabulary and style.

### Our cutter: when and what to send

12. **Cadence: every 5 s of new audio** (`cut_every_seconds`)
    How often a whisper request is made.
13. **Window shape: rolling**
    What a request contains: everything since the last kept segment's end (rolling), or a fixed stretch of fresh audio (fixed).
14. **Shortest window: 1 s** (constant in code)
    A window shorter than this is not sent.
15. **Noise trim: keep 2 s** (constant in code)
    When a request finds no speech, the buffer is cut down to its last 2 s so noise does not pile up.

### Our cutter: what to keep from whisper's answer

16. **Hold-back: 2 s** (`hold_back_seconds`)
    A segment is kept only if it ends at least this long before the window's edge, in case the edge cut it off.
17. **Forced cut: 30 s** (`max_cut_seconds`)
    If nothing has cleared the hold-back for this long, whatever whisper found is kept anyway.
18. **Join unfinished: up to 25 s** (constant in code)
    A segment that does not end in `. ? !` is glued to the one after it.
19. **Reheard slack: 0.2 s** (constant in code)
    A segment ending within this of the last kept one is treated as the same segment heard again and dropped.
20. **Rewind: 0 s** (`rewind_seconds`, off)
    How far before the last kept end the next window starts, to catch a clipped first syllable.

### Eavesdropper

21. **Repeat skip: on** (no setting)
    A segment whose text is identical to the previous segment's is dropped.
22. **Quiet-round pass: every 3 empty rounds, 10 s** (`room_tone_pass_every`, `room_tone_pass_seconds`; hears about 2 s in practice)
    After this many requests with no speech, whisper is asked again with the detector off, and only lyrics and room tone are kept.
23. **Room-tone split: on**
    Whisper's captions such as `(dog barks)` are separated from words so they are never scored as speech.

### Sound path

24. **Buffer: 10 s, oldest dropped** (`buffer_seconds`)
    How much sound is held for the hearing code; if it falls further behind, the oldest sound is lost.
25. **Source: microphone or recording**
    Live `arecord`, or a recording fed through a stand-in for `arecord` by the wall clock.
26. **Speed: 1×, unpaused**
    The recording plays at real time and does not stop while whisper works.

### Environment

27. **Machine: pom1**
    The Pi the Printer runs on; the Mac is many times faster.
28. **Other models loaded: scorer and oracle, idle**
    Both servers resident in memory, as always, but not asked anything during a run.
29. **Printer service: running or stopped**
    Whether `pom.service` is also hearing the room and making its own whisper requests.
30. **Heat and run order**
    The Pi slows itself when hot, so a run late in a sequence may be slower than an early one.
31. **Code version on pom1**
    Which commit pom1 has pulled; it must match the Mac's for the hearing code to be the same.
32. **pom.toml on pom1**
    The settings file pom1 reads; Wes edits the Mac's copy live, so the two can differ.

### Measurement

33. **Audio slices: October 26 live room, minutes 61 to 76; November 11 live room, minutes 64 to 79**
    The recordings every contestant hears. Every run is made once on each slice.
34. **Reference: `large-v3-turbo` with `-mc 0`**
    The transcript, with a time for every word, that every contestant is scored against; a model, not a person.
35. **Clock start: first frame or process launch**
    When "time zero" is taken; a late start makes every delay read short, an early one makes them read long.
36. **Sentence: ends at whisper's `. ? !`**
    What counts as one sentence for the said-to-transcribed measure.
37. **Run-to-run noise: unknown**
    How much two identical runs differ; no run has been repeated yet.

## The control

Decided by Wes, 2026-11-28. The RollingCutter and Eavesdropper as they are, with three settings changed: hold-back 0 (16), repeat skip off
(21), quiet-round pass off (22). Every other variable at the value listed above. In particular: `base.en`, 4 threads, detector on at 0.5,
30 ms padding, no context, rolling window every 5 s, noise trim, join and slack as in code, room-tone split on; pom1, scorer and oracle
loaded and idle, Printer stopped, the recording at 1× unpaused through the real MicDeck, clock at the first frame, one run each (no
replicate, so run-to-run noise stays unknown).

## The runs

One change from the control per run. Each of the eleven runs below is made on both recordings, October 26 and November 11: 22 runs in all.

| Run | Variable | Control value | Tested value |
|---|---|---|---|
| 0 | control | | |
| 1 | 5 detector padding | 30 ms | 400 ms |
| 2 | 10 text context across requests | none | the previous text sent as the prompt (whisper-server's only way; this is also variable 11) |
| 3 | 12 cadence | 5 s | 10 s |
| 4 | 12 cadence | 5 s | 15 s |
| 5 | 12 cadence | 5 s | 30 s |
| 6 | 13 window shape | rolling | fixed, 5 s |
| 7 | 16 hold-back | 0 s | 2 s (17 forced cut rides along; its fire count is recorded) |
| 8 | 21 repeat skip | off | on |
| 9 | 22 quiet-round pass | off | on (every 3 empty rounds, 10 s) |
| 10 | 23 room-tone split | on | off |

Runs 0, 1, 3, 4, 5, 7 and 9 are the Printer's own code with settings changed. Runs 2, 6, 8 and 10 need a switch the code does not have.

Telegraphic, each run on both slices. "Control" = every variable at its control value above.

- **0** control.
- **1** control; padding 400 ms.
- **2** control; prompt = last round's kept text (whisper truncates at its own 224 tokens).
- **3** control; cadence 10 s.
- **4** control; cadence 15 s.
- **5** control; cadence 30 s.
- **6** control; fixed 5 s window, drop last segment, restart at its start; guard counted.
- **7** control; hold-back 2 s; forced cut 30 s rides, counted.
- **8** control; repeat skip on.
- **9** control; quiet-round pass on, every 3, 10 s.
- **10** control; room-tone split off (captions counted as words).
- **11** control; padding 400 ms + hold-back 2 s + cadence 10 s (a follow-up after the eleven, Wes 2026-11-28: the three that helped,
  together). Run on both slices beside the control run again (**0 again**), a replicate that measures run-to-run noise (37).

## Run plan

- **Where:** pom1. One driver script, started with `nohup` over ssh, runs the whole set unattended; Claude checks on it and acts on the result.
- **Services:** the driver stops `pom.service` and `pom-whisper.service`, starts a test whisper-server on port 8210 with the installed unit's
  command line (`-vp 400` added for run 1 only), and at the end, or on any failure, restarts both services and checks their health. The
  scorer and oracle servers stay up, loaded and idle, throughout.
- **Order:** interleaved so no run always falls in the hot part of the sequence: 0, 5, 1, 6, 2, 7, 3, 8, 4, 9, 10 on October 26, then the
  same on November 11. Five minutes rest between runs. About 7.7 hours in all.
- **Sound:** each slice is a 16 kHz mono WAV fed through the real MicDeck by `arecord_from_wav.py`, which plays it by the wall clock. The
  October 26 slice is cut on pom1 from `work/live-oct26.wav`; the November 11 slice is cut on the Mac and copied over (data, not code).
- **Clock:** time zero is the first frame the MicDeck receives, for every run alike.
- **Recorded per run:** every word written and when; every `[listening]` setting in force; the whisper-server command line read from the
  running process; CPU and memory; throttling, sampled every second; MicDeck frames dropped; forced cut-offs.
- **Scoring:** the timing files come back to the Mac by `scp` and are scored there against each slice's reference (34). Results go in this
  document, tables only.
- **Before the full set:** commit, push, pull on pom1, and one 60 s smoke run end to end, including the service restoration.
- **Code:** new files in `experiments/whisper-bakeoff/` (the driver; switches for runs 2, 6, 8 and 10; scoring and monitoring extensions).
  Run 8's switch is a new `[listening] skip_repeats` setting (default true, today's behavior), read by the Eavesdropper; the one change in `src/`.
- **Afterwards:** the results tables go in this document; Wes is emailed, numbers only. Decided 2026-11-28.
- **The doc decides.** Anything this document does not answer is a question for Wes, not a rule to improvise.
- **November 11 slice:** the `.m4a` converted to 16 kHz mono; the whole file read once by the reference model with the October 26 command;
  the 15 whole minutes inside the recording with the most sentence ends are the slice (`pick_slice.py --by sentences`): minutes 64 to
  79, whose own reference has 1,989 words and 87 sentence ends (October 26's: 2,239 and 126). The 15 minutes with the most words (19 to
  34) were tried first, but their reference has 4 sentence ends in 2,050 words, which leaves nothing for the sentence measures (2 and 7).

## Measures

Per run, against the reference (34), on the whole slice (33).

1. **Words transcribed**
2. **Sentences transcribed**
3. **Lost words**
   Reference words with no match.
4. **Lost starts**
   Lost words among the first three after a pause of 0.5 s or more.
5. **Invented words**
   Words written that the reference does not have. Lost words counts what was missed; this counts what was made up.
6. **Wrong words**
   Reference words heard as a different word ("fish" written as "dish"). Lost, invented and wrong together are the whole error picture.
7. **Median said-to-transcribed time per sentence**
   From the sentence's end in the recording to the moment its last matched word was written.
8. **CPU-seconds per second of audio**
9. **Whisper requests made**
   Cost scales with the request count; it explains 8.
10. **Seconds of audio lost**
    Audio the MicDeck threw away because the hearing fell behind, and at what minute. We never know what it said, only how much and when.
    Zero means every lost word is whisper's; more means some are the buffer's, and that run's accuracy carries an asterisk.
11. **Forced cut-offs**
    How many times a rule that rides along with the tested one fired. A rule rides along when it cannot be switched off apart from the one
    being tested. Run 7's hold-back brings the forced cut (17), which fires only when nothing has cleared the hold-back for 30 s; run 6's
    fixed window needs one guard (if whisper returns a single segment that fills the window, keep it and move on, or the same audio is
    sent forever). Zero means the run measured the tested rule alone; more means it measured both, and the number says how much.
12. **Throttled**
    Whether pom1 reported slowing itself for heat during the run.

Recorded per run, not a measure: the whisper-server command line actually running, and every `[listening]` setting in force.

## Results

Run 2026-11-28, 13:09 to 20:26, on pom1, at commit `948f5e9`; scored with `score_wb2.py`. All 22 runs finished. Run 11 and the control's
repeat ("0 again") ran the same evening, 21:23 to 22:38, at `bcdabf4`. pom1 never reported
throttling (hottest 66.4 °C) or under-voltage, and no run was stopped at its time limit. Sentences: the reference sentences with at least
one word matched, of all the reference's sentences. Sentence delay: seconds, median.

### October 26, minutes 61 to 76 (2,239 reference words)

| Run | | Words | Sentences | Lost | Lost starts | Invented | Wrong | Sentence delay | CPU-s / audio-s | Requests | Audio lost (s) | Forced cut-offs | Throttled |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | control | 2094 | 101 of 126 | 288 (12.9%) | 11.8% | 143 | 222 | 4.2 | 1.48 | 181 | 0.0 | 0 | no |
| 0 again | control | 2094 | 101 of 126 | 288 (12.9%) | 11.8% | 143 | 222 | 4.3 | 1.51 | 181 | 0.0 | 0 | no |
| 1 | padding 400 ms | 2225 | 110 of 126 | 194 (8.7%) | 7.6% | 180 | 226 | 4.4 | 1.55 | 181 | 0.0 | 0 | no |
| 2 | context | 2096 | 108 of 126 | 263 (11.7%) | 11.1% | 120 | 195 | 5.0 | 1.77 | 181 | 0.0 | 1 | no |
| 3 | cadence 10 s | 2116 | 103 of 126 | 254 (11.3%) | 9.2% | 131 | 210 | 7.6 | 0.87 | 91 | 0.0 | 0 | no |
| 4 | cadence 15 s | 2077 | 100 of 126 | 277 (12.4%) | 11.2% | 115 | 189 | 10.6 | 0.65 | 61 | 0.0 | 0 | no |
| 5 | cadence 30 s | 2227 | 105 of 126 | 205 (9.2%) | 10.7% | 193 | 211 | 16.7 | 0.51 | 31 | 0.0 | 0 | no |
| 6 | fixed 5 s window | 1989 | 99 of 126 | 350 (15.6%) | 15.6% | 100 | 235 | 5.1 | 3.07 | 390 | 22.14 | 0 (guard 84) | no |
| 7 | hold-back 2 s | 2062 | 101 of 126 | 277 (12.4%) | 9.7% | 100 | 234 | 8.6 | 1.69 | 181 | 0.0 | 0 | no |
| 8 | repeat skip on | 2083 | 100 of 126 | 292 (13.0%) | 12.7% | 136 | 229 | 4.1 | 1.48 | 181 | 0.0 | 0 | no |
| 9 | quiet-round pass on | 2094 | 101 of 126 | 288 (12.9%) | 11.8% | 143 | 222 | 4.2 | 1.48 | 181 | 0.0 | 0 | no |
| 10 | room-tone split off | 2096 | 101 of 126 | 287 (12.8%) | 11.6% | 144 | 223 | 4.2 | 1.48 | 181 | 0.0 | 0 | no |
| 11 | padding + hold-back + cadence 10 s | 2178 | 100 of 126 | 236 (10.5%) | 8.4% | 175 | 173 | 12.5 | 1.09 | 91 | 0.0 | 0 | no |

Audio lost: run 6, 22.1 s, between minutes 1 and 13.

### November 11, minutes 64 to 79 (1,989 reference words)

| Run | | Words | Sentences | Lost | Lost starts | Invented | Wrong | Sentence delay | CPU-s / audio-s | Requests | Audio lost (s) | Forced cut-offs | Throttled |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 0 | control | 1900 | 79 of 88 | 164 (8.2%) | 11.2% | 75 | 152 | 4.2 | 1.49 | 181 | 0.0 | 0 | no |
| 0 again | control | 1900 | 79 of 88 | 164 (8.2%) | 11.2% | 75 | 152 | 4.2 | 1.51 | 181 | 0.0 | 0 | no |
| 1 | padding 400 ms | 1930 | 76 of 88 | 154 (7.7%) | 8.3% | 95 | 137 | 4.3 | 1.54 | 181 | 2.76 | 0 | no |
| 2 | context | 1868 | 78 of 88 | 180 (9.0%) | 11.5% | 59 | 160 | 5.6 | 1.67 | 181 | 2.82 | 1 | no |
| 3 | cadence 10 s | 1890 | 80 of 88 | 161 (8.1%) | 10.9% | 62 | 118 | 6.5 | 0.86 | 91 | 0.72 | 0 | no |
| 4 | cadence 15 s | 1909 | 81 of 88 | 143 (7.2%) | 8.5% | 63 | 146 | 8.7 | 0.69 | 60 | 3.09 | 1 | no |
| 5 | cadence 30 s | 1947 | 83 of 88 | 128 (6.4%) | 8.1% | 86 | 102 | 20.4 | 0.48 | 31 | 0.0 | 0 | no |
| 6 | fixed 5 s window | 1841 | 74 of 88 | 194 (9.8%) | 12.9% | 46 | 153 | 4.6 | 2.53 | 324 | 2.76 | 0 (guard 122) | no |
| 7 | hold-back 2 s | 1892 | 78 of 88 | 145 (7.3%) | 9.1% | 48 | 135 | 7.2 | 1.75 | 181 | 0.42 | 0 | no |
| 8 | repeat skip on | 1898 | 79 of 88 | 165 (8.3%) | 11.2% | 74 | 153 | 4.2 | 1.49 | 181 | 0.0 | 0 | no |
| 9 | quiet-round pass on | 1900 | 79 of 88 | 164 (8.2%) | 11.2% | 75 | 152 | 4.2 | 1.5 | 182 | 0.0 | 0 | no |
| 10 | room-tone split off | 1903 | 79 of 88 | 164 (8.2%) | 11.2% | 78 | 152 | 4.2 | 1.49 | 181 | 0.0 | 0 | no |
| 11 | padding + hold-back + cadence 10 s | 1925 | 82 of 88 | 134 (6.7%) | 8.0% | 70 | 122 | 10.2 | 1.07 | 91 | 2.52 | 0 | no |

Audio lost: run 1, 2.8 s at minute 11; run 2, 2.8 s at minute 1; run 3, 0.7 s at minute 11; run 4, 3.1 s at minute 8; run 6, 2.8 s at
minute 6; run 7, 0.4 s at minute 11; run 11, 2.5 s at minute 6.

## Conclusion

The bakeoff asked two questions: does each of our rules around whisper earn its place, and which settings give the Printer the best
hearing on pom1, weighing accuracy, how late a sentence is heard, and CPU. Every number below is a pair, October 26 / November 11.

### How far the comparisons can be trusted

Each run differs from the control in exactly one thing, so a difference between a run and the control is caused by that one thing. To
check how much a run varies by chance alone, the control was run a second time, unchanged. Both runs wrote exactly the same words on both
recordings, and their delay and CPU differed by less than 2%. A run's result is therefore repeatable, and even small differences between
runs are real effects of the change, on these two recordings. The one exception is a run that dropped audio (the MicDeck fell behind and
threw sound away): its accuracy is measured on less sound, which the tables' "Audio lost" column shows.

"Errors" below means lost, invented and wrong words added together, as a share of the reference's words. The control's errors were
29.2 / 19.7%, its lost starts (the first words after a pause) 11.8 / 11.2%, its median sentence delay 4.2 / 4.2 s, and its CPU 1.48 / 1.49
CPU-seconds for each second of audio.

### Most of our rules make no measurable difference

Three of our rules changed nothing that could be measured. Turning the repeat skip on, turning the quiet-round pass on, or turning the
room-tone split off left the words, the delay and the CPU within a word or two of the control. For the room-tone split, that is a real
result: the split does no harm and no good to speech. For the repeat skip and the quiet-round pass it is not: both act when the room is
quiet, and both recordings were chosen for dense talk, so neither rule had anything to act on. They remain untested.

Two alternatives to our rules made things worse or no better. A fixed 5-second window, instead of our rolling one, made the most errors (30.6 / 19.8%), used
about twice the CPU, and on October 26 fell so far behind that 22 seconds of sound were thrown away. Giving whisper the previous text as a
prompt (context) helped on October 26 (25.8%) and hurt on November 11 (20.1%), and added about 1 s of delay: no clear gain.

### Three changes help, each in its own way, and each has a price

- **Padding 400 ms** (whisper keeps 400 ms of sound around each stretch it hears as speech, instead of 30 ms). The soft first sounds of a
  sentence are no longer clipped: lost starts fell from 11.8 / 11.2% to 7.6 / 8.3%, the largest gain on that measure. The price, probably
  because whisper now also hears a little of the noise at the edges, is more invented words (143 / 75 became 180 / 95). Delay and CPU
  barely moved.
- **Hold-back 2 s** (a sentence is kept only once it ends at least 2 s before the end of the sound whisper was given, so that whisper has
  heard what comes after it). Whisper invented about a third fewer words (100 / 48), and errors fell to 27.3 / 16.5%. The price: each
  sentence is heard about 3 to 4 s later (8.6 / 7.2 s), and the CPU rose about 15%, because the held-back sound is transcribed twice.
- **Cadence 10 s** (whisper is asked every 10 s of new sound, with more sound each time, instead of every 5 s). With more of each
  sentence in front of it, whisper made fewer errors of every kind (26.6 / 17.1%), and asked half as often it used about 40% less CPU
  (0.87 / 0.86). The price: each sentence is heard about 2 to 3 s later (7.6 / 6.5 s). Longer cadences (15 s, 30 s) cut the CPU further
  but added much more delay (up to 20 s at 30 s) for no clear further gain in accuracy.

### Together, the gains overlap and the prices add up

Run 11 made all three changes at once. Its accuracy is about that of the best single change, not the sum of them: errors 26.1 / 16.4%,
lost starts 8.4 / 8.0%. Each change fixes some of the same mistakes, so once one has fixed them the others have less left to fix. The
delays do add: 12.5 / 10.2 s, against the control's 4.2. The CPU savings of the longer cadence mostly survive: 1.09 / 1.07, about a
quarter less than the control.

Against the Printer as it ran before this bakeoff (the control plus hold-back, which is run 7), run 11 makes about the same number of
errors overall but different ones: fewer lost starts and wrong words, more invented words. It uses about 37% less CPU and hears each
sentence about 3 to 4 s later.

### Whisper is not the cause of the long delays

Even the slowest settings tested heard a sentence a median of about 20 seconds after it was said, and the control about 4 seconds. The
2 to 5 minute delays between something said and a portent printed, seen on pom1, cannot come from whisper hearing too slowly. Where they
do come from is a separate investigation.

### What this bakeoff did not test

Quiet rooms, where the repeat skip and the quiet-round pass would act; the hearing while the Scorer and the oracle are working on the same
machine; and other recordings, rooms and microphones. Run 11 also dropped 2.5 s of sound on November 11, as several single changes did
there: hearing longer windows may let the MicDeck fall behind, which this bakeoff recorded but did not study.

## Implementation

Decided by Wes 2026-11-29: run 11's settings go on the Printer, except that the quiet-round pass stays on (it fires only after rounds with
nothing heard, so it costs little, and singing is heard only through it).

| Variable | Before | Now | Where |
|---|---|---|---|
| 5. Detector padding | 30 ms | 400 ms | `-vp 400` in `scripts/setup/systemd/pom-whisper.service` |
| 12. Cadence | 5 s | 10 s | `cut_every_seconds` in `config/pom.toml` |
| 16. Hold-back | 2 s | 2 s (unchanged) | `hold_back_seconds` |
| 21. Repeat skip | on | off | `skip_repeats` |
| 22. Quiet-round pass | every 3 | every 3 (unchanged) | `room_tone_pass_every` |

Not measured, to watch on the Printer: whether the quiet-round pass, with the repeat skip off, reports the same invented caption again and
again in a quiet room; and the audio dropped while whisper works on a longer window (run 11 lost 2.5 s on November 11).
