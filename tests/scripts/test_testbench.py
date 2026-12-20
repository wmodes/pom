"""Smoke tests for the testbenches in scripts/dev/: each one starts, and the ones that need no server do their job."""
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TESTBENCHES = ["scripts/dev/listening/cut_speech_into_hinges.py", "scripts/dev/listening/split_whisper_tracks.py", "scripts/dev/listening/listen_to_room.py",
               "scripts/dev/scoring/score_typed_sentences.py", "scripts/dev/scoring/score_typed_lines.py",
               "scripts/dev/writing/write_portent_from_hinge.py",
               "scripts/dev/pipeline/listening_to_portent.py", "scripts/dev/monitor/serve_fake_turns.py",
               "scripts/dev/printing/format_text_for_typewriter.py",
               "scripts/dev/printing/type_text_on_typewriter.py", "scripts/dev/qualifying/replay_scores_through_bar.py",
               "scripts/dev/qualifying/report_score_percentiles.py", "scripts/dev/library/circulation.py",
               "scripts/dev/library/sample.py", "scripts/dev/printing/print_boot_slip.py"]


def run(script, *args, env=None):
    return subprocess.run([sys.executable, str(ROOT / script), *args], capture_output=True, text=True, timeout=120,
                          env={**os.environ, **(env or {})}, stdin=subprocess.DEVNULL)


@pytest.mark.parametrize("script", TESTBENCHES)
def test_every_testbench_starts_and_shows_its_help(script):
    result = run(script, "--help")
    assert result.returncode == 0 and "usage" in result.stdout.lower(), result.stderr


def test_the_sort_testbench_sorts_whispers_text():
    result = run("scripts/dev/listening/split_whisper_tracks.py", "(dog barks) Hello there. [BLANK_AUDIO]")
    assert result.stdout.splitlines() == ["words:     Hello there.", "kind:      speech", "room tone: (dog barks)"]


def test_the_sort_testbench_can_treat_the_text_as_coming_without_the_voice_detector():
    result = run("scripts/dev/listening/split_whisper_tracks.py", "--lyrics-only", "hello ♪ la la ♪ there")
    assert result.stdout.splitlines() == ["words:     la la", "kind:      lyrics", "room tone: (none)"]


def test_the_sort_testbench_reads_standard_input_too():
    result = subprocess.run([sys.executable, str(ROOT / "scripts/dev/listening/split_whisper_tracks.py")], input="[Music] and then we left",
                            capture_output=True, text=True, timeout=60)
    assert "words:     and then we left" in result.stdout and "[Music]" in result.stdout


def test_the_circulation_testbench_reports_the_printers_own_draw_odds():
    result = run("scripts/dev/library/circulation.py")
    assert result.returncode == 0 and "holdings" in result.stdout and "odds vs flat" in result.stdout, result.stderr


def test_the_circulation_testbench_checks_the_circulation_file_it_is_given(tmp_path):
    mostly_aphorisms = tmp_path / "circulation.json"
    mostly_aphorisms.write_text('{"shelves": {"aphorism": {"share": 100.0, "holdings": {}}}}', encoding="utf-8")
    result = run("scripts/dev/library/circulation.py", "--circulation", str(mostly_aphorisms))
    table = result.stdout.split("odds vs flat", 1)[1].splitlines()[1].split()       # the first shelf in the table, the largest share
    assert result.returncode == 0 and table[0] == "aphorism" and float(table[1].rstrip("%")) > 80, result.stdout


def test_the_score_testbench_says_so_when_the_scorer_model_is_not_answering():
    result = run("scripts/dev/scoring/score_typed_sentences.py", "Hello there.", env={"POM_SCORER_URL": "http://127.0.0.1:9/v1/chat/completions"})
    assert result.returncode == 0 and "NOT answering" in result.stdout and "unscored" in result.stdout


def test_the_typed_line_testbench_says_so_when_the_scorer_model_is_not_answering():
    result = run("scripts/dev/scoring/score_typed_lines.py", "Hello there.", env={"POM_SCORER_URL": "http://127.0.0.1:9/v1/chat/completions"})
    assert result.returncode == 0 and "NOT answering" in result.stdout and "silence" in result.stdout
    assert "Hello there" not in result.stdout          # what was typed is not echoed back


def test_the_hear_testbench_stops_politely_when_whisper_is_not_answering():
    result = run("scripts/dev/listening/listen_to_room.py", "--wav", "nothing.wav", env={"POM_WHISPER_URL": "http://127.0.0.1:9"})
    assert result.returncode != 0 and "not answering" in (result.stdout + result.stderr)


def test_the_whole_pipeline_testbench_stops_politely_when_whisper_is_not_answering():
    result = run("scripts/dev/pipeline/listening_to_portent.py", "--mac-mic", env={"POM_WHISPER_URL": "http://127.0.0.1:9"})
    assert result.returncode != 0 and "whisper-server is not answering" in (result.stdout + result.stderr)


def test_the_whole_pipeline_testbench_wants_one_sound_source_only():
    result = run("scripts/dev/pipeline/listening_to_portent.py", "--wav", "a.wav", "--mac-mic")
    assert result.returncode != 0 and "not both" in (result.stdout + result.stderr)


def load_script(relative):
    """A testbench script as a module, so a test can call what it builds with (its `main` runs only from the command line)."""
    import importlib.util
    spec = importlib.util.spec_from_file_location(Path(relative).stem, ROOT / relative)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TestTheWholePipelineTestbenchIsThePrinter:
    """It builds the Printer through the PrinterBuilder, so it cannot drift from it: these build it with no server, as the Printer's own tests do."""

    @staticmethod
    def built(tmp_path, *argv, config_text=""):
        from pom.bookkeeper import Bookkeeper
        from pom.config import Config
        script = load_script("scripts/dev/pipeline/listening_to_portent.py")
        path = tmp_path / "pom.toml"
        path.write_text(config_text, encoding="utf-8")
        args = script.make_parser().parse_args(["--config", str(path), *argv])
        seen = []
        builder = script.make_builder(args, Config.load(path, environ={}), Bookkeeper(), seen.append, lambda attempt, result: None)
        return builder, seen

    def test_it_types_on_the_screen_and_runs_the_real_conductor(self, tmp_path):
        from pom.conductor import Conductor
        from pom.printing import ConsoleTerminal
        builder, _ = self.built(tmp_path, "--wav", "a.wav", "--speed", "6")
        printer = builder.printer
        assert isinstance(printer.terminal, ConsoleTerminal) and isinstance(printer.conductor, Conductor)
        assert builder.options.wav == "a.wav" and builder.options.speed == 6.0 and printer.parts["keyboard"] is None

    def test_the_site_runs_only_with_monitor_whatever_the_config_says(self, tmp_path):
        on = '[monitor]\nenabled = true\npassword = "pw"\n'
        assert self.built(tmp_path, "--wav", "a.wav", config_text=on)[0].printer.site is None
        assert self.built(tmp_path, "--wav", "a.wav", "--monitor", config_text=on)[0].printer.site is not None

    def test_each_attempt_reaches_its_watcher_after_the_printer_counts_it(self, tmp_path):
        from types import SimpleNamespace
        builder, seen = self.built(tmp_path, "--wav", "a.wav")
        attempt = SimpleNamespace(text="a fish this big", score=6.0, bar=5.0, heard_at=3.0, is_hinge=False)
        builder.note(attempt)
        assert seen == [attempt] and builder.status_now().attempts_heard == 1


class TestTheScoringTestbenchesBuildThroughThePrinterBuilder:
    """What they build with their flags, with no server (the scorer is asked only when a line is scored)."""

    @staticmethod
    def config(tmp_path):
        from pom.config import Config
        path = tmp_path / "pom.toml"
        path.write_text("", encoding="utf-8")
        return Config.load(path, environ={})

    def test_typed_sentences_take_min_scores_from_the_command_line(self, tmp_path):
        script = load_script("scripts/dev/scoring/score_typed_sentences.py")
        scorer, bar_keeper, client, take_cutter = script.build(self.config(tmp_path), 7)
        assert bar_keeper.qualifying.min_scores == 7 and scorer._scorer_model_client is client

    def test_typed_lines_take_the_bar_multiplier_and_influence_from_the_command_line(self, tmp_path):
        from types import SimpleNamespace
        script = load_script("scripts/dev/scoring/score_typed_lines.py")
        args = SimpleNamespace(bar=3.5, multiplier=2.5, bar_influence=0.4)
        scorer, bar_keeper, typed, client, multiplier, bar_influence = script.build(self.config(tmp_path), args)
        assert bar_keeper.qualifying.starting_bar == 3.5 and typed.qualifying.typed_lines_score_multiplier == 2.5
        assert (multiplier, bar_influence) == (2.5, 0.4) and typed._scorer is scorer


def test_the_hear_testbench_builds_the_printers_own_room_on_the_recording(tmp_path):
    from types import SimpleNamespace
    from pom.config import Config
    from pom.listening import WavDeck
    script = load_script("scripts/dev/listening/listen_to_room.py")
    path = tmp_path / "pom.toml"
    path.write_text("", encoding="utf-8")
    builder = script.make_builder(SimpleNamespace(config=str(path), wav="a.wav", speed=6.0), Config.load(path, environ={}))
    deck = builder.make_deck()
    assert isinstance(deck, WavDeck) and builder.options.speed == 6.0


def test_the_boot_slip_testbench_types_the_slip_on_the_screen():
    result = run("scripts/dev/printing/print_boot_slip.py", "--fast", "--no-network")
    assert result.returncode == 0 and "--- all typed" in result.stdout and "127.0.0.1" in result.stdout, result.stderr


def test_the_boot_slip_testbench_fills_in_the_address_it_is_given():
    result = run("scripts/dev/printing/print_boot_slip.py", "--fast", "--address", "10.41.0.1")
    assert result.returncode == 0 and "LINE 1 ....... 10.41.0.1" in result.stdout, result.stderr


class TestTheBootSlipTestbenchIsThePrintersBootSlip:
    """It asks the PrinterBuilder for the Printer's own BootSlipper, so it cannot drift from it."""

    @staticmethod
    def built(tmp_path, *argv):
        from pom.config import Config
        script = load_script("scripts/dev/printing/print_boot_slip.py")
        path = tmp_path / "pom.toml"
        path.write_text("", encoding="utf-8")
        args = script.make_parser().parse_args(["--config", str(path), *argv])
        return script.make_builder(args, Config.load(path, environ={}))

    def test_it_types_on_the_screen_and_on_a_port_when_given_one(self, tmp_path):
        from pom.printing import ConsoleTerminal, TerminalPort
        assert isinstance(self.built(tmp_path).boot_slipper._terminal, ConsoleTerminal)
        on_port = self.built(tmp_path, "--port", "/dev/does-not-exist")
        assert type(on_port.boot_slipper._terminal) is TerminalPort and on_port.config.terminal.port == "/dev/does-not-exist"   # not the console (a subclass)

    def test_its_parts_are_the_builders(self, tmp_path):
        builder = self.built(tmp_path, "--no-network")
        slipper = builder.boot_slipper
        assert slipper._floor is builder.floor and slipper._formatter is builder.formatter and builder.address_finder.find() == []


def test_the_cut_testbench_cuts_at_the_configs_longest_clip(tmp_path):
    config = tmp_path / "pom.toml"
    config.write_text("[listening]\nmax_clip_words = 3\n", encoding="utf-8")
    from_config = run("scripts/dev/listening/cut_speech_into_hinges.py", "--config", str(config), "a long run of words with no punctuation")
    given = run("scripts/dev/listening/cut_speech_into_hinges.py", "--config", str(config), "--max-words", "4", "a long run of words with no punctuation")
    assert [line.split(None, 2)[2] for line in from_config.stdout.splitlines()] == ["a long run", "of words with", "no punctuation"], from_config.stderr
    assert given.stdout.splitlines()[0].endswith("a long run of"), given.stderr


def test_the_sampling_testbench_draws_the_same_pulls_for_the_same_seed():
    first, second = (run("scripts/dev/library/sample.py", "--seed", "11", "--pulls", "2") for _ in range(2))
    assert first.returncode == 0 and "pull 1" in first.stdout and first.stdout == second.stdout, first.stderr


def test_the_fake_turn_site_serves_its_feed_and_exits():
    result = run("scripts/dev/monitor/serve_fake_turns.py", "--check")
    assert result.returncode == 0 and "the site answered: 5 turns" in result.stdout, result.stderr


def test_the_whole_pipeline_testbench_wants_a_password_for_the_monitor(tmp_path):
    config = tmp_path / "pom.toml"
    config.write_text("[monitor]\npassword = \"\"\n", encoding="utf-8")
    result = run("scripts/dev/pipeline/listening_to_portent.py", "--monitor", "--config", str(config), "--wav", "nothing.wav")
    assert result.returncode != 0 and "--monitor needs a password" in (result.stdout + result.stderr)


def test_the_monitor_flag_is_offered():
    result = run("scripts/dev/pipeline/listening_to_portent.py", "--help")
    assert "--monitor" in result.stdout and "--config" in result.stdout


def test_the_format_testbench_indents_a_quote_and_wraps_to_the_width():
    text = 'Say it:\n```\n"Go now."\n```\nDone.'
    result = run("scripts/dev/printing/format_text_for_typewriter.py", "--width", "30", "--indent", "4", "--feeds", "1", text)
    assert result.returncode == 0
    lines = result.stdout.splitlines()
    assert lines[1:6] == ["Say it:", "", '    "Go now."', "", "Done."]
    assert "5 lines" in lines[-1] and "1 line feeds after" in lines[-1]


def test_the_format_testbench_takes_the_wheels_pitch_from_the_command_line():
    result = run("scripts/dev/printing/format_text_for_typewriter.py", "--cpi", "12", "word")
    assert result.stdout.splitlines()[0] == "---------|" * 7 + "--------"


def test_the_format_testbench_swaps_the_composed_characters_unless_told_to_keep_them():
    swapped = run("scripts/dev/printing/format_text_for_typewriter.py", "a `b` ~ c < d").stdout.splitlines()
    kept = run("scripts/dev/printing/format_text_for_typewriter.py", "--keep", "`~", "a `b` ~ c < d").stdout.splitlines()
    ascii_wheel = run("scripts/dev/printing/format_text_for_typewriter.py", "--ascii-wheel", "a `b` ~ c < d").stdout.splitlines()
    assert swapped[1] == "a 'b' - c < d" and kept[1] == "a `b` ~ c < d" and ascii_wheel[1] == "a `b` ~ c < d"


def test_the_type_testbench_types_the_formatted_text_on_the_screen():
    result = run("scripts/dev/printing/type_text_on_typewriter.py", "--fast", "Say it:\n```\n\"Go.\"\n```\nDone.")
    assert result.returncode == 0
    assert 'Say it:\n\n    "Go."\n\nDone.' in result.stdout and "all typed" in result.stdout


def test_the_type_testbench_says_so_when_the_real_port_will_not_open():
    result = run("scripts/dev/printing/type_text_on_typewriter.py", "--fast", "--port", "/dev/does-not-exist", "Hello")
    assert result.returncode == 0 and "NOT all typed" in result.stdout and "would not open" in result.stdout


def test_the_type_testbench_throws_away_keys_typed_before_the_portent_ends():
    result = subprocess.run([sys.executable, str(ROOT / "scripts/dev/printing/type_text_on_typewriter.py"), "--fast", "--reply", "1", "Hello"],
                            input="typed over the portent\n", capture_output=True, text=True, timeout=60)
    assert "nothing typed back" in result.stdout


def test_the_type_testbench_returns_a_line_typed_after_the_portent():
    import time
    process = subprocess.Popen([sys.executable, str(ROOT / "scripts/dev/printing/type_text_on_typewriter.py"), "--fast", "--reply", "20", "Hello"],
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
    time.sleep(3)                                            # the portent is typed (fast) long before this
    output, _ = process.communicate("a reply\n", timeout=60)
    assert "typed back: 'a reply'" in output


def test_the_replay_testbench_takes_the_bar_percentile_from_its_flag(tmp_path):
    """A low bar percentile sits the bar low, so more of the same scores stand above it than at a high one."""
    scores = tmp_path / "scores.csv"
    scores.write_text("seconds_into_recording,score\n" + "".join(f"{i * 10},{1 + (i * 7) % 8}\n" for i in range(120)), encoding="utf-8")

    def qualified(percentile):
        result = run("scripts/dev/qualifying/replay_scores_through_bar.py", "--scores", str(scores), "--influence", "1",
                     "--bar-percentile", str(percentile))
        assert result.returncode == 0, result.stderr
        return int(result.stdout.strip().splitlines()[-1].split()[1])           # the "qualified" column of the one row

    assert qualified(5) > qualified(100)


def test_the_replay_testbench_takes_the_anchor_from_its_flags(tmp_path):
    """Steady middling scores under ticks at 9 sit the bar near 9; under ticks at 1, or with no ticks at all, they do not."""
    scores = tmp_path / "scores.csv"
    scores.write_text("seconds_into_recording,score\n" + "".join(f"{i * 10},5\n" for i in range(240)), encoding="utf-8")

    def mean_bar(*flags):
        result = run("scripts/dev/qualifying/replay_scores_through_bar.py", "--scores", str(scores), "--influence", "1", *flags)
        assert result.returncode == 0, result.stderr
        return float(result.stdout.strip().splitlines()[-1].split()[6])          # the "bar mean" column of the one row

    high = mean_bar("--anchor-score", "9", "--anchor-interval-minutes", "0.5")
    low = mean_bar("--anchor-score", "1", "--anchor-interval-minutes", "0.5")
    none = mean_bar("--anchor-score", "9", "--anchor-interval-minutes", "1000000")
    assert high > low and high > none


def test_the_replay_testbench_can_ask_where_the_bar_sits_after_the_room_goes_quiet(tmp_path):
    """A steady room of 8s, then an hour of quiet: with ticks the bar has settled at the anchor, without them it is still at the room's level."""
    scores = tmp_path / "scores.csv"
    scores.write_text("seconds_into_recording,score\n" + "".join(f"{i * 10},8\n" for i in range(60)), encoding="utf-8")

    def after_an_hour(interval):
        result = run("scripts/dev/qualifying/replay_scores_through_bar.py", "--scores", str(scores), "--influence", "1", "--anchor-score", "5",
                     "--anchor-interval-minutes", interval, "--after-silence-minutes", "0", "--after-silence-minutes", "60")
        assert result.returncode == 0, result.stderr
        return [float(value) for value in result.stdout.strip().splitlines()[-1].split()[1:]]       # the +0m and +60m columns

    on, off = after_an_hour("1"), after_an_hour("1000000")
    assert on[0] == pytest.approx(off[0], abs=0.15) and 7.5 < off[0] < 8.1                                    # right after the room, ticks have changed the bar hardly at all
    assert on[1] == pytest.approx(5.0, abs=0.05) and off[1] == pytest.approx(off[0], abs=0.01)              # an hour on: settled at the anchor, or frozen where it was


def test_the_replay_testbench_begins_its_stream_at_zero(tmp_path):
    """Dull scores from ten seconds in: with the ticks running from time 0 the bar has settled toward the anchor by the end of half an hour."""
    scores = tmp_path / "scores.csv"
    scores.write_text("seconds_into_recording,score\n" + "".join(f"{10 + i * 10},3\n" for i in range(180)), encoding="utf-8")
    result = run("scripts/dev/qualifying/replay_scores_through_bar.py", "--scores", str(scores), "--influence", "1", "--anchor-score", "5",
                 "--anchor-interval-minutes", "1")
    assert result.returncode == 0, result.stderr
    row = result.stdout.strip().splitlines()[-1].split()
    first, last = float(row[5]), float(row[7])                                       # the "bar first" and "bar last" columns
    assert first == pytest.approx(6.8, abs=0.05) and last < 5.4


def test_the_replay_testbench_replays_interactive_mode_each_way(tmp_path):
    """An hour of a room that scores 4s and 6s, with interactive mode on: today's way creeps the bar up, A holds it at the starting bar, and B
    feeds the bar exactly as interactive mode off does while qualifying many more."""
    scores = tmp_path / "scores.csv"
    scores.write_text("seconds_into_recording,score\n" + "".join(f"{i * 5},{4 if i % 2 else 6}\n" for i in range(720)), encoding="utf-8")
    result = run("scripts/dev/qualifying/replay_scores_through_bar.py", "--scores", str(scores), "--interactive", "--every-minutes", "20")
    assert result.returncode == 0, result.stderr
    rows = {line.split()[0]: line.split()[1:] for line in result.stdout.strip().splitlines()[-4:]}
    assert list(rows) == ["off", "today", "A", "B"]
    bars = {way: [float(value) for value in row[2:]] for way, row in rows.items()}         # 0m, 20m, 40m and the end
    qualified = {way: int(row[0]) for way, row in rows.items()}
    assert bars["today"][-1] > bars["today"][0] + 1.0 and bars["today"] == sorted(bars["today"])
    assert bars["A"] == [bars["A"][0]] * len(bars["A"])
    assert bars["B"] == bars["off"] and qualified["B"] > qualified["off"]


def test_every_script_that_builds_a_bookkeeper_follows_the_projects_strict_and_debug_settings():
    """POM_STRICT and POM_DEBUG reach the testbenches as they reach the Printer: through the config, into the one Bookkeeper (Design Audit 04 item 4)."""
    import re
    for path in sorted((ROOT / "scripts" / "dev").rglob("*.py")):
        text = path.read_text(encoding="utf-8")
        for call in re.findall(r"Bookkeeper\([^)]*\)", text):
            assert "strict=config.strict" in call, f"{path.relative_to(ROOT)}: {call}"
        for call in re.findall(r"\.set_up\([^\n]*", text):
            assert "debug=config.debug" in call, f"{path.relative_to(ROOT)}: {call}"


def test_the_debug_setting_shows_a_testbenchs_debug_lines():
    shown = run("scripts/dev/library/circulation.py", env={"POM_DEBUG": "1"})
    hidden = run("scripts/dev/library/circulation.py", env={"POM_DEBUG": "0"})
    assert shown.returncode == 0 and hidden.returncode == 0, shown.stderr + hidden.stderr
    debug_lines = lambda result: [line for line in (result.stdout + result.stderr).splitlines() if line.startswith("DEBUG ")]
    assert debug_lines(shown) and not debug_lines(hidden)


def test_the_oracle_testbench_waits_on_the_oracles_own_model_comms(monkeypatch):
    """write_portent_from_hinge.py --model starts a llama-server and waits on it the Printer's way: through the builder's oracle_comms."""
    import importlib.util
    from types import SimpleNamespace
    from pom.config import Config
    spec = importlib.util.spec_from_file_location("write_portent_from_hinge", ROOT / "scripts" / "dev" / "writing" / "write_portent_from_hinge.py")
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    waited_on = []
    monkeypatch.setattr(bench, "start_server", lambda model, comms: waited_on.append(comms) or SimpleNamespace(terminate=lambda: None, wait=lambda timeout=None: None))
    monkeypatch.setattr("builtins.input", lambda prompt="": (_ for _ in ()).throw(EOFError()))
    monkeypatch.setattr(sys, "argv", ["write_portent_from_hinge.py", "--model", "some.gguf"])
    monkeypatch.setattr(bench.Bookkeeper, "set_up", lambda self, *a, **k: None)      # leave the test's log alone
    bench.main()
    assert len(waited_on) == 1 and waited_on[0].address == Config.load(bench.CONFIG_PATH).oracle.url
