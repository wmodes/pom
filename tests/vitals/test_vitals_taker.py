"""Tests for pom.vitals.vitals_taker, with a made-up /proc and stand-ins for systemctl and journalctl (their real wording, from the Pi)."""
import subprocess

import pytest

from pom.defaults import VitalsSettings
from pom.vitals.vitals_reading import VitalsReading
from pom.vitals.vitals_taker import VitalsTaker, VitalsTakerError, run_command

NOW, STARTED = 1797348000, 1797347539
PIDS = {"pom-oracle": 603, "pom-scorer": 604, "pom-whisper": 609, "pom": 897}
STREAM = "state: RUNNING\nowner_pid   : 898\ntrigger_time: 961754.746505544\ntstamp      : 0.000000000\n"


class Pi:
    """A made-up Pi: files under /proc, and answers to the two commands."""

    def __init__(self, tmp_path):
        self.proc, self.pids, self.requests, self.asked, self.broken = tmp_path, dict(PIDS), [], [], ()
        self.started = STARTED
        self.write("meminfo", "MemTotal:       16607232 kB\nMemFree:          950272 kB\nMemAvailable:    7316480 kB\n")
        for pid, (anon, swap) in {603: (5401600, 0), 604: (2871600, 257456), 609: (377168, 19360), 897: (232320, 3920)}.items():
            self.write(f"{pid}/status", f"Name:\tx\nVmRSS:\t 9999456 kB\nRssAnon:\t {anon} kB\nRssFile:\t 4735392 kB\nVmSwap:\t {swap} kB\n")
        self.write("asound/card0/pcm0c/sub0/status", STREAM)

    def write(self, name, text):
        path = self.proc / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")

    def run(self, command, timeout):
        self.asked.append((command, timeout))
        if command[0] in self.broken:
            raise subprocess.TimeoutExpired(command, timeout)
        if command[0] == "systemctl":
            unit = command[2].removesuffix(".service")
            return f"MainPID={self.pids.get(unit, 0)}\nExecMainStartTimestamp=@{self.started}\n"
        since, until = (int(command[command.index(flag) + 1][1:]) for flag in ("--since", "--until"))
        return "".join(f"1.2 I slot launch_slot_: id  0 | task {at}\n1.2 I slot print_timing: id 0\n" for at in self.requests if since <= at <= until)

    def taker(self, **kw):
        return VitalsTaker(VitalsSettings(command_timeout_seconds=12), run=self.run, proc=self.proc, clock=lambda: NOW + 0.9, **kw)


@pytest.fixture
def pi(tmp_path):
    return Pi(tmp_path)


def test_a_reading_of_a_healthy_pi(pi, logged):
    pi.requests = [STARTED + 5, STARTED + 90, NOW - 1]
    assert pi.taker().take() == VitalsReading(
        taken_at=NOW, available_mb=7145, oracle_mb=5275, scorer_mb=(2871600 + 257456) // 1024, whisper_mb=(377168 + 19360) // 1024,
        printer_mb=(232320 + 3920) // 1024, oracle_started_at=STARTED, portents=3, mic_recorder_pid=898, mic_stream_started=961754.746505544)
    assert logged.warnings() == []


def test_each_command_is_given_the_timeout_setting(pi):
    pi.taker().take()
    assert {timeout for _, timeout in pi.asked} == {12}


def test_the_portents_are_counted_from_this_process_only(pi):
    pi.taker().take()
    (journal,) = [command for command, _ in pi.asked if command[0] == "journalctl"]
    assert "_PID=603" in journal and "pom-oracle.service" in journal and f"@{STARTED}" in journal


class TestTheRunningTotal:
    """The journal forgets its oldest lines, so the total is carried on from the last reading."""

    def last(self, **changes):
        return VitalsReading(**{"taken_at": NOW - 600, "oracle_started_at": STARTED, "portents": 70, **changes})

    def test_it_goes_on_from_the_last_reading_though_the_journal_has_forgotten(self, pi):
        pi.requests = [NOW - 300, NOW - 20]                         # only what is new is still there
        assert pi.taker().take(self.last()).portents == 72

    def test_what_the_last_reading_counted_is_not_counted_again(self, pi):
        pi.requests = [NOW - 900, NOW - 700, NOW - 300]
        assert pi.taker().take(self.last()).portents == 71

    def test_a_server_that_started_again_begins_at_nought(self, pi):
        pi.requests = [NOW - 300]
        assert pi.taker().take(self.last(oracle_started_at=STARTED - 5000)).portents == 1

    def test_a_last_reading_with_no_count_means_counting_from_the_start(self, pi):
        pi.requests = [STARTED + 1, NOW - 10]
        assert pi.taker().take(self.last(portents=None)).portents == 2

    def test_a_last_reading_from_the_future_is_not_gone_on_from(self, pi):
        pi.requests = [STARTED + 1]                                 # a clock that was ahead and has been put right
        assert pi.taker().take(self.last(taken_at=NOW + 50)).portents == 1


class TestAPartThatCannotBeRead:
    def test_a_server_that_is_down_leaves_its_numbers_blank_and_the_rest_whole(self, pi, logged):
        pi.pids["pom-oracle"] = 0
        reading = pi.taker().take()
        assert (reading.oracle_mb, reading.oracle_started_at, reading.portents) == (None, None, None)
        assert reading.scorer_mb and reading.available_mb and reading.mic_recorder_pid == 898
        assert logged.warnings() == ["vitals: pom-oracle is not running"]

    def test_systemd_not_answering_leaves_the_memory_and_the_microphone(self, pi, logged):
        pi.broken = ("systemctl",)
        reading = pi.taker().take()
        assert reading == VitalsReading(NOW, 7145, mic_recorder_pid=898, mic_stream_started=961754.746505544)
        assert len(logged.warnings()) == 4 and "TimeoutExpired" in logged.warnings()[0]

    def test_a_server_whose_start_is_not_known_has_no_count(self, pi):
        pi.started = "n/a"
        reading = pi.taker().take()
        assert reading.portents is None and reading.oracle_started_at is None and reading.oracle_mb == 5275

    def test_the_journal_not_answering_leaves_only_the_count_blank(self, pi, logged):
        pi.broken = ("journalctl",)
        reading = pi.taker().take()
        assert reading.portents is None and reading.oracle_mb == 5275 and len(logged.warnings()) == 1

    def test_a_process_that_ended_meanwhile_is_blank(self, pi, logged):
        (pi.proc / "609/status").unlink()
        assert pi.taker().take().whisper_mb is None and "pom-whisper" in logged.warnings()[0]

    def test_a_missing_line_is_blank_and_not_a_smaller_number(self, pi):
        pi.write("603/status", "RssAnon:\t 5401600 kB\n")
        assert pi.taker().take().oracle_mb is None

    def test_no_microphone_stream_is_blank(self, pi, logged):
        pi.write("asound/card0/pcm0c/sub0/status", "closed\n")
        reading = pi.taker().take()
        assert (reading.mic_recorder_pid, reading.mic_stream_started) == (None, None)
        assert logged.warnings() == ["vitals: nothing is listening to a microphone"]

    def test_a_stream_that_is_not_running_is_passed_over_for_one_that_is(self, pi):
        pi.write("asound/card0/pcm0c/sub0/status", STREAM.replace("RUNNING", "SETUP").replace("898", "1"))
        pi.write("asound/card1/pcm0c/sub0/status", STREAM)
        assert pi.taker().take().mic_recorder_pid == 898

    def test_strict_raises_instead(self, pi):
        pi.pids["pom-oracle"] = 0
        with pytest.raises(VitalsTakerError):
            pi.taker(strict=True).take()


def test_a_command_gives_what_it_printed_and_a_failed_one_raises():
    assert run_command(["echo", "hello"], 5) == "hello\n"
    with pytest.raises(subprocess.CalledProcessError):
        run_command(["false"], 5)
    with pytest.raises(subprocess.TimeoutExpired):
        run_command(["sleep", "5"], 0.05)
