"""Tests that every module honours its own `DEBUG = ...` line, and that none is committed switched on.

The per-module debug override is the line `DEBUG = None` near the top of a module. Changing it to
True turns that module's DEBUG output on whatever the project flag says; False keeps it quiet. These
tests prove the line works by running each module's source with the line edited, and they guard the
committed default, since a forgotten `DEBUG = True` would flood the journal in the gallery.
"""
import ast
import logging
import re
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[1] / "src"
MODULES = ["pom/library/circulation.py", "pom/library/catalog.py",
           "pom/library/bibliomancer.py", "pom/listening/take_cutter.py",
           "pom/scoring/word_tagger.py", "pom/scoring/scorer_model_client.py",
           "pom/scoring/clip_scorer.py", "pom/scoring/fallback_scorer.py", "pom/scoring/scorer_warmer.py",
           "pom/qualifying/bar_keeper.py", "pom/writing/prompt_builder.py", "pom/writing/oracle_model_client.py",
           "pom/startup.py",
           "pom/listening/whisper_model_client.py", "pom/listening/wav_deck.py", "pom/listening/mic_deck.py", "pom/listening/microphone_gain_setter.py", "pom/device_finder.py", "pom/monitor/status_board.py",
           "pom/listening/rolling_cutter.py",
           "pom/listening/transcription_pipeline.py", "pom/writing/portent_writer.py",
           "pom/conductor/hinge_finder.py", "pom/conductor/floor_keeper.py", "pom/conductor/turn_taker.py", "pom/conductor/keyboard_watcher.py", "pom/conductor/conductor.py", "pom/conductor/boot_slipper.py", "pom/conductor/address_finder.py", "pom/printer.py", "pom/keyboard/typed_line_scorer.py",
           "pom/monitor/turn_history.py", "pom/monitor/monitor_site.py",
           "pom/qualifying/decaying_quantile_bar.py", "pom/qualifying/percentile_bar.py",
           "pom/qualifying/moving_average_bar.py", "pom/qualifying/demo_mode_switch.py", "pom/qualifying/silent_mode_switch.py",
           "pom/monitor/chart_notebook.py", "pom/printing/terminal_port.py",
           "pom/vitals/vitals_taker.py", "pom/vitals/vitals_keeper.py"]
DEBUG_LINE = re.compile(r"^DEBUG\s*=\s*(.*?)\s*(#.*)?$", re.MULTILINE)


def dotted(path: str) -> str:
    return path[:-3].replace("/", ".")


@pytest.mark.parametrize("path", MODULES)
def test_the_committed_default_follows_the_project_flag(path):
    source = (SRC / path).read_text(encoding="utf-8")
    matches = DEBUG_LINE.findall(source)
    assert len(matches) == 1, f"{path} must have exactly one top-level DEBUG line"
    assert matches[0][0] == "None", f"{path} is committed with DEBUG = {matches[0][0]}; put it back to None"


OLD_FORM = re.compile(r"^_log = get_logger\(__name__", re.MULTILINE)                 # a module-level logger (going away)


def logger_for_calls(source: str) -> list:
    """The real `<something>.logger_for(__name__, ...)` calls in a module's code (read with ast, so a docstring's example never counts)."""
    calls = []
    for node in ast.walk(ast.parse(source)):
        if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "logger_for"
                and node.args and isinstance(node.args[0], ast.Name) and node.args[0].id == "__name__"):
            calls.append(node)
    return calls


def passes_debug(call) -> bool:
    """Whether a logger_for call hands on the module's DEBUG line."""
    values = list(call.args) + [keyword.value for keyword in call.keywords]
    return any(isinstance(value, ast.Name) and value.id == "DEBUG" for value in values)


def test_every_runtime_module_that_logs_declares_the_override():
    """A module that gets a logger must offer the DEBUG line and pass it on, so the pattern stays uniform.

    A module still on the old form must hand DEBUG to get_logger; one on the new form must hand it to every logger_for (the Bookkeeper's own tests
    prove logger_for honours it)."""
    found = 0
    for file in sorted((SRC / "pom").rglob("*.py")):
        source = file.read_text(encoding="utf-8")
        calls = logger_for_calls(source)
        if OLD_FORM.search(source) or calls:
            found += 1
            assert DEBUG_LINE.search(source), f"{file.relative_to(SRC)} logs but has no DEBUG line"
            if OLD_FORM.search(source):
                assert re.search(r"^_log = get_logger\(__name__, DEBUG\)", source, re.MULTILINE), f"{file.name} ignores its DEBUG line"
            for call in calls:
                assert passes_debug(call), f"{file.name}:{call.lineno} asks for a logger without its DEBUG line"
    assert found == len(MODULES)   # a new logging module must also be added to MODULES above


# A module on the Bookkeeper passes its DEBUG line to logger_for (checked above, and test_bookkeeper.py proves logger_for honours it); only a
# module that still makes its logger at import time is run here with the line edited.
IMPORT_TIME = [path for path in MODULES if OLD_FORM.search((SRC / path).read_text(encoding="utf-8"))]


@pytest.mark.parametrize("path", IMPORT_TIME)
@pytest.mark.parametrize("flag,expected", [("True", logging.DEBUG), ("False", logging.INFO),
                                           ("None", logging.NOTSET)])
def test_a_module_follows_its_own_debug_line(path, flag, expected):
    source = (SRC / path).read_text(encoding="utf-8")
    patched = DEBUG_LINE.sub(f"DEBUG = {flag}", source, count=1)
    name = dotted(path)
    try:
        exec(compile(patched, path, "exec"), {"__name__": name, "__file__": str(SRC / path)})      # a real module has a __file__
        assert logging.getLogger(name).level == expected
    finally:
        logging.getLogger(name).setLevel(logging.NOTSET)
