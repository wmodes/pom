# Design Audit 04: the big design problems

*2026-11-26, a read-only audit of the whole source, tests and dev scripts against the design philosophy in `~/.claude/CLAUDE.md` and
this project's CLAUDE.md.* Audit 03 listed small things out of place. This one asks a different question: **which patterns or
structural decisions go against the design philosophy across the whole Printer?** An item here is the size of "every module set up its
logger a different way", not one stray constant.

Four reviewers each read the source against one part of the philosophy:
1. responsibilities and structure;
2. boundaries and shared facts;
3. robustness and threads;
4. reuse, conventions and tests.

They did not read audits 01 to 03, so their read started fresh. Claude then checked the findings in the code. **Checked** means Claude
saw it in the code; **reported** means only a reviewer did.

How to work it: one item at a time, with Wes's go on each. Each plan says how the item will be solved, and lists every choice that
touches the system (names, settings, defaults) with one recommendation. Tick the box with the date and the commit. New findings go at
the bottom with the next number; nothing is renumbered.

*Re-checked 2026-12-01 against the code at a45ac63:* every open item still stands. Line numbers and counts are brought up to date,
item 6 is corrected (printing after a lost floor is by design; the staleness is the bug), and item 13 gains what has been measured since.

## The checklist

- [x] **1. The Printer has two clocks** — **done 2026-11-26**: one `Timekeeper` (`src/pom/timekeeper/`) keeps stream time and every part is handed its `now`; before the first room it runs on real seconds from the Printer's start (see CHANGELOG). Original finding (checked). *Principle:* "When several parts must agree on a derived fact … build it once …
  and hand that same object to every part."
  - **The fact:** stream time is the timeline the bar, the cooldown, the chart and the typed lines must all share.
  - **Who owns it:** no object. It is pieced together by helper functions inside `build_printer`:
    - `make_room` carries the clock from one room to the next (`printer.py:205-214`);
    - `stream_now` reads whichever room is current (`printer.py:254-257`);
    - the Conductor keeps its own copy of the current room's ears (`conductor.py:96`).
  - **The second clock:** typed lines are timed by `time.monotonic() - started`, from when the Printer started (`printer.py:248`).
    TypedLineScorer's own docstring promises "the same timeline as the Eavesdropper's". The room is timed from when listening started.
  - **Consequence:**
    - The two clocks drift apart at boot by however long the microphone took.
    - In a `--wav --speed N` replay they drift by a factor of N.
    - Typed dots land in the wrong place on the chart.
    - The BarKeeper holds time at the latest time it has seen, so a typed line stamped ahead can hold the cooldown and the bar's
      fading still. That is the very failure the Eavesdropper docstring was written to prevent.
  - **Other timelines:** TurnHistory and MonitorSite add wall-clock time too, and every one travels as a bare float.

- [x] **2. The Printer's wiring is one big function, so nothing can reuse it, and the testbenches copy it and have broken** — **done 2026-11-26/27**: the `PrinterBuilder` (`src/pom/printer_builder.py`) builds each part once, when first asked; the Printer, the testbenches and the tests all build through it; the two broken testbenches run again; `tests/test_printer.py` reaches 47 private attributes, down from 109 (see CHANGELOG). Left for item 7: the tally and the page's status still live in the builder, as named methods. Original finding (checked).
  *Principles:* "One class, one job"; "the entry point reads the config and builds the parts"; hand-poking tools "use the real
  modules, never copies".
  - **The function:** `build_printer` (`printer.py:161-291`, about 130 lines) holds state and makes decisions in helpers nested
    inside it:
    - a live tally of attempts (`snapshot`);
    - the stream clock (`last_room`, item 1);
    - the monitor's status (`status_now`);
    - which status lights are expected;
    - derived settings such as `check_seconds + 1.0`.
  - **The Printer it builds:** `Printer` takes 11 arguments plus a `parts` dict looked up by string.
  - **No dev script calls it.** Each wires the parts again by hand:
    - the scorer chain (ScorerModelClient + WordTagger + ClipScorer) is built in 5 places;
    - the library in 3;
    - `check_seconds + 1.0` in 2.
  - **Breakage found:**
    - `scripts/dev/pipeline/listening_to_portent.py:166` builds `MonitorStatus(sentences_heard=…)`, a field that no longer exists.
      The page catches the error, so with `--monitor` the status tiles go blank without a word.
    - `scripts/dev/library/circulation.py:38` builds a Bibliomancer without the required `oracle`, so it crashes when run.
    - The whole-pipeline testbench has no Conductor, FloorKeeper or TurnTaker, so pause and skip-ahead are never tested.
    - Its chart notebook has no ticks or silence shape, so its chart differs from the Printer's.
  - **Tests:** `tests/test_printer.py` holds 72 of the suite's 162 reaches into private attributes (44%), including
    `p.conductor._room_factory()` 19 times, and 37 of its 52 monkeypatches. The smoke tests of the scripts run only `--help`, so none
    of the breakage is caught.
  - **Consequence:** the testbench Wes judges the system by is not the system.

- [x] **3. The checks on the values passed between stages disagree, and are copied** — **done 2026-11-27**: one ValueChecker over the settings' value rules, the fallback value for each kind of value written once in it (`score`, `stream_time`, `bar`, `count`), every receiver in the table checking with it; 62 mutants, one equivalent survivor (see CHANGELOG). Left: the RollingCutter's and the circulation file's durations and weights (not one of the four kinds), and the KeyboardWatcher's and WavDeck's fallback values, which are D6.1 constants and go with item 12. Original finding (checked). *Principle (agreed with Wes,
  2026-11-27):* "Every public method checks what it receives against its own spec. A bad value gets the one fallback value agreed for that
  kind of value (a score, a stream time, a count) and a warning, so the log shows which caller to correct; `strict` raises instead. The check
  is one shared function, not a copy per module."
  - **Why not the global rule as written.** The global CLAUDE.md says "Make bad states unrepresentable. Clamp and validate in the value
    object; guards elsewhere then become dead code." The first half stands. The second does not: Python cannot make every caller go through
    the value object, and any public method can be reused by a caller that hands it a raw float or a NaN. A method's own check is its
    boundary, never dead code.
  - **Progress:** step 1 done 2026-11-27: `value_rules.py` (was `setting_rules.py`) and the `ValueChecker`, with the nearest good value
    for a number past its range; no receiver uses them yet. Step 2 done 2026-11-27: the 11 copies of `_is_number` are one `is_number`
    in `value_rules.py`, guarded by a test. Step 3 done 2026-11-27: the handed-in clocks and sleeps are checked by the ValueChecker
    against `function()` (4 checks in 3 classes, not about 15). Step 4: the fallback values below are agreed, and the BarKeeper
    checks with them (2026-11-27). Step 5 so far: the TurnHistory, the ChartNotebook, the HingeFinder, the TypedLineScorer, the three bars, the TickWriter and the Eavesdropper's `start_seconds` check by the table too, and the table is written once, as the ValueChecker's `score`, `stream_time`, `bar` and `count`.
  - **Unchecked values:** `Attempt` and the other values handed from stage to stage are frozen but check nothing when they are made.
  - **The same score and time are checked by these, each with its own fallback value:**
    - the BarKeeper (`bar_keeper.py:164, 191`);
    - each bar under it (`percentile_bar.py:87`, `decaying_quantile_bar.py:146`);
    - TurnHistory (`turn_history.py:118-124`);
    - TurnTaker, with `getattr(attempt, "score", None)` on its own Attempt type (`turn_taker.py:158`).
  - **Each layer falls back differently:** 0.0 in one place, None in another, the last time seen in the BarKeeper. So one bad value
    degrades a different way at each step, and many replacements are silent (`turn_history.py:123` turns a bad `heard_at` into 0.0).
  - **The number check:** `_is_number` is copied into 12 modules, written inline in 2 more, and `setting_rules.py` has one with the
    same name that means something else (it does not check for infinity or NaN).
  - **Handed-in parts:** about 15 constructors each write their own check that a clock or a sleep can be called; it should be one shared
    check.
  - **The fallback values, agreed with Wes 2026-11-27** (step 4). Each kind of value has one value rule and one fallback value, the same in
    every receiver. They follow from the Design Document's principles (line 35): nothing blocks, every limit errs long, and printing has
    priority, so a failure leans toward printing a portent. A number past an end its rule includes gets that end (the nearest good value)
    before any fallback value.

    | Kind of value | Where it goes downstream | Rule | Past an end | Fallback value (NaN, wrong type, no nearest) |
    |---|---|---|---|---|
    | **score** | the BarKeeper rules it and the bar takes it in; the chart draws its dot; a qualifier's score goes in the TurnHistory | at least 0, or None (unscored, in spec, no warning) | below 0 is 0 (minus infinity too) | **None**, unscored: the Printer never guesses a score (Wes's earlier decision). Infinity is None too, until item 9 gives the score scale an owner and so a top end |
    | **stream time** (`now`, `heard_at`, ...) | the BarKeeper orders the bar's window and the cooldown by it; the chart places the dot by it; the TurnHistory places the turn and counts its freshness from it | at least 0 | below 0 is 0 | **the stream time now** (the Printer's Timekeeper's `now`): the score still counts and a turn is fresh, so it can print |
    | **bar** | shown on the chart and in the logs; it decides nothing downstream | at least 0, or None (no bar yet) | below 0 is 0 | **None**, no bar yet |
    | **count** (`window_size`, `counted`) | shown on the monitoring page only | a whole number of at least 0 | below 0 is 0 | **0** |

    **No upper end for a stream time.** "Not after now" looked right, but the Timekeeper's `now` can step back a few milliseconds when a
    frame of sound arrives late (`Eavesdropper.stream_time_at` adds the real seconds since the last frame), so a good time could look like
    the future and be pulled back with a false warning. Every limit errs long, so a stream time has a low end only.
  - **Then, step 5:** each receiver checks with its ValueChecker by that table: the BarKeeper (`rule`, `rule_typed`, `bar_at`,
    `window_size_at`), each bar (`add`, `level_at`), the ChartNotebook (`add`), the TickWriter, the TurnHistory (`add`), the TurnTaker's
    log line, and the two places that make an Attempt (the HingeFinder and the TypedLineScorer). Two constructors take a stream time
    and follow the table too: the DecayingQuantileBar's `started_at` and the Eavesdropper's `start_seconds`. The KeyboardWatcher's and
    the WavDeck's own `_valid` helpers check constructor numbers whose fallback values are module constants (`DEFAULT_POLL_SECONDS`,
    `DEFAULT_END_PAUSE_SECONDS`, ...); those constants are on Design Audit 03's D6.1 list of hidden values, so they are settled with
    item 12 first, and then checked here.

- [x] **4. Failures hide bugs** — **done 2026-11-27**. *Tracebacks:* closed with no change (Wes): the error and critical lines would
  trace only 3 places, each an expected failure already named in its line; the other 14 are conditions with no exception behind them.
  *Strict:* now set once for the project, like debug: the entry point builds the Bookkeeper with the `strict` setting, and a class's own
  `strict=` (None by default, in all 45 constructors and classmethods) follows it or overrides it; the PrinterBuilder's own Bookkeeper
  follows its config; all 13 dev scripts that build a Bookkeeper read the config first and follow its `strict` and `debug` (see
  CHANGELOG). Left (Wes, for later): give every testbench script `--strict` and `--debug` options. Original finding (checked). *Principle:* "A failure inside [a helper] is recorded as a warning … a `strict` flag raises
  instead, for tests and dev tools."
  - **No tracebacks:** no log line in the code ever includes one (0 uses of `exc_info` or `logger.exception`). 43 lines log only the
    error's type name, for example "the room failed (TypeError)" (`conductor.py:223`). A real bug on a Printer running for days shows up
    as one class name, and then the LogMuter mutes it as a repeat. Nobody can find the line it came from.
  - **One handler for everything:** the catch-alls treat an expected network error and a programming error the same way.
  - **Strict is not connected:** `config.strict` (`POM_STRICT`) is read, validated and tested, but `build_printer` never hands it to
    any part. 46 constructors each take their own `strict=`, and some parts (HingeFinder, ScorerWarmer, BootSlipper, AddressFinder,
    Printer) take none. The Bookkeeper already hands out every logger, which makes it the natural single place for strict.

- [x] **5. The three model servers are talked to in about eight ways** — **done 2026-11-27**: one `ModelComms` per model (`src/pom/modelcomms/`), built by the PrinterBuilder and handed to its client and its health checks, on `requests`; one "is it up?" for all three (each server's `/health`), with `[modelcomms] health_timeout_seconds`; the status light type is `MonitorLight`, in the new `src/pom/vocabulary/`; 35 mutants, 0 survivors; old and new code gave the same 100 Sample Hinges scores and the same transcript of a recording (see CHANGELOG). Left: each server's own failure policy (the scorer's breaker, the oracle's retries, nothing for whisper) is unchanged, by decision. Original finding (checked). *Principles:* "Prefer well-maintained,
  purpose-built tools over hand-rolled workarounds"; the config hard rule.
  - **Sending:** three hand-written `_http_post` functions. The oracle's and the scorer's are identical; whisper's adds a hand-rolled
    multipart body.
  - **Is it up?** Asked six ways:
    - `printer.py:85` and `printer.py:101`, `timeout=3`;
    - `WhisperModelClient.ping`, `PING_TIMEOUT=5`;
    - copies in `listening_to_portent.py`, which catch different errors;
    - `run_printer_with_servers.py:64`, `timeout=2`;
    - `write_portent_from_hinge.py`.
  - **Addresses:** the clients own their URLs, yet `printer.py` works out `/health` by taking them apart.
  - **Each server fails differently:** the scorer has a circuit breaker, the oracle retries in its caller, whisper has nothing.
  - **Consequence:** three timeouts outside the config, and a change to how a server error is handled must be made in about six
    places.

- [ ] **6. Nothing notices a thread that hangs** (reported; medium confidence). *Principle:* "A helper must never stop the main work."
  - **Watched:** the Conductor checks only that its own three threads are alive (`conductor.py:139-140`, its `_watch` at `:148`).
  - **Unwatched:** five other threads have no watcher: the ServicePoller, the MonitorSite, the mic reader, the ScorerWarmer and the
    BootSlipper.
  - **The traced path:**
    1. The floor watchdog takes the floor back from a hung turn, but cannot free the stuck thread.
    2. New hinges keep taking the floor and pile up in a queue with no limit (`conductor.py:97, 263`).
    3. When the stuck thread wakes, `take_turn` never checks that its turn still holds the floor.
    4. Freshness is counted from when the turn left the queue and began writing, not from when the hinge was heard
       (`turn_taker.py:149, 225`), so a hinge that waited in the queue still counts as fresh.
    5. So a stale portent, one whose hinge was heard long before, can still be typed.
  - **Not a bug:** a portent whose floor was lost while it was written is printed anyway, on purpose: "printing has priority" (the
    TurnTaker's docstring, and its warning at `turn_taker.py:185`). Corrected 2026-12-01: this list first named that as step 5 and said
    it broke half-duplex. What is wrong is the staleness above, not the printing.
  - **Lifecycles:** thread start and stop are hand-written six times, each with its own join wait (5, 5, 5, 2, 1 and 1 s), none in
    config: module constants (`JOIN_SECONDS` in `conductor.py` and `service_poller.py`, `_STOP_WAIT` in `mic_deck.py`) and literals
    (`monitor_site.py`, `scorer_warmer.py`, `boot_slipper.py`), against the config hard rule.

- [ ] **7. The monitor is fed five ways and knows how the bar works inside** (reported; medium-high confidence). *Principles:* "a
  display reads only its own data store, never the source behind it"; "a class that must know how another class draws, stores or
  derives things".
  - **The five feeds:**
    1. TurnTaker writes TurnHistory directly (`turn_taker.py:221`).
    2. The Conductor's `on_attempt` feeds the ChartNotebook (now in the PrinterBuilder, `printer_builder.py:364`).
    3. The ChartNotebook calls back into the BarKeeper for ticks while the page is drawn (its `ticks_source` is the BarKeeper's
       `ticks_between`, handed in at `printer_builder.py:313`).
    4. MonitorSite pulls the live bar through the PrinterBuilder's `status_now` (`printer_builder.py:368`).
    5. The decks and the ServicePoller post to the StatusBoard.
  - **Knowledge running both ways:**
    - `Bar` carries a method that exists only for the chart (`bar.py:45`).
    - The notebook's tick design is built around when the bar forgets its scores (`chart_notebook.py:11-14`).
    - The chart's facts are worked out more than once: the silence shape is built for the notebook and again on every draw
      (`printer_builder.py:313`, `score_chart.py:113`); the chart's time window is applied in three places (the notebook's keeping,
      `monitor_site.py:410`, `score_chart.py:104`).
  - *Line numbers checked 2026-12-01:* item 2 moved the wiring from `printer.py` into the PrinterBuilder; the finding is unchanged.
  - **Consequence:** changing a bar, the chart or a turn means touching code in other layers.

- [ ] **8. Shared small types live in the modules of the classes that make them** (reported; medium confidence). *Principle:* "Shared
  small types go in their own module so two classes can use them without importing each other."
  - **Examples:**
    - `ScoredBy` lives in `scoring/clip_scorer.py`;
    - `Ruling` in `qualifying/bar_keeper.py`;
    - `Clip` and `ClipLevel` in `listening/take_cutter.py`;
    - `Portent` in `writing/portent_writer.py`, imported by the monitor;
    - `Passage` in `library/catalog.py`.
  - **Consequence:** `Attempt`, which every later stage uses, pulls in the BarKeeper, the ClipScorer, the TakeCutter and the
    WordTagger. There is no import cycle yet, but the dependencies point sideways.
  - **The model to follow:** `notebook_entry.py` and `audio_format.py` already do it the right way, and `src/pom/vocabulary/` (made in
    item 5 for `MonitorLight`) is the home for shared small types. All five above were still where listed on 2026-12-01.

- [ ] **9. The score scale has no owner** (reported; medium confidence). *Principle:* "One source of truth."
  - **Where 0 to 9 appears:**
    - the scorer's digit check (`scorer_model_client.py:86`);
    - `[chart] score_max` and `score_gridlines`, which can be set apart from the scorer;
    - MovingAverageBar's `DEFAULT_SCORE_RANGE` (`moving_average_bar.py:35`).
  - **Waiting on it:** item 3's table treats an infinite score as None until this item gives the scale a top end.

- [ ] **10. Start-up and packaging don't follow the established patterns** (checked). *Principle:* "Build on [smarter people's] work
  (established patterns, libraries …) rather than reinventing it."
  - **Two start-up designs:** `src/pom/startup.py` (191 lines, with tests) is a stub step-runner that nothing in `src` or `scripts`
    uses (only `tests/test_startup.py` and `tests/test_debug_overrides.py` import it, checked 2026-12-01). The real start-up is the health checks in `printer.py` plus the ScorerWarmer and the ServicePoller.
  - **No package install:** there is none, so 23 scripts and tests edit `sys.path` by hand, each working out its own root (21 when
    first counted; 23 on 2026-12-01). `pip install -e .` with entry points is the standard way. `pyproject.toml` holds only the test
    settings, and its comment, "packaging comes when we deploy to the Pi", is out of date: the Printer runs on the Pi now.
  - **Scattered parts:**
    - `conductor/` holds things that are not conducting: the AddressFinder, the BootSlipper and the KeyboardWatcher.
    - The keyboard is spread over three packages: line editing in `printing/terminal_port.py`, polling in `conductor/`, scoring in
      `keyboard/`.

- [ ] **11. Nothing shows that the test suite tests the right things** (raised by Wes, 2026-11-27, after item 2). *Principles:* "tests go
  through the public interface"; "If a test fails, the code changed behavior: fix the code, never weaken the test."
  - **The question:** with this much refactoring, how do we know the tests guard what the Printer should do, and not just what the code
    happens to do? Nothing we have answers it:
    - **Mutation checks test the tests, not whether they are good tests.** A killed mutant shows a test notices that line changing; it
      does not show the test checks the right thing. And Claude picks the lines.
    - **The old tests can be wrong too.** A test written by reading the code checks that the code does what it does. In item 2, 62 tests
      in `tests/test_printer.py` were rewritten in the same steps as the code they check.
    - **Real runs test the ordinary cases**, not the edges (the boundaries, the failures, the timing).
    - **A recording run would compare before and after**, but the Printer is not deterministic (see the last point).
  - **The review, one package at a time:**
    1. **Each test names the rule it guards**, from the Design Document, a config comment, the Lexicon, or a bug that was seen. A test that
       cannot name one checks the code's insides, not what it should do: rewrite it against a rule, or delete it.
    2. **Wes reviews the rules, not the code.** The test names and docstrings of a package, read as a list, should read as its spec. A rule
       Wes cares about that is missing from the list is untested. Claude cannot do this step alone: it would be checking its own reading
       of the code against its own reading of the code.
    3. **The edges come from each rule**, written down beside it: the boundaries (a score exactly at the bar, the first attempt, an empty
       room), the failures (a server down, a port gone, the cases in `Design Audit 01.md`), and the timing (a turn ending during a check).
       Then each edge gets a test.
    4. **The private reaches go** (47 in `tests/test_printer.py`, and the 18 of 66 test files that reach any): each is a sign the part's
       public interface is missing something.
  - **Then, maybe, a recording run as a regression test.** Its randomness comes from four places, and three can be pinned: whisper's
    text and the scorer's scores saved once from a real recording and replayed (no server), and the library draw on a seeded generator
    (the portent's text is not checked, only that a turn happened). The fourth, the threads (the Conductor's checks and the turns), can
    interleave differently from run to run, so the run would check what qualified and in what order, not the exact second. Untried;
    medium confidence.
  - **Where to start:** one package, to see whether the review is worth its cost before doing the rest.
  - **A known order bug, found 2026-11-27 in item 5:** three WordTagger tests in `tests/scoring/test_word_tagger.py`
    (`test_no_tagger_guesses_names_from_capitals_but_not_the_first_word`, `test_missing_nltk_data_is_reported_not_raised`,
    `test_missing_nltk_data_raises_in_strict_mode`) fail whenever `tests/test_printer_builder.py` runs before them, and pass in the
    suite's usual order, which hides it. Some test leaves state behind (most likely NLTK data loaded or its path set) that makes "no NLTK
    data" impossible to simulate. Not caused by item 5: it fails with item 5's new tests left out. Still failing on 2026-12-01 (`pytest tests/test_printer_builder.py
    tests/scoring/test_word_tagger.py`: 3 failed). Fix the leak; then run the suite in a
    shuffled order (for example `pytest -p random_order`, if added) to find any others.

- [ ] **12. The earlier audits' corrections were never all finished, and their boxes no longer say what is done** (raised by Wes,
  2026-11-27). *Principle:* "One source of truth": an audit is the list of what is left, and a list that is out of date misleads.
  - **What is open** (counted 2026-11-27):
    - `Design Audit 01.md` (Robust Testing) has no boxes; its table marks 10 rows "not tried".
    - `Design Audit 02.md` (Hardening TODO): 31 open boxes, 6 ticked (H2 to H29, and the smaller items at the end).
    - `Design Audit 03.md` (D1 to D12): 48 open boxes, 15 ticked (47 and 16 on 2026-12-01).
  - **Some are done and not ticked.** For example, D1.1 (`listening_to_portent.py --monitor` shows a blank page), D9.1 (the wiring rebuilt by
    hand in the dev scripts) and part of D2.5 (the dead constants `PASSAGES` and `NLTK_DATA`) were all fixed by item 2 of this audit.
  - **Some are the same problem as an item here.** For example, D9.2 and D9.3 (each model client has its own HTTP code; two ways to ask
    whether a server is up) are item 5, and D12.2 (shared small types in the wrong module) is item 8.
  - **The reconciliation:** each open box in 01 to 03 gets one of four marks, with Claude checking the code for each:
    1. **done:** ticked, with the date and the commit that did it;
    2. **part of item N here:** ticked over to that item, which gains anything it was missing;
    3. **still open:** stays, with its line numbers checked against today's code;
    4. **drop:** Wes's call only, with the reason written beside it.
  - **Already known for the reconciliation** (noted as items here closed them):
    - Item 5 (2026-11-27): D9.2 and D9.3 are done (one ModelComms per model; one "is it up?"). In 02, H27's `PING_TIMEOUT=5` is gone,
      and H26 (the HTTP calls honour proxy settings) is still true but now in one place, ModelComms, whose `requests` reads them too.
  - [x] **Also here (added 2026-11-28, Wes; done 2026-12-05):** rename `Eavesdropper` to `TranscriptionPipeline` (`src/pom/listening/eavesdropper.py`). Its job
    is the loop that turns sound into transcribed Takes (deck → cutter → whisper → splitter); "Eavesdropper" does not say what it does to
    what. Done at the rebuild after the Whisper Bakeoff (`documentation/testing/Whisper Bakeoff.md`), not before; "transcription" goes in
    the Lexicon then. The bakeoff is finished (2026-11-28, run 11's settings live on pom1), so the rename is no longer waiting on it.
    Done: the module is `transcription_pipeline.py`, its log line says "transcription pipeline: listening begins …" (the whitelist
    and `report_delays.py` follow; the script still reads older journals), and the Lexicon has "transcription". The two whisper
    bakeoff contestants had only their import and constructor lines changed, so they still run; their text is the record.
  - **Afterwards** this audit is the one list of what is left, and 01 to 03 are records.

- [ ] **13. Listening waits on scoring: hearing, whisper and the Scorer run one after another on one thread** (raised by Wes,
  2026-11-29, while looking for the said-to-printed delays; checked in the code). *Principles:* the Design Document's "The Printer fails
  toward speaking" (a fault "must never … leave the Printer deaf"); "one class, one job".
  - **The chain**, all on the Conductor's room thread, each a plain generator pulled by the next:
    1. The Conductor takes attempts from `HingeFinder.find()` (`conductor.py:220-221`).
    2. The HingeFinder takes what was heard from `TranscriptionPipeline.hear()`, cuts it into sentences, and scores each one with a request to the
       scorer model, then asks the BarKeeper (`hinge_finder.py:75-103`).
    3. The TranscriptionPipeline reads sound from the deck, feeds the RollingCutter, and runs a whisper round when one is due
       (`transcription_pipeline.py:170-205`).
  - **Consequence:** while a whisper round runs, and while every sentence it produced is scored, no sound is read. The microphone's own
    reader thread keeps recording into a buffer of `[listening] buffer_seconds` (10 s); once that is full the oldest sound is thrown
    away (`mic_deck.py:103-144`, the warning "sound is arriving faster than it is used"). Sound is heard late while the buffer fills,
    and lost once it is full. The stream clock counts only the sound read, so lost sound also puts the Printer's clock behind the room.
  - **Seen:** 8 stretches of lost sound on pom1 between 2026-11-19 and 2026-11-29 (6 on 11-19, 2 on 11-25), against 72 turns. The buffer
    caps the backlog at about 10 s, so this alone adds seconds, not the minutes of delay seen; medium-high confidence.
  - **Measured since** (2026-11-29, pom1's timing lines, `scripts/dev/pipeline/report_delays.py`): one scoring takes a median 1.1 s
    (26 scorings, longest 1.6 s); a whisper request about 1.9 s (longest 2.2 s); no sound was thrown away that evening. So each
    sentence holds the hearing for about a second, and a round with speech for about two more.
  - **How far behind the room, measured 2026-12-02** (pom1, 10:37 to 10:55, Wes talking to it; `report_delays.py` on the journal). Until
    the LogMuter's whitelist (`logmute_regex_whitelist`, 2026-12-01) the round lines were muted as repeats (on 2026-11-29 the journal
    kept 53 of about 2,000), so this is the first full record. While the room talks, the hearing falls behind, and the backlog reaches
    the buffer's limit:

    | Measure | Median | 90th percentile | Longest |
    |---|---|---|---|
    | Hearing behind the room (71 rounds) | 2.8 s | 6.9 s | 8.5 s |
    | Whisper request (74) | 2.4 s | 4.5 s | 5.2 s |
    | Scoring (95) | 1.3 s | 2.2 s | 3.0 s |

    - **Sound thrown away:** 2 stretches in 18 minutes, the backlog passing `buffer_seconds` (10 s). On the quieter evening of
      2026-11-29 there were none.
    - **Said to scoring**, the six turns: 4.3 to 18.5 s, growing over the session (12 to 14 s for the first turns, 16.7 and 18.5 s for
      the last two). The 10 s round and whisper's time account for about 12 s; the rest is the backlog.
    - **Said to printed:** 63 to 96 s, of which writing is 47 to 72 s, still the largest share.
    - **Caveat:** "behind" counts sound that was thrown away as waiting, so just after each of the 2 stretches it reads a little high.
      The median and the trend stand.
    - **Not yet measured:** a long, busy session (hours, a full room), where the backlog would have longer to build.
  - The Whisper Bakeoff ran the hearing with no Scorer behind it, so its delays leave this out.
  - **When:** with item 12's rebuild of the listening side (the `TranscriptionPipeline` rename), not before.

## Small, real bugs (not design problems)

Found along the way; each is a real bug too small to be a design item above.

- [x] The monitor's turns table runs off the side of a narrow phone screen (seen at 340 px wide, 2026-11-27, while fixing the service
  lights' wrapping): the page scrolls sideways. The service-lights line wraps now; the table does not. **Not reproduced, 2026-12-05**:
  Wes found the turns table whole on an iPhone and at very narrow widths in the browser's developer view. What was too small on a phone
  was the chart, which shrank with the screen; it now keeps `[chart] screen_height_pixels` and scrolls sideways (see CHANGELOG).

## What the reviewers found sound

- **Injection and imports:** parts are handed in, not reached for; no module outside `config.py` reads the config; the imports run one
  way with no cycles.
- **Settings:** the settings hand-off (one `defaults.py`, each class handed its section) and its validation.
- **Clocks:** handed in as `clock=` consistently.
- **Lifecycles:** `start`/`stop` for threads and `close` for resources, across the code.
- **The conductor and the bar:** the Conductor's floor logic, the Turn as a context manager, and the BarKeeper/Bar split.
- **Shared state:** the classes built to hold it (FloorKeeper, BarKeeper, TurnHistory, ChartNotebook, StatusBoard, LogMuter) each have
  one lock and return copies.
- **The serial port:** uses pyserial's own flow control.
- **Command lines:** use argparse.
- **Tests:** each class has its own test file, and 48 of 66 test files reach no private attribute.
