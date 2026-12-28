"""Tests for pom.printer: the entry point builds every part from one Config, and runs the Conductor.

Nothing here contacts a server or opens a microphone or a port: `build_printer` is plain construction, and what runs is faked.
"""
import base64
import logging
import signal
from pathlib import Path

import pytest

from pom.bookkeeper.bookkeeper import Bookkeeper
from pom.bookkeeper.log_muter import LogMuter
from pom import printer as printer_module
from pom import printer_builder as builder_module
from pom.config import Config
from pom.conductor import BootSlipper, Conductor, FloorKeeper, KeyboardWatcher, TurnTaker
from pom.listening import MicDeck
from pom.monitor import MonitorSite
from pom.printer import build_printer, parse_options
from pom.printer_builder import Options, Printer, PrinterBuilder
from pom.printing import ConsoleTerminal, TerminalPort
from pom.scoring import ScorerWarmer
from pom.modelcomms import ModelComms
from pom.vocabulary import MonitorLight

ROOT = Path(__file__).resolve().parents[1]


def config_from(tmp_path, text=""):
    path = tmp_path / "pom.toml"
    path.write_text(text, encoding="utf-8")
    return Config.load(path, environ={})


def build(tmp_path, text="", **options):
    return build_printer(config_from(tmp_path, text), Options(**options))


def builder(tmp_path, text="", **options):
    """The PrinterBuilder, for a test that asks for a part or calls one of the Printer's own handlers (`make_room`, `note`, `status_now`)."""
    return PrinterBuilder(config_from(tmp_path, text), Options(**options))


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Building must contact nothing."""
    def refuse(*args, **kwargs):
        raise AssertionError("building the Printer touched the network")
    monkeypatch.setattr("urllib.request.urlopen", refuse)
    monkeypatch.setattr("requests.sessions.Session.request", refuse)      # every ModelComms request goes through requests


@pytest.fixture(autouse=True)
def a_sound_card_is_there(monkeypatch):
    """Most tests build a room and do not care which microphone it is: stand in for a lookup that found a card, as on the Pi (this Mac has no arecord).
    A test that cares sets its own stand-in for the finder."""
    class FoundCard:
        found = True

        def __init__(self, listening, bookkeeper=None):
            pass

        def resolve(self, device):
            return "plughw:CARD=Test,DEV=0"
    monkeypatch.setattr(builder_module, "CaptureCardFinder", FoundCard)


class TestTheWiring:
    def test_every_part_is_built_and_joined_in_a_conductor(self, tmp_path):
        p = build(tmp_path, '[terminal]\nmode = "none"\n')
        assert isinstance(p, Printer) and isinstance(p.conductor, Conductor) and isinstance(p.floor, FloorKeeper)
        assert isinstance(p.parts["turn_taker"], TurnTaker)
        for name in ("whisper", "scorer", "bar_keeper", "selector", "writer", "formatter", "notebook", "monitor"):
            assert p.parts[name] is not None

    def test_the_conductor_and_the_page_are_handed_the_builders_own_handlers(self, tmp_path):
        """The tests below call the builder's `make_room`, `note`, `status_now` and clock; this is what makes those the Printer's own."""
        b = builder(tmp_path, '[terminal]\nmode = "none"\n[monitor]\nenabled = true\npassword = "pw"\n')
        p = b.printer
        assert p.conductor._room_factory == b.make_room and p.conductor._on_attempt == b.note
        assert p.site._status_source == b.status_now and p.site._stream_now == b.timekeeper.now

    def test_the_scorers_warm_up_is_built_on_the_printers_own_scorer_and_asks_the_scorers_address(self, tmp_path, monkeypatch):
        asked = []
        monkeypatch.setattr(ModelComms, "health", lambda comms: asked.append(comms.address) or MonitorLight.UP)
        p = build(tmp_path, '[scorer]\nurl = "http://127.0.0.1:9123/v1/chat/completions"\n')
        warmer = p.parts["warmer"]
        assert isinstance(warmer, ScorerWarmer) and warmer._scorer is p.parts["scorer"] and p._warmer is warmer
        assert warmer._server_answers() is True and asked == ["http://127.0.0.1:9123/v1/chat/completions"]
        assert warmer.warmed is False                      # building contacts no server: nothing has been started

    def test_the_conductor_settings_reach_the_floor_and_the_turn_taker(self, tmp_path):
        config = config_from(tmp_path, "[conductor]\nwriting_seconds = 500\nprinting_seconds = 400\nrecovering_seconds = 7\nfreshness_seconds = 99\n"
                                       "write_attempts = 2\nwrite_pause_seconds = 4\nwrite_budget_seconds = 450\nprint_pause_seconds = 3\n"
                                       "restart_pause_seconds = 8\ncheck_seconds = 0.5\n")
        p = build_printer(config, Options())
        floor, taker, conductor = p.floor, p.parts["turn_taker"], p.conductor
        assert floor.conductor is config.conductor
        assert taker.conductor is config.conductor and taker.oracle is config.oracle
        assert conductor.conductor_settings is config.conductor

    def test_the_oracles_own_timeout_is_what_one_write_attempt_is_allowed(self, tmp_path):
        assert build(tmp_path, "[oracle]\ntimeout = 123\n[conductor]\nwriting_seconds = 999\n").parts["turn_taker"].oracle.timeout == 123.0

    def test_the_bar_keeper_and_scorer_are_shared_by_every_room_that_is_built(self, tmp_path):
        b = builder(tmp_path, '[terminal]\nmode = "none"\n')
        p = b.printer
        finder1, ears1 = b.make_room()
        finder2, ears2 = b.make_room()
        assert finder1 is not finder2 and ears1 is not ears2                              # a fresh room each time
        assert finder1._bar_keeper is finder2._bar_keeper is p.parts["bar_keeper"]          # the same memory of the room's scores
        assert finder1._scorer is finder2._scorer is p.parts["scorer"]
        assert ears1._deck is not ears2._deck and isinstance(ears1._deck, MicDeck)

    def test_the_microphone_is_looked_up_each_time_a_room_is_built_and_the_settings_reach_the_finder(self, tmp_path, monkeypatch):
        opened, asked = [], []

        class StandInFinder:
            def __init__(self, listening, bookkeeper=None):
                asked.append(("timeout", listening.device_lookup_seconds))

            found = True

            def resolve(self, device):
                asked.append(("resolve", device))
                return f"found-{len(asked)}"

        class StandInDeck:
            def __init__(self, device, listening, heard=None, bookkeeper=None):
                opened.append((device, listening.buffer_seconds))

        monkeypatch.setattr(builder_module, "CaptureCardFinder", StandInFinder)
        monkeypatch.setattr(builder_module, "MicDeck", StandInDeck)
        b = builder(tmp_path, '[listening]\ndevice = "auto"\ndevice_lookup_seconds = 7\nbuffer_seconds = 3\n[terminal]\nmode = "none"\n')
        p = b.printer
        b.make_room()
        b.make_room()
        assert asked[0] == ("timeout", 7.0)                                          # the lookup's patience is the setting
        assert [a for a in asked if a[0] == "resolve"] == [("resolve", "auto")] * 2   # asked about the setting, once for each room
        assert opened == [("found-2", 3.0), ("found-3", 3.0)]                        # the deck gets what the finder answered, not the setting

    def test_the_gain_is_set_from_the_settings_for_the_found_microphone_before_each_deck_opens(self, tmp_path, monkeypatch):
        events = []

        class StandInFinder:
            def __init__(self, listening, bookkeeper=None):
                pass

            found = True

            def resolve(self, device):
                return "plughw:CARD=Found,DEV=0"

        class StandInSetter:
            def __init__(self, listening, bookkeeper=None):
                events.append(("made", listening.microphone_gain_db))

            def set_for(self, device):
                events.append(("gain", device))
                return False                                  # a failure only warns: the deck still opens

        class StandInDeck:
            def __init__(self, device, listening, heard=None, bookkeeper=None):
                events.append(("deck", device))

        monkeypatch.setattr(builder_module, "CaptureCardFinder", StandInFinder)
        monkeypatch.setattr(builder_module, "MicrophoneGainSetter", StandInSetter)
        monkeypatch.setattr(builder_module, "MicDeck", StandInDeck)
        b = builder(tmp_path, '[listening]\nmicrophone_gain_db = 30\n[terminal]\nmode = "none"\n')
        b.printer
        b.make_room()
        b.make_room()
        assert events == [("made", 30.0), ("gain", "plughw:CARD=Found,DEV=0"), ("deck", "plughw:CARD=Found,DEV=0"),
                          ("gain", "plughw:CARD=Found,DEV=0"), ("deck", "plughw:CARD=Found,DEV=0")]

    def test_sound_arriving_from_the_microphone_posts_the_mic_light_to_the_board(self, tmp_path, monkeypatch):
        decks = []

        class StandInDeck:
            def __init__(self, device, listening, heard=None, bookkeeper=None):
                self.heard = heard
                decks.append(self)

        monkeypatch.setattr(builder_module, "MicDeck", StandInDeck)
        b = builder(tmp_path, '[monitor]\nmic_down_after_seconds = 5\n[terminal]\nmode = "none"\n')
        p = b.printer
        assert p.parts["board"].lights()["mic"] is MonitorLight.DOWN                      # nothing has been heard yet
        b.make_room()
        decks[0].heard()                                                           # what the real deck does for each frame
        assert p.parts["board"].lights()["mic"] is MonitorLight.UP

    def test_the_mic_light_goes_down_when_the_sound_stops_for_the_time_in_the_settings(self, tmp_path, monkeypatch):
        decks, now = [], [1000.0]

        class StandInDeck:
            def __init__(self, device, listening, heard=None, bookkeeper=None):
                self.heard = heard
                decks.append(self)

        monkeypatch.setattr(builder_module, "MicDeck", StandInDeck)
        monkeypatch.setattr("pom.monitor.status_board.time.monotonic", lambda: now[0])
        b = builder(tmp_path, '[monitor]\nmic_down_after_seconds = 7\n[terminal]\nmode = "none"\n')
        p = b.printer
        p.parts["board"]._clock = lambda: now[0]
        b.make_room()
        decks[0].heard()
        now[0] += 7.0
        assert p.parts["board"].lights()["mic"] is MonitorLight.UP
        now[0] += 0.5
        assert p.parts["board"].lights()["mic"] is MonitorLight.DOWN

    def test_the_servers_and_printer_lights_last_for_the_service_setting(self, tmp_path):
        p = build(tmp_path, '[monitor]\nservice_down_after_seconds = 77\n[terminal]\nmode = "console"\n')
        assert p.parts["board"]._down_after["printer"] == 77.0 and p.parts["board"]._down_after["whisper"] == 77.0

    def test_a_model_that_is_still_loading_shows_waiting_and_each_model_is_asked_through_its_own_model_comms(self, tmp_path, monkeypatch):
        asked = []
        monkeypatch.setattr(ModelComms, "health", lambda comms: asked.append(comms.address) or MonitorLight.WAITING)
        p = build(tmp_path, '[scorer]\nurl = "http://127.0.0.1:1/score"\n[oracle]\nurl = "http://127.0.0.1:2/write"\n[listening]\nwhisper_url = "http://127.0.0.1:3"\n'
                            '[terminal]\nmode = "none"\n')
        p.parts["poller"].poll_once()
        lights = p.parts["board"].lights()
        assert (lights["scorer"], lights["oracle"], lights["whisper"], lights["printer"]) == (MonitorLight.WAITING, MonitorLight.WAITING, MonitorLight.WAITING, MonitorLight.NONE)
        assert sorted(asked) == ["http://127.0.0.1:1/score", "http://127.0.0.1:2/write", "http://127.0.0.1:3"]

    def test_a_recording_has_no_mic_light(self, tmp_path):
        p = build(tmp_path, '[terminal]\nmode = "none"\n', wav="whatever.wav")
        assert "mic" not in p.parts["board"].lights() and list(p.parts["board"].lights()) == ["whisper", "scorer", "oracle", "printer"]

    def test_with_no_sound_card_found_no_deck_is_opened_and_the_room_is_not_built(self, tmp_path, monkeypatch):
        from pom.conductor import NoSoundSource
        opened = []

        class StandInFinder:
            found = False

            def __init__(self, listening, bookkeeper=None):
                pass

            def resolve(self, device):
                return device

        class StandInDeck:
            def __init__(self, device, listening, heard=None, bookkeeper=None):
                opened.append(device)

        monkeypatch.setattr(builder_module, "CaptureCardFinder", StandInFinder)
        monkeypatch.setattr(builder_module, "MicDeck", StandInDeck)
        b = builder(tmp_path, '[listening]\ndevice = "auto"\n[terminal]\nmode = "none"\n')
        p = b.printer
        with pytest.raises(NoSoundSource):
            b.make_room()
        assert opened == []                                                          # arecord is never started for a card that is not there

    def test_the_terminal_is_found_by_a_finder_that_gets_the_search_pattern(self, tmp_path, monkeypatch):
        made, asked = [], []

        class StandInFinder:
            def __init__(self, terminal, bookkeeper=None):
                made.append(terminal.port_search)

            def resolve(self, setting):
                asked.append(setting)
                return "/dev/not-a-real-port"

        monkeypatch.setattr(builder_module, "TerminalPortFinder", StandInFinder)
        p = build(tmp_path, '[terminal]\nmode = "serial"\nport = "Prolific"\nport_search = "/x/*"\n')
        assert made == ["/x/*"]
        assert p.terminal.online() is False and asked == ["Prolific"]            # opening the terminal asks the finder about the setting

    def test_the_writer_and_the_selector_share_one_random_generator(self, tmp_path):
        p = build(tmp_path)
        assert p.parts["writer"]._rng is p.parts["selector"]._rng

    def test_the_library_is_the_real_one(self, tmp_path):
        assert p_ready(build(tmp_path))

    def test_the_formatter_is_handed_the_printing_settings(self, tmp_path):
        config = config_from(tmp_path, "[printing]\nquote_indent = 6\n")
        assert build_printer(config, Options()).parts["formatter"].printing is config.printing

    def test_the_selector_is_handed_the_oracle_settings_it_draws_by(self, tmp_path):
        config = config_from(tmp_path, "[oracle]\nexemplar_redraws = 7\nexemplars_min = 2\n")
        selector = build_printer(config, Options()).parts["selector"]
        assert selector.oracle is config.oracle and selector.exemplar_range == (2, 5)


def p_ready(p):
    return p.parts["selector"].ready


class TestWhereSoundComesFrom:
    def test_a_recording_ends_the_run_and_a_microphone_does_not(self, tmp_path):
        assert build(tmp_path, wav="x.wav").conductor._restart_room is False
        assert build(tmp_path).conductor._restart_room is True

    def test_a_recording_is_played_at_the_asked_speed(self, tmp_path):
        b = builder(tmp_path, wav="x.wav", speed=0)
        p = b.printer
        _, ears = b.make_room()
        assert type(ears._deck).__name__ == "WavDeck"

    def test_the_mac_microphone_is_used_when_asked(self, tmp_path):
        _, ears = builder(tmp_path, mac_mic="default").make_room()
        assert type(ears._deck).__name__ == "MacMicDeck"

    def test_the_scorer_model_client_is_handed_the_scorer_settings(self, tmp_path, monkeypatch):
        handed = []
        real = builder_module.ScorerModelClient

        def recording(scorer_settings, **options):
            handed.append(scorer_settings)
            return real(scorer_settings, **options)
        monkeypatch.setattr(builder_module, "ScorerModelClient", recording)
        config = config_from(tmp_path, '[scorer]\nurl = "http://pi.test:9000/v1/chat/completions"\n[terminal]\nmode = "none"\n')
        printer = build_printer(config, Options())
        assert handed == [config.scorer] and printer.parts["scorer"].scorer_settings is config.scorer

    def test_the_prompt_builder_and_the_oracle_model_client_are_handed_the_oracle_settings(self, tmp_path, monkeypatch):
        handed = []
        real = builder_module.OracleModelClient

        def recording(oracle, **options):
            handed.append(oracle)
            return real(oracle, **options)
        monkeypatch.setattr(builder_module, "OracleModelClient", recording)
        real_builder = builder_module.PromptBuilder

        def recording_builder(oracle, selector, **options):
            handed.append(oracle)
            return real_builder(oracle, selector, **options)
        monkeypatch.setattr(builder_module, "PromptBuilder", recording_builder)
        config = config_from(tmp_path, '[oracle]\nmax_tokens = 123\n[terminal]\nmode = "none"\n')
        build_printer(config, Options())
        assert handed == [config.oracle, config.oracle]                     # the prompt builder's, then the client's

    def test_every_room_is_handed_the_one_demo_switch_and_the_qualifying_settings(self, tmp_path):
        config = config_from(tmp_path, '[terminal]\nmode = "none"\n')
        builder = PrinterBuilder(config, Options())
        first, _ = builder.make_room()
        second, _ = builder.make_room()
        assert first.demo is builder.demo and second.demo is builder.demo
        assert first.silent is builder.silent and second.silent is builder.silent and builder.conductor.silent is builder.silent
        assert first.qualifying is config.qualifying

    @pytest.mark.parametrize("written, expected", [("", False), ("[qualifying]\ndemo_mode_at_start = true\n", True)])
    def test_the_demo_switch_starts_where_the_config_says(self, tmp_path, written, expected):
        config = config_from(tmp_path, written + '[terminal]\nmode = "none"\n')
        assert PrinterBuilder(config, Options()).demo.on is expected

    def test_the_monitor_flips_the_switch_the_rooms_ask(self, tmp_path):
        config = config_from(tmp_path, '[monitor]\npassword = "pw"\n[terminal]\nmode = "none"\n')
        builder = PrinterBuilder(config, Options())
        finder, _ = builder.make_room()
        auth = {"Authorization": "Basic " + base64.b64encode(b"x:pw").decode()}
        response = builder.site.app.test_client().post("/api/demo", json={"on": True}, headers=auth)
        assert response.status_code == 200 and finder.demo.on is True

    @pytest.mark.parametrize("written, expected", [("", False), ("[qualifying]\nsilent_mode_at_start = true\n", True)])
    def test_the_silent_switch_starts_where_the_config_says(self, tmp_path, written, expected):
        config = config_from(tmp_path, written + '[terminal]\nmode = "none"\n')
        assert PrinterBuilder(config, Options()).silent.on is expected

    def test_the_monitor_flips_the_silent_switch_the_conductor_asks(self, tmp_path):
        config = config_from(tmp_path, '[monitor]\npassword = "pw"\n[terminal]\nmode = "none"\n')
        builder = PrinterBuilder(config, Options())
        assert builder.conductor.silent is builder.silent
        auth = {"Authorization": "Basic " + base64.b64encode(b"x:pw").decode()}
        response = builder.site.app.test_client().post("/api/silent", json={"on": True}, headers=auth)
        assert response.status_code == 200 and builder.conductor.silent.on is True

    def test_each_room_s_transcription_pipeline_is_handed_the_listening_settings(self, tmp_path):
        config = config_from(tmp_path, '[listening]\nroom_tone_memory = 2\n[terminal]\nmode = "none"\n')
        finder, ears = PrinterBuilder(config, Options()).make_room()
        assert ears.listening is config.listening and finder.listening is config.listening

    def test_the_mac_microphone_is_handed_the_listening_settings(self, tmp_path, monkeypatch):
        handed = []

        class StandInMacDeck:
            def __init__(self, device, listening, heard=None, bookkeeper=None):
                handed.append(listening)

            def frames(self):
                return iter(())

            def close(self):
                pass

        monkeypatch.setattr(builder_module, "MacMicDeck", StandInMacDeck)
        config = config_from(tmp_path, "[listening]\nbuffer_seconds = 3\n")
        PrinterBuilder(config, Options(mac_mic="default")).make_room()
        assert handed == [config.listening]


class TestWhatItPrintsOn:
    def test_serial_is_the_default_and_comes_with_a_keyboard_watcher(self, tmp_path):
        p = build(tmp_path)
        assert isinstance(p.terminal, TerminalPort) and not isinstance(p.terminal, ConsoleTerminal)
        assert isinstance(p.parts["keyboard"], KeyboardWatcher) and p.parts["mode"] == "serial"

    def test_the_serial_port_gets_every_terminal_setting(self, tmp_path):
        config = config_from(tmp_path, '[terminal]\nport = "/dev/ttyACM*"\nbaud = 19200\nflow_control = "rts_cts"\nend_of_line = "lf"\n'
                                       "characters_per_second = 12\nfinish_wait_seconds = 1\nechoplex = false\ntype_during_printing = true\n"
                                       "stall_patience_seconds = 90\nreconnect_seconds = 0.5\ndata_bits = 7\nparity = \"even\"\nstop_bits = 2\n")
        assert build_printer(config, Options()).terminal.terminal is config.terminal

    def test_the_console_gets_the_terminal_pace(self, tmp_path):
        config = config_from(tmp_path, '[terminal]\nmode = "console"\ncharacters_per_second = 12\n')
        assert build_printer(config, Options()).terminal.terminal.characters_per_second == 12.0

    def test_console_mode_types_on_the_screen_and_has_no_keyboard_watcher(self, tmp_path):
        p = build(tmp_path, '[terminal]\nmode = "console"\n')
        assert isinstance(p.terminal, ConsoleTerminal) and p.parts["keyboard"] is None

    def test_none_mode_has_no_terminal_and_no_keyboard(self, tmp_path):
        p = build(tmp_path, '[terminal]\nmode = "none"\n')
        assert p.terminal is None and p.parts["keyboard"] is None

    def test_a_command_line_choice_beats_the_configs_mode(self, tmp_path):
        assert build(tmp_path, '[terminal]\nmode = "serial"\n', terminal="none").terminal is None
        assert isinstance(build(tmp_path, '[terminal]\nmode = "none"\n', terminal="console").terminal, ConsoleTerminal)

    def test_the_keyboard_can_be_left_unwatched(self, tmp_path):
        assert build(tmp_path, keyboard=False).parts["keyboard"] is None

    def test_the_typed_line_scorer_gets_the_score_multiplier_and_the_bar_influence_from_the_config(self, tmp_path):
        config = config_from(tmp_path, '[terminal]\nmode = "serial"\n[qualifying]\ntyped_lines_score_multiplier = 2.5\ntyped_lines_bar_influence = 0.4\n')
        typed = build_printer(config, Options()).parts["keyboard"]._typed_scorer
        assert typed.qualifying is config.qualifying

    def test_the_bar_keeper_is_handed_the_qualifying_settings(self, tmp_path):
        config = config_from(tmp_path, '[terminal]\nmode = "none"\n[qualifying]\nqualifier_bar_influence = 0.3\n')
        assert build_printer(config, Options()).parts["bar_keeper"].qualifying is config.qualifying

    def test_the_turn_taker_prints_on_that_terminal(self, tmp_path):
        p = build(tmp_path, '[terminal]\nmode = "console"\n')
        assert p.parts["turn_taker"]._terminal is p.terminal


class TestTheMovedSettingsReachTheirParts:
    """Each of these was a constant in a module; now the config says it and the entry point passes it in."""

    def test_the_starting_bar_weight(self, tmp_path):
        config = config_from(tmp_path, '[terminal]\nmode = "none"\n[qualifying]\nalgorithm = "decaying_quantile"\nstarting_bar_weight = 9\n')
        bar = build_printer(config, Options()).parts["bar_keeper"]._bar
        assert bar.qualifying is config.qualifying and bar.qualifying.starting_bar_weight == 9.0

    def test_the_longest_clip(self, tmp_path):
        config = config_from(tmp_path, "[listening]\nmax_clip_words = 12\n")
        assert build_printer(config, Options()).parts["take_cutter"].listening is config.listening

    def test_the_scorer_warm_up(self, tmp_path):
        config = config_from(tmp_path, "[scorer]\nwarmup_poll_seconds = 2.5\nwarmup_attempts = 7\n")
        warmer = build_printer(config, Options()).parts["warmer"]
        assert warmer.scorer_settings is config.scorer and (config.scorer.warmup_poll_seconds, config.scorer.warmup_attempts) == (2.5, 7)

    def test_the_whisper_server(self, tmp_path):
        config = config_from(tmp_path, '[listening]\nwhisper_url = "http://pi.test:9000"\nwhisper_timeout = 33\n')
        assert build_printer(config, Options()).parts["whisper"].listening is config.listening

    def test_the_service_check_interval(self, tmp_path):
        config = config_from(tmp_path, "[monitor]\nservice_check_seconds = 40\n")
        poller = build_printer(config, Options()).parts["poller"]
        assert poller.monitor is config.monitor and poller.monitor.service_check_seconds == 40.0

    def test_the_terminal_limits(self, tmp_path):
        p = build(tmp_path, '[terminal]\nmode = "serial"\nmax_typed_line_characters = 80\nrefused_character_retry_seconds = 0.5\n')
        assert (p.terminal.terminal.max_typed_line_characters, p.terminal.terminal.refused_character_retry_seconds) == (80, 0.5)

    def test_the_chart(self, tmp_path):
        config = config_from(tmp_path, '[terminal]\nmode = "none"\n[monitor]\nenabled = true\npassword = "x"\n[chart]\nwindow_minutes = 12\n')
        site = build_printer(config, Options()).site
        assert site.chart is config.chart and site.chart.window_minutes == 12.0


class TestTheMonitorMovesWithTheStream:
    """The page's beat, its chart's right edge, its ticks and its tiles all come from the stream's clock and the bar, not from the last attempt."""

    CONFIG = '[terminal]\nmode = "none"\n[monitor]\nenabled = true\npassword = "pw"\n[qualifying]\nalgorithm = "decaying_quantile"\n'

    @staticmethod
    def clock(monkeypatch, start=100.0):
        now = [start]
        monkeypatch.setattr(builder_module.time, "monotonic", lambda: now[0])
        return now

    def test_the_site_is_handed_the_monitor_settings(self, tmp_path):
        config = config_from(tmp_path, '[terminal]\nmode = "none"\n[monitor]\nenabled = true\npassword = "pw"\npoll_seconds = 2.5\n'
                                       'hinge_snippet_chars = 40\npassword_on_localhost = false\n')
        site = build_printer(config, Options()).site
        assert site.monitor is config.monitor and (site.monitor.poll_seconds, site.monitor.hinge_snippet_chars) == (2.5, 40)

    def test_the_most_turns_kept_is_the_setting(self, tmp_path):
        p = build(tmp_path, '[terminal]\nmode = "none"\n[monitor]\nenabled = true\npassword = "pw"\nhistory_max_turns = 3\n')
        assert p.site._history._records.maxlen == 3

    def test_the_notebook_is_given_the_bars_ticks_and_the_site_only_the_notebook(self, tmp_path):
        p = build(tmp_path, self.CONFIG)
        assert p.parts["notebook"]._tick_writer.ticks_source == p.parts["bar_keeper"].ticks_between
        assert not hasattr(p.site, "_ticks_source")                                         # the page never sees the bar

    def test_the_notebook_is_told_how_much_of_a_silence_is_drawn_at_true_scale(self, tmp_path):
        from pom.monitor import silence_shape
        text = self.CONFIG + "\n[chart]\nlongest_silence_minutes = 12\n"
        p = build(tmp_path, text)
        shape = p.parts["notebook"]._tick_writer.shape
        assert shape == silence_shape(config_from(tmp_path, text).chart) and shape.longest_seconds == 720.0 and shape.edge_seconds > 0

    def test_before_any_room_the_stream_time_is_the_streams_start(self, tmp_path, monkeypatch):
        self.clock(monkeypatch)
        assert builder(tmp_path, self.CONFIG).timekeeper.now() == 0.0

    def test_once_a_room_is_listening_the_stream_time_runs_with_the_wall_clock_through_silence(self, tmp_path, monkeypatch):
        now = self.clock(monkeypatch)
        b = builder(tmp_path, self.CONFIG)
        p = b.printer
        b.make_room()
        assert b.timekeeper.now() == pytest.approx(0.0)
        now[0] += 120.0
        assert b.timekeeper.now() == pytest.approx(120.0)

    def test_the_stream_time_goes_on_through_a_room_built_again(self, tmp_path, monkeypatch):
        now = self.clock(monkeypatch)
        b = builder(tmp_path, self.CONFIG)
        p = b.printer
        b.make_room()
        now[0] += 300.0
        b.make_room()
        now[0] += 30.0
        assert b.timekeeper.now() == pytest.approx(330.0, abs=0.5)

    def test_before_any_room_the_stream_time_runs_on_real_seconds_from_the_build(self, tmp_path, monkeypatch):
        now = self.clock(monkeypatch)
        b = builder(tmp_path, self.CONFIG)
        p = b.printer
        now[0] += 7.0                                    # the microphone is not up yet
        assert b.timekeeper.now() == pytest.approx(7.0)

    def test_the_first_room_begins_where_the_stream_clock_stands(self, tmp_path, monkeypatch):
        now = self.clock(monkeypatch)
        b = builder(tmp_path, self.CONFIG)
        p = b.printer
        now[0] += 12.0
        b.make_room()
        assert b.timekeeper.now() == pytest.approx(12.0)
        now[0] += 5.0
        assert b.timekeeper.now() == pytest.approx(17.0)

    def test_once_a_room_is_built_the_stream_clock_is_that_rooms(self, tmp_path, monkeypatch):
        """A room that hears sound runs its clock on the audio received, not real seconds; the Timekeeper must read that room."""
        self.clock(monkeypatch)
        b = builder(tmp_path, self.CONFIG)
        p = b.printer
        _, ears = b.make_room()
        monkeypatch.setattr(ears, "stream_time_at", lambda wall_now: 999.0)     # as if a fast recording had run far ahead
        assert p.parts["timekeeper"].now() == 999.0

    def test_the_page_reads_the_one_timekeeper(self, tmp_path):
        p = build(tmp_path, self.CONFIG)
        assert p.site._stream_now == p.parts["timekeeper"].now

    def test_typed_lines_are_stamped_on_the_same_clock_as_the_room(self, tmp_path, monkeypatch):
        now = self.clock(monkeypatch)
        b = builder(tmp_path, '[terminal]\nmode = "serial"\n')
        p = b.printer
        typed_clock = p.parts["keyboard"]._typed_scorer._clock
        assert typed_clock == p.parts["timekeeper"].now
        now[0] += 12.0                                   # before the room: the same real seconds
        assert typed_clock() == pytest.approx(12.0)
        b.make_room()
        now[0] += 5.0                                    # after: the room's clock, which began where the typed clock stood
        assert typed_clock() == pytest.approx(17.0)

    def test_the_tiles_read_the_live_bar_so_it_falls_in_a_silence_with_no_attempt(self, tmp_path, monkeypatch):
        now = self.clock(monkeypatch)
        b = builder(tmp_path, self.CONFIG)
        p = b.printer
        b.make_room()
        start = b.status_now().bar
        now[0] += 300.0
        later = b.status_now().bar
        assert start == pytest.approx(6.8) and later == pytest.approx(6.535, abs=0.01) and p.parts["bar_keeper"].counted == 0

    def test_the_window_size_is_read_live_too(self, tmp_path, monkeypatch):
        now = self.clock(monkeypatch)
        b = builder(tmp_path, self.CONFIG)
        p = b.printer
        b.make_room()
        keeper = p.parts["bar_keeper"]
        keeper.rule(7.0, 0.0)
        assert b.status_now().window_size == 1
        now[0] += 300.0 * 8
        assert b.status_now().window_size == 0                                   # eight half-lives on, its weight is under half a score

    def test_the_counts_come_from_the_attempts_noted(self, tmp_path):
        from pom.qualifying import Attempt, Ruling
        from pom.scoring import ScoredBy
        b = builder(tmp_path, self.CONFIG)
        p = b.printer
        status = b.status_now()
        assert (status.attempts_heard, status.attempts_scored) == (0, 0)
        b.note(Attempt("Hello.", "speech", 6.0, ScoredBy.MODEL, Ruling.DID_NOT_QUALIFY, 12.0, 5.0, 3, 1))
        b.note(Attempt("Room tone.", "room_tone", None, ScoredBy.MODEL, None, 13.0, None, 3, 1))
        status = b.status_now()
        assert (status.attempts_heard, status.attempts_scored) == (2, 1)

    def test_the_status_also_carries_the_services_and_the_bar_description(self, tmp_path):
        status = builder(tmp_path, self.CONFIG).status_now()
        assert status.algorithm == "decaying_quantile" and "steady tick" in status.bar_description and list(status.services) == ["mic", "whisper", "scorer", "oracle", "printer"]


class TestTheTerminalLight:
    """`printer` among the status lights: up if the terminal answers, DOWN if it does not, none if there is no terminal."""

    @staticmethod
    def light(tmp_path, mode_text):
        b = builder(tmp_path, f'[monitor]\nenabled = true\npassword = "pw"\n[terminal]\n{mode_text}\n')
        p = b.printer
        p.parts["poller"].poll_once()                    # the poller runs in the background in a real run; here, one round
        return p, b.status_now().services["printer"]

    def test_no_terminal_is_none(self, tmp_path):
        assert self.light(tmp_path, 'mode = "none"')[1] is MonitorLight.NONE

    def test_the_console_stand_in_is_up(self, tmp_path):
        assert self.light(tmp_path, 'mode = "console"')[1] is MonitorLight.UP

    def test_a_serial_port_that_is_not_there_is_down(self, tmp_path):
        assert self.light(tmp_path, 'mode = "serial"\nport = "/dev/no-such-terminal-device"')[1] is MonitorLight.DOWN

    def test_a_light_that_has_never_been_asked_about_is_down_not_up(self, tmp_path):
        b = builder(tmp_path, '[monitor]\nenabled = true\npassword = "pw"\n[terminal]\nmode = "console"\n')
        p = b.printer
        assert set(b.status_now().services.values()) == {MonitorLight.DOWN}

    def test_a_terminal_being_typed_on_is_up_and_the_page_does_not_wait(self, tmp_path):
        import threading
        import time
        b = builder(tmp_path, '[monitor]\nenabled = true\npassword = "pw"\n[terminal]\nmode = "serial"\nport = "/dev/no-such-terminal-device"\n')
        p = b.printer
        held, release = threading.Event(), threading.Event()

        def hold():
            with p.terminal._lock:
                held.set()
                release.wait(5)
        thread = threading.Thread(target=hold)
        thread.start()
        assert held.wait(2)
        try:
            started = time.monotonic()
            p.parts["poller"].poll_once()
            assert b.status_now().services["printer"] is MonitorLight.UP and time.monotonic() - started < 1.0
        finally:
            release.set()
            thread.join(2)

    def test_the_lights_are_the_mic_the_servers_and_the_printer_in_that_order(self, tmp_path):
        assert list(self.light(tmp_path, 'mode = "none"')[0].parts["board"].lights()) == ["mic", "whisper", "scorer", "oracle", "printer"]

    def test_the_page_says_none(self, tmp_path):
        import base64
        p, _ = self.light(tmp_path, 'mode = "none"')
        headers = {"Authorization": "Basic " + base64.b64encode(b"x:pw").decode()}
        assert 'printer: <b class="muted">none</b>' in p.site.app.test_client().get("/", headers=headers).get_data(as_text=True)

    def test_the_site_is_told_when_listening_began(self, tmp_path):
        assert build(tmp_path, '[monitor]\nenabled = true\npassword = "pw"\n').site._stream_began_at == 0.0


class TestTheBarStartsWithTheStream:
    """The bar's clock runs from the stream's start, not from the first attempt: a Printer that has heard nothing yet already has a moving bar."""

    @staticmethod
    def fresh_bar(tmp_path):
        p = build(tmp_path, '[terminal]\nmode = "none"\n[qualifying]\nalgorithm = "decaying_quantile"\n')
        return p.parts["bar_keeper"]

    def test_a_fresh_printers_bar_has_moved_before_any_attempt_arrives(self, tmp_path):
        keeper = self.fresh_bar(tmp_path)
        assert keeper.counted == 0                                           # no attempt has been ruled on
        assert keeper.bar_at(0.0) == pytest.approx(6.8)                      # it starts at the starting bar
        assert keeper.bar_at(60.0) == pytest.approx(6.748, abs=0.005)        # a minute in, the first tick has come
        assert keeper.bar_at(300.0) == pytest.approx(6.535, abs=0.005)       # five minutes in, sliding toward the anchor
        assert keeper.bar_at(1800.0) < 5.95                                  # half an hour in, nearly there

    def test_the_first_attempt_after_a_long_quiet_start_faces_a_bar_that_has_already_settled(self, tmp_path):
        keeper = self.fresh_bar(tmp_path)
        assert keeper.bar_at(7200.0) == pytest.approx(5.85, abs=0.01)        # two hours of quiet: the anchor, not the starting bar

    def test_the_bar_and_the_first_room_begin_at_the_same_stream_time(self, tmp_path, monkeypatch):
        monkeypatch.setattr(builder_module.time, "monotonic", lambda: 100.0)
        b = builder(tmp_path, '[terminal]\nmode = "none"\n[qualifying]\nalgorithm = "decaying_quantile"\n')
        p = b.printer
        _, first = b.make_room()
        assert first.stream_time_at(100.0) == 0.0 and p.parts["bar_keeper"]._bar._started_at == 0.0


class TestARoomBuiltAgain:
    """The Conductor builds the listening side again if it fails; the new one's stream clock carries on from the old one's."""

    def test_the_new_rooms_clock_carries_on_from_the_old_one_plus_the_real_seconds_between(self, tmp_path, monkeypatch):
        now = [1000.0]
        monkeypatch.setattr(builder_module.time, "monotonic", lambda: now[0])
        make_room = builder(tmp_path).make_room
        _, first = make_room()
        now[0] = 1100.0                                              # the first room fails and, a hundred real seconds later, another is built
        _, second = make_room()
        assert first.stream_time_at(1000.0) == 0.0 and second.stream_time_at(1100.0) == pytest.approx(100.0)
        now[0] = 1160.0
        _, third = make_room()
        assert third.stream_time_at(1160.0) == pytest.approx(160.0)  # and through a second restart

    def test_a_first_room_begins_at_zero(self, tmp_path, monkeypatch):
        monkeypatch.setattr(builder_module.time, "monotonic", lambda: 5000.0)
        _, first = builder(tmp_path).make_room()
        assert first.stream_time_at(5000.0) == 0.0


class TestTheBootSlip:
    def test_a_real_terminal_gets_a_boot_slipper_on_the_floor_and_the_terminal(self, tmp_path):
        p = build(tmp_path, '[terminal]\nmode = "console"\n')
        slipper = p.parts["boot_slipper"]
        assert isinstance(slipper, BootSlipper) and p._slipper is slipper
        assert slipper._floor is p.floor and slipper._terminal is p.terminal and slipper._formatter is p.parts["formatter"]

    def test_the_serial_default_gets_one_too(self, tmp_path):
        assert isinstance(build(tmp_path).parts["boot_slipper"], BootSlipper)

    def test_no_terminal_means_no_slip(self, tmp_path):
        p = build(tmp_path, '[terminal]\nmode = "none"\n')
        assert p.parts["boot_slipper"] is None and p._slipper is None

    def test_a_command_line_none_means_no_slip(self, tmp_path):
        assert build(tmp_path, terminal="none").parts["boot_slipper"] is None

    def test_it_can_be_switched_off(self, tmp_path):
        assert build(tmp_path, '[terminal]\nmode = "console"\n[boot_slip]\nenabled = false\n').parts["boot_slipper"] is None

    def test_the_settings_reach_the_slipper(self, tmp_path):
        config = config_from(tmp_path, '[terminal]\nmode = "console"\n[conductor]\ncheck_seconds = 2\n'
                                       '[boot_slip]\ntext = "HELLO {address}"\naddress_grace_seconds = 7\nretry_seconds = 3\n')
        s = build_printer(config, Options()).parts["boot_slipper"]
        assert s.boot_slip is config.boot_slip
        assert s._ears_shut == 3.0                                  # the Conductor's check interval (2 s) plus a second

    def test_the_slip_is_found_with_the_address_finder(self, tmp_path):
        from pom.conductor import AddressFinder
        s = build(tmp_path, '[terminal]\nmode = "console"\n').parts["boot_slipper"]
        assert s._find_addresses.__self__.__class__ is AddressFinder


class TestTheMonitoringSite:
    def test_it_is_on_by_default_but_does_not_run_without_a_password_and_says_so(self, tmp_path, logged):
        assert build(tmp_path).site is None
        assert any("no password" in line for line in logged.messages("pom.printer"))

    def test_a_password_alone_does_not_switch_it_on(self, tmp_path):
        assert build(tmp_path, '[monitor]\nenabled = false\npassword = "pw"\n').site is None

    def test_it_is_built_when_enabled_with_a_password(self, tmp_path):
        p = build(tmp_path, '[monitor]\nenabled = true\npassword = "pw"\n')
        assert isinstance(p.site, MonitorSite)

    def test_it_is_built_with_no_password_when_none_is_required(self, tmp_path, logged):
        p = build(tmp_path, "[monitor]\nenabled = true\nrequire_password = false\n")
        assert isinstance(p.site, MonitorSite) and not any("no password ([monitor] password" in line for line in logged.messages())

    def test_enabled_without_a_password_is_a_warning_and_no_site_not_a_stop(self, tmp_path, logged):
        p = build(tmp_path, "[monitor]\nenabled = true\n")
        assert p.site is None and any("no password" in line for line in logged.messages())

    def test_the_history_keeps_a_turn_while_the_notebook_still_holds_its_attempt(self, tmp_path):
        from pom.qualifying import Attempt, Ruling
        from pom.scoring import ScoredBy
        b = builder(tmp_path, '[monitor]\nenabled = true\npassword = "pw"\n')
        p = b.printer
        keep_from = p.history._keep_heard_since
        assert keep_from() is None                                              # nothing on the chart yet
        b.note(Attempt("A sentence.", "speech", 6.0, ScoredBy.MODEL, Ruling.DID_NOT_QUALIFY, 12.0, 5.0, 3, 1))
        assert keep_from() == p.parts["notebook"].earliest_at is not None

    def test_the_turn_taker_records_into_the_history_the_site_reads(self, tmp_path):
        p = build(tmp_path, '[monitor]\nenabled = true\npassword = "pw"\n')
        assert p.parts["turn_taker"]._history is p.history and p.site._history is p.history

    def test_every_attempt_is_noted_for_the_chart_as_numbers(self, tmp_path, logged):
        from pom.qualifying import Attempt, Ruling
        from pom.scoring import ScoredBy
        b = builder(tmp_path)
        p = b.printer
        b.note(Attempt("A sentence.", "speech", 6.0, ScoredBy.MODEL, Ruling.DID_NOT_QUALIFY, 12.0, 5.0, 3, 1))
        b.note(Attempt("Room tone.", "room_tone", None, ScoredBy.NONE if hasattr(ScoredBy, "NONE") else ScoredBy.MODEL,
                                        None, 13.0, None, 3, 1))
        assert len(p.parts["notebook"].recent()) == 1                  # only the scored one is a point on the chart
        assert logged.of(p.parts["notebook"]).ok()                     # and the unscored one was never offered to it

    @staticmethod
    def attempt(at):
        from pom.qualifying import Attempt, Ruling
        from pom.scoring import ScoredBy
        return Attempt("A sentence.", "speech", 6.0, ScoredBy.MODEL, Ruling.DID_NOT_QUALIFY, at, 5.0, 3, 1)

    def test_the_notebook_writes_down_the_anchors_ticks_between_close_attempts(self, tmp_path):
        b = builder(tmp_path, '[qualifying]\nalgorithm = "decaying_quantile"\n')
        p = b.printer
        b.note(self.attempt(30.0))
        b.note(self.attempt(200.0))
        ticks = p.parts["notebook"].ticks()
        assert [tick.at for tick in ticks] == [60.0, 120.0, 180.0] and all(tick.bar is not None for tick in ticks)   # one a minute, from the bar's own start

    def test_before_the_first_attempt_the_ticks_run_from_the_streams_start(self, tmp_path):
        b = builder(tmp_path, '[qualifying]\nalgorithm = "decaying_quantile"\n')
        p = b.printer
        b.note(self.attempt(150.0))
        assert [tick.at for tick in p.parts["notebook"].ticks()] == [60.0, 120.0]

    def test_but_none_across_a_silence_as_long_as_the_chart_draws_as_a_break(self, tmp_path):
        # (the same two attempts as above, with the break set short enough that 170 s is one)
        b = builder(tmp_path, '[qualifying]\nalgorithm = "decaying_quantile"\n[chart]\nlongest_silence_minutes = 2\n')
        p = b.printer
        b.note(self.attempt(30.0))
        b.note(self.attempt(200.0))                    # 170 s later: more than the 2 minutes
        assert p.parts["notebook"].ticks() == []

    def test_the_notebook_keeps_what_the_chart_can_show_not_an_hour(self, tmp_path):
        config = config_from(tmp_path, "[chart]\nwindow_minutes = 45\n")
        notebook = build_printer(config, Options()).parts["notebook"]
        assert notebook.chart is config.chart and notebook.monitor is config.monitor

    def test_the_notebooks_size_limit_is_the_configured_one(self, tmp_path):
        b = builder(tmp_path, "[monitor]\nchart_notebook_max_entries = 2\n")
        p = b.printer
        for at in (10.0, 20.0, 30.0):
            b.note(self.attempt(at))
        assert len(p.parts["notebook"].recent()) == 2


class TestOptions:
    def test_the_defaults(self):
        o = parse_options([])
        assert (o.wav, o.speed, o.mac_mic, o.terminal, o.keyboard) == (None, 1.0, None, None, True)
        assert o.config_path.endswith("config/pom.toml")

    def test_every_option(self):
        o = parse_options(["--config", "c.toml", "--wav", "m.wav", "--speed", "0", "--terminal", "console", "--no-keyboard"])
        assert (o.config_path, o.wav, o.speed, o.terminal, o.keyboard) == ("c.toml", "m.wav", 0.0, "console", False)

    def test_the_mac_microphone_with_and_without_a_name(self):
        assert parse_options(["--mac-mic"]).mac_mic == "default"
        assert parse_options(["--mac-mic", "MacBook Pro Microphone"]).mac_mic == "MacBook Pro Microphone"

    def test_a_recording_and_a_microphone_together_are_refused(self):
        with pytest.raises(SystemExit):
            parse_options(["--wav", "m.wav", "--mac-mic"])

    def test_an_unknown_terminal_is_refused(self):
        with pytest.raises(SystemExit):
            parse_options(["--terminal", "paper"])


class FakeSite:
    def __init__(self, starts=True):
        self.started, self.stopped, self.starts, self.port = False, False, starts, 8080

    def start(self, host, port):
        self.started = True
        return self.starts

    def stop(self):
        self.stopped = True


class FakeConductor:
    def __init__(self, raises=None):
        self.ran, self.stopped, self.raises = False, 0, raises

    def run(self):
        self.ran = True
        if self.raises:
            raise self.raises

    def stop(self):
        self.stopped += 1

class FakeTerminalClose:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


def assembled(site=None, terminal=None, conductor=None, services=None, warmer=None, slipper=None, poller=None, bookkeeper=None):
    monitor = type("M", (), {"host": "0.0.0.0", "port": 8080})()
    return Printer(conductor or FakeConductor(), None, site, terminal, None, {"monitor": monitor, "mode": "none"},
                   services or (lambda: {"whisper": MonitorLight.UP, "scorer": MonitorLight.DOWN}), warmer, slipper, poller, bookkeeper)


class AskedBookkeeper(Bookkeeper):
    """A Bookkeeper that remembers which loggers it was asked for."""

    def __init__(self):
        super().__init__()
        self.asked = []

    def logger_for(self, name, *args, **kwargs):
        self.asked.append(name)
        return super().logger_for(name, *args, **kwargs)


class FakeWarmer:
    """Records when it was started and stopped, in the same list the conductor writes to."""

    def __init__(self, events):
        self.events = events

    def start(self):
        self.events.append("warmer started")

    def stop(self):
        self.events.append("warmer stopped")


class FakePoller:
    """Records when the status poller was asked for a round, started and stopped, in the same list the conductor writes to."""

    def __init__(self, events):
        self.events = events

    def poll_once(self):
        self.events.append("poller polled")

    def start(self):
        self.events.append("poller started")

    def stop(self):
        self.events.append("poller stopped")


class FakeSlipper:
    """Records when the boot slip was started and stopped, in the same list the conductor writes to."""

    def __init__(self, events):
        self.events = events

    def start(self):
        self.events.append("slipper started")

    def stop(self):
        self.events.append("slipper stopped")


class RecordingConductor(FakeConductor):
    def __init__(self, events, raises=None):
        super().__init__(raises)
        self.events = events

    def run(self):
        self.events.append("conductor ran")
        super().run()


class TestRunningAndStopping:
    def test_it_starts_the_site_runs_the_conductor_and_closes_everything(self):
        site, terminal, conductor = FakeSite(), FakeTerminalClose(), FakeConductor()
        assembled(site, terminal, conductor).run()
        assert site.started and conductor.ran and site.stopped and terminal.closed == 1

    def test_everything_is_closed_even_when_the_conductor_raises(self):
        site, terminal = FakeSite(), FakeTerminalClose()
        with pytest.raises(RuntimeError):
            assembled(site, terminal, FakeConductor(raises=RuntimeError("boom"))).run()
        assert site.stopped and terminal.closed == 1

    def test_a_site_that_will_not_start_is_dropped_and_the_run_goes_on(self, logged):
        site, conductor = FakeSite(starts=False), FakeConductor()
        printer = assembled(site, None, conductor)
        printer.run()
        assert conductor.ran and printer.site is None and any("did not start" in line for line in logged.messages())

    def test_no_site_and_no_terminal_is_fine(self):
        conductor = FakeConductor()
        assembled(None, None, conductor).run()
        assert conductor.ran

    def test_the_printer_gets_its_logger_from_the_bookkeeper_it_was_handed(self):
        keeper = AskedBookkeeper()
        assembled(bookkeeper=keeper)
        assert keeper.asked == ["pom.printer"]

    def test_the_build_hands_its_bookkeeper_on_to_the_printer(self, tmp_path):
        keeper = AskedBookkeeper()
        build_printer(config_from(tmp_path, '[terminal]\nmode = "none"\n'), Options(), bookkeeper=keeper)
        assert keeper.asked.count("pom.printer") == 2                               # one for the build itself, one for the Printer it built

    def test_the_services_that_do_not_answer_are_in_the_log_but_do_not_stop_it(self, logged):
        conductor = FakeConductor()
        assembled(None, None, conductor).run()
        assert conductor.ran and any("whisper up, scorer down" in line for line in logged.messages())

    def test_the_status_poller_polls_once_for_the_log_line_then_runs_for_the_whole_run(self):
        events = []
        assembled(None, None, RecordingConductor(events), poller=FakePoller(events)).run()
        assert events == ["poller polled", "poller started", "conductor ran", "poller stopped"]

    def test_the_poller_is_stopped_even_when_the_conductor_raises(self):
        events = []
        with pytest.raises(RuntimeError):
            assembled(None, None, RecordingConductor(events, raises=RuntimeError("boom")), poller=FakePoller(events)).run()
        assert events[-1] == "poller stopped"

    def test_the_scorers_warm_up_starts_before_the_conductor_and_stops_after_it(self):
        events = []
        assembled(None, None, RecordingConductor(events), warmer=FakeWarmer(events)).run()
        assert events == ["warmer started", "conductor ran", "warmer stopped"]

    def test_the_warm_up_is_stopped_even_when_the_conductor_raises(self):
        events = []
        with pytest.raises(RuntimeError):
            assembled(None, None, RecordingConductor(events, RuntimeError("boom")), warmer=FakeWarmer(events)).run()
        assert events == ["warmer started", "conductor ran", "warmer stopped"]

    def test_the_boot_slip_starts_before_the_conductor_and_stops_after_it(self):
        events = []
        assembled(None, None, RecordingConductor(events), warmer=FakeWarmer(events), slipper=FakeSlipper(events)).run()
        assert events == ["warmer started", "slipper started", "conductor ran", "slipper stopped", "warmer stopped"]

    def test_the_boot_slip_is_stopped_even_when_the_conductor_raises(self):
        events = []
        with pytest.raises(RuntimeError):
            assembled(None, None, RecordingConductor(events, RuntimeError("boom")), slipper=FakeSlipper(events)).run()
        assert events == ["slipper started", "conductor ran", "slipper stopped"]

    def test_stop_stops_the_conductor_and_may_be_repeated(self):
        conductor = FakeConductor()
        printer = assembled(None, None, conductor)
        printer.stop()
        printer.stop()
        assert conductor.stopped == 2

class TestMain:
    def test_it_builds_installs_the_signal_handlers_runs_and_reports(self, monkeypatch, tmp_path, logged):
        conductor = FakeConductor()
        fake = assembled(None, None, conductor)
        fake.parts["mode"] = "none"
        built = []
        monkeypatch.setattr(printer_module, "build_printer", lambda config, options, **kept: built.append(options) or fake)
        monkeypatch.setattr(printer_module.Bookkeeper, "set_up", lambda self, *a, **k: None)      # leave the test's log alone
        handlers = {}
        monkeypatch.setattr(signal, "signal", lambda number, handler: handlers.update({number: handler}))
        path = tmp_path / "pom.toml"
        path.write_text("", encoding="utf-8")
        assert printer_module.main(["--config", str(path), "--terminal", "none"]) == 0
        assert conductor.ran and built[0].terminal == "none"
        assert set(handlers) == {signal.SIGTERM, signal.SIGINT}
        handlers[signal.SIGTERM](signal.SIGTERM, None)                     # systemd stopping the service
        assert conductor.stopped == 1
        assert not any(line.startswith("report:") for line in logged.messages())   # problems are logged when they happen, not again at the end

    def test_one_bookkeeper_is_built_with_the_log_muter_from_the_four_logmute_settings_and_handed_to_the_build(self, monkeypatch, tmp_path):
        fake = assembled(None, None, FakeConductor())
        monkeypatch.setattr(printer_module, "build_printer", lambda config, options, **kept: fake)
        made, handed = [], []

        class RecordingBookkeeper(printer_module.Bookkeeper):
            def __init__(self, muter=None, strict=False):
                made.append(muter)
                super().__init__(muter, strict)

            def set_up(self, *a, **k):
                pass

        monkeypatch.setattr(printer_module, "Bookkeeper", RecordingBookkeeper)
        monkeypatch.setattr(printer_module, "build_printer", lambda config, options, **kept: handed.append(kept) or fake)
        monkeypatch.setattr(signal, "signal", lambda *a: None)
        path = tmp_path / "pom.toml"
        path.write_text("logmute_after_repeats = 7\nlogmute_remind_every_repeats = 9\nlogmute_quiet_seconds = 42\n"
                        "logmute_regex_whitelist = ['^kept']\n", encoding="utf-8")
        printer_module.main(["--config", str(path)])
        assert len(made) == 1 and isinstance(handed[0]["bookkeeper"], RecordingBookkeeper)     # ONE Bookkeeper, and it is the one handed on
        muter = made[0]
        assert isinstance(muter, LogMuter)
        lines = []
        for _ in range(8):                                   # the seventh line reaches the limit, the eighth is dropped
            record = logging.LogRecord("pom.x", logging.WARNING, "f.py", 1, "same", (), None)
            lines.append(muter.filter(record) and record.getMessage())
        assert lines[6].endswith("Last message repeating and muted") and lines[7] is False
        kept = [muter.filter(logging.LogRecord("pom.x", logging.WARNING, "f.py", 1, "kept", (), None)) for _ in range(9)]
        assert all(kept)                                     # the whitelist reached the muter

    @pytest.mark.parametrize("environ, strict", [({"POM_STRICT": "1"}, True), ({}, False)])
    def test_the_bookkeeper_is_strict_when_the_strict_setting_is_on(self, monkeypatch, tmp_path, environ, strict):
        """POM_STRICT reaches every part through the one Bookkeeper (Design Audit 04 item 4)."""
        handed = []
        monkeypatch.delenv("POM_STRICT", raising=False)
        for name, value in environ.items():
            monkeypatch.setenv(name, value)
        monkeypatch.setattr(printer_module, "build_printer", lambda config, options, **kept: handed.append(kept) or assembled(None, None, FakeConductor()))
        monkeypatch.setattr(printer_module.Bookkeeper, "set_up", lambda self, *a, **k: None)      # leave the test's log alone
        monkeypatch.setattr(signal, "signal", lambda *a: None)
        path = tmp_path / "pom.toml"                         # the shipped config: an empty one is a warning per setting, and strict raises on the first
        path.write_text((Path(__file__).resolve().parents[1] / "config" / "pom.toml").read_text(encoding="utf-8"), encoding="utf-8")
        printer_module.main(["--config", str(path)])
        part_logger = handed[0]["bookkeeper"].logger_for("pom.test.part", KeyError)
        if strict:
            with pytest.raises(KeyError):
                part_logger.warning("x")
        else:
            part_logger.warning("x")                         # not strict: logged, no raise

    def test_config_problems_are_in_the_log(self, monkeypatch, tmp_path, logged):
        fake = assembled(None, None, FakeConductor())
        monkeypatch.setattr(printer_module, "build_printer", lambda config, options, **kept: fake)
        monkeypatch.setattr(printer_module.Bookkeeper, "set_up", lambda self, *a, **k: None)      # leave the test's log alone
        monkeypatch.setattr(signal, "signal", lambda *a: None)
        path = tmp_path / "pom.toml"
        path.write_text("[conductor]\nwriting_seconds = -1\n", encoding="utf-8")
        printer_module.main(["--config", str(path)])
        assert any("config:" in line and "conductor.writing_seconds" in line for line in logged.messages())
