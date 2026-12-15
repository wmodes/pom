"""Tests for scripts/setup/take_vitals.py (what the timer runs) and scripts/dev/monitor/report_vitals.py (the trend, a row a day)."""
import importlib.util
import subprocess
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest

from pom.defaults import VitalsSettings
from pom.vitals.vitals_keeper import VitalsKeeper
from pom.vitals.vitals_reading import VitalsReading

ROOT = Path(__file__).resolve().parents[2]


def load(path):
    spec = importlib.util.spec_from_file_location(Path(path).stem, ROOT / path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


TAKE, REPORT = load("scripts/setup/take_vitals.py"), load("scripts/dev/monitor/report_vitals.py")


@pytest.fixture(autouse=True)
def leave_the_log_alone(monkeypatch):
    for script in (TAKE, REPORT):
        monkeypatch.setattr(script.Bookkeeper, "set_up", lambda self, *a, **k: None)


@pytest.fixture
def folder(tmp_path):
    return tmp_path / "vitals"


@pytest.fixture
def config(tmp_path, folder):
    path = tmp_path / "pom.toml"
    path.write_text(f'[vitals]\nfolder = "{folder}"\nkeep_days = 40\ncommand_timeout_seconds = 7\n', encoding="utf-8")
    return ["--config", str(path)]


def keep(folder, days_ago, **numbers):
    noon = datetime.combine(date.today() - timedelta(days=days_ago), datetime.min.time()).replace(hour=12)
    VitalsKeeper(VitalsSettings(), folder).keep(VitalsReading(int(noon.timestamp()), **numbers))


def test_each_run_takes_one_reading_with_the_settings_and_hands_on_the_one_before(config, folder):
    given = []

    class Taker:
        def __init__(self, vitals, bookkeeper):
            given.append(vitals)

        def take(self, last):
            given.append(last)
            return VitalsReading(1797348000 + 600 * len(given), portents=len(given))

    assert TAKE.main(config, Taker) == 0 and TAKE.main(config, Taker) == 0
    kept = VitalsKeeper(VitalsSettings(), folder).readings()
    assert given == [VitalsSettings(str(folder), 40, 7.0), None, VitalsSettings(str(folder), 40, 7.0), kept[0]] and len(kept) == 2


def test_a_reading_that_cannot_be_kept_is_a_failed_run(config, folder):
    folder.write_text("in the way", encoding="utf-8")

    class Taker:
        def __init__(self, vitals, bookkeeper): pass
        def take(self, last): return VitalsReading(1797348000)

    assert TAKE.main(config, Taker) == 1


def test_the_report_shows_every_day_kept(config, folder, capsys):
    keep(folder, 3, portents=12, oracle_mb=5275), keep(folder, 0, portents=31, oracle_mb=5280)
    assert REPORT.main(config) == 0
    shown = capsys.readouterr().out
    assert "5275" in shown and "5280" in shown and shown.startswith("Day")


def test_days_shows_only_the_last_days_today_included(config, folder, capsys):
    for ago in (2, 1, 0):
        keep(folder, ago, oracle_mb=5000 + ago)
    assert REPORT.main([*config, "--days", "2"]) == 0
    shown = capsys.readouterr().out
    assert "5000" in shown and "5001" in shown and "5002" not in shown


def test_nothing_to_show_says_where_it_looked(config, folder, capsys):
    assert REPORT.main(config) == 1 and str(folder) in capsys.readouterr().out


@pytest.mark.parametrize("days", ["0", "-3", "two"])
def test_a_number_of_days_that_makes_no_sense_is_refused(config, days):
    with pytest.raises(SystemExit):
        REPORT.main([*config, "--days", days])


@pytest.mark.parametrize("script", ["scripts/setup/take_vitals.py", "scripts/dev/monitor/report_vitals.py"])
def test_it_runs_by_itself(script):
    result = subprocess.run([sys.executable, str(ROOT / script), "--help"], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0 and "config/pom.toml" in result.stdout
