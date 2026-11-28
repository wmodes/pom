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
   From the sentence's end in the recording to the moment its last matched word was written. Also the median per minute of audio: a run
   that cannot keep up shows as a rising line, which one median for the whole run would hide.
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
