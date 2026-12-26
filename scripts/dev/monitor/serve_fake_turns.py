#!/usr/bin/env python3
"""Play with the monitoring site: serve invented turns so you can open the page and click around.

It is the real MonitorSite over a real TurnHistory; only the turns are made up (invented lines, not anything said in a
room), together with an invented status (a bar, a window, which servers are up). Open the address it prints, with any user
name and the password you gave (the default is `demo`).

Usage:
    serve_fake_turns.py                    # serve on port 8080 with the password "demo"
    serve_fake_turns.py --live 15          # add a new invented turn every 15 seconds, to watch the page update itself
    serve_fake_turns.py --printer down     # the printer's light: up, waiting, down or none (the default)
    serve_fake_turns.py --light scorer=waiting --light mic=down   # any other light (mic, whisper, scorer, oracle), repeatable
    serve_fake_turns.py --hide-attempt-text  # the page with the words of every attempt hidden (numbers only)
    serve_fake_turns.py --port 9000 --password hunter2
    serve_fake_turns.py --chart            # also draw the chart: the real BarKeeper and anchor (from config/pom.toml) over invented attempts
    serve_fake_turns.py --chart --quiet-start 12  # ...and nothing is heard for the first 12 stream minutes
    serve_fake_turns.py --chart --speed 60 # ...with the stream clock running 60 times faster than the wall clock (default 30)
    serve_fake_turns.py --check            # serve on a free port, read the page's JSON feed once, and exit

The "demo mode" and "silent mode" tiles are the real DemoModeSwitch and SilentModeSwitch, starting where config/pom.toml
says. Here they only show and flip: the invented attempts are not judged by them.

ctrl-C quits.
"""
import argparse
import base64
import dataclasses
import itertools
import json
import random
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from pom.config import Config                                                     # noqa: E402
from pom.library import Passage                                                  # noqa: E402
from pom.monitor import MonitorSite, MonitorStatus, ChartNotebook, TurnHistory, silence_shape  # noqa: E402
from pom.qualifying import Ruling, bar_keeper_from_settings               # noqa: E402
from pom.qualifying.demo_mode_switch import DemoModeSwitch    # noqa: E402
from pom.qualifying.silent_mode_switch import SilentModeSwitch    # noqa: E402
from pom.vocabulary import MonitorLight                                           # noqa: E402
from pom.writing import Portent                                                 # noqa: E402

HINGES = [
    "The lighthouse keeper counts the ships that never arrive.",
    "My grandmother kept her teeth in a jar by the stove.",
    "The committee voted to rename the river.",
    "<script>alert('this is only text')</script> & other things people say",
    "Nooooooo.",
    "We could paint the whole ceiling the colour of weather.",
    "She said the elevator had been going up for three days.",
]
EXEMPLARS = [
    Passage("dreambook-demo#00001", "dreambook-demo", "divination", "To dream of a long staircase is a sign of a journey not yet begun.", 14),
    Passage("horoscope-demo#00002", "horoscope-demo", "horoscope", "With the Moon in the house of letters, an answer arrives sealed.", 12),
    Passage("aphorism-demo#00003", "aphorism-demo", "wisdom", "What is not yours is another man's weather; let him look to it.", 13),
]
KINDS = ["speech", "typed", "speech", "lyrics"]     # where each invented hinge came from: the turn page's "Came from" row

PORTENTS = [
    "A letter will come under the door, and you will not open it. This is the correct decision.",
    "The river forgets its name each evening and is pleased to be asked again.",
    "Counting is a kind of prayer. The ships know this and stay away.",
]


def fake_turn(history: TurnHistory, rng: random.Random, n: int) -> None:
    """Adds one invented turn; every fourth one has no portent, to see that page too."""
    exemplars = tuple(rng.sample(EXEMPLARS, 1))
    portent = None if n % 4 == 3 else Portent(rng.choice(PORTENTS), exemplars, rng.uniform(0.4, 38.0), n % 5 == 4)
    history.add(HINGES[n % len(HINGES)], round(rng.uniform(6.5, 9.0), 2), round(rng.uniform(6.0, 7.5), 2), rng.randint(60, 300),
                float(n * 190), portent, kind=KINDS[n % len(KINDS)])


class InventedRoom:
    """The real BarKeeper and anchor, fed invented attempts on a stream clock that runs `speed` times faster than the wall clock.

    Attempts come in bursts with quiet stretches between, so the bar can be watched rising, holding and sliding down through silence. The first
    `head_start_minutes` of stream time are played at once, so the chart is not empty when the page is opened.
    """

    def __init__(self, config: Config, rng: random.Random, speed: float, head_start_minutes: float = 35.0, quiet_start_minutes: float = 0.0,
                 history_seconds: Optional[float] = None):
        self._begun = time.monotonic() - head_start_minutes * 60.0 / speed
        self.keeper = bar_keeper_from_settings(config.qualifying, 0.0)
        self.notebook = ChartNotebook(config.chart, config.monitor, ticks_source=self.keeper.ticks_between,
                                      silence_shape=silence_shape(config.chart), began_at=0.0)
        # the turns are aged on the stream's own clock (an hour of history is an hour of stream), and a turn stays while its dot is on the chart, as in the Printer
        monitor = config.monitor if history_seconds is None else dataclasses.replace(config.monitor, history_seconds=history_seconds)
        self.history = TurnHistory(monitor, clock=self.now, keep_heard_since=lambda: self.notebook.earliest_at)
        self.rng, self.speed = rng, speed
        self.window_minutes = config.chart.window_minutes
        self._next_at, self._quiet_until, self._turns = max(20.0, quiet_start_minutes * 60.0), 0.0, 0         # the room is quiet until the first attempt
        self.heard = self.scored = 0
        self.advance_to(self.now())

    def now(self) -> float:
        return (time.monotonic() - self._begun) * self.speed

    def advance_to(self, now: float) -> None:
        """Plays every attempt due up to stream time `now`."""
        while self._next_at <= now:
            at = self._next_at
            score = max(0.0, min(9.0, self.rng.gauss(5.8, 0.9) + (2.2 if self.rng.random() < 0.04 else 0.0)))
            bar = self.keeper.bar_at(at)
            ruling = self.keeper.rule(score, at)
            self.heard += 1
            self.scored += 1
            qualified = ruling is Ruling.QUALIFIED
            text = HINGES[self.heard % len(HINGES)]              # what was "heard": the dot's tooltip, and a qualifier's hinge on its turn page
            self.notebook.add(score, bar, at, qualified, text)
            if qualified:
                self.history.add(text, round(score, 2), round(bar, 2) if bar is not None else None,
                                 self.keeper.window_size_at(at), at, None, kind=KINDS[self._turns % len(KINDS)])
                self._turns += 1
            gap = self.rng.uniform(15.0, 70.0)
            if self.rng.random() < 0.04:                       # fairly often the room goes quiet for a good while
                gap += self.rng.uniform(6.0, 25.0) * 60.0
            self._next_at = at + gap

    def run(self) -> None:
        while True:
            time.sleep(0.25)
            self.advance_to(self.now())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--port", type=int, default=8080, help="the port to serve on")
    parser.add_argument("--password", default="demo", help="the password for the page")
    parser.add_argument("--hide-attempt-text", action="store_true", help="hide the words of every attempt, as show_attempt_text = false does")
    parser.add_argument("--live", type=float, default=0.0, metavar="SECONDS", help="add a new invented turn this often")
    parser.add_argument("--printer", choices=[light.value for light in MonitorLight], default="none", help="what the printer's light says on the page")
    parser.add_argument("--light", action="append", default=[], metavar="NAME=STATE", help="set another light, for example scorer=waiting (repeatable); states: up, waiting, down, none")
    parser.add_argument("--chart", action="store_true", help="draw the chart from the real BarKeeper over invented attempts")
    parser.add_argument("--quiet-start", type=float, default=0.0, metavar="MINUTES", help="with --chart, nothing is heard for this many stream minutes")
    parser.add_argument("--history-minutes", type=float, default=None, metavar="MINUTES",
                        help="with --chart, how long a turn is kept by age alone (the config's history_seconds if not given); a short time shows turns kept only because the chart still shows their dots")
    parser.add_argument("--speed", type=float, default=30.0, help="with --chart, how many times faster than the wall clock the stream runs")
    parser.add_argument("--check", action="store_true", help="serve on a free port, read the JSON feed once, and exit")
    args = parser.parse_args()

    rng = random.Random(7)
    started = time.time()
    services = {"mic": MonitorLight.UP, "whisper": MonitorLight.UP, "scorer": MonitorLight.UP, "oracle": MonitorLight.UP, "printer": MonitorLight(args.printer)}
    for setting in args.light:
        name, _, state = setting.partition("=")
        if name not in services or state not in {light.value for light in MonitorLight}:
            parser.error(f"--light {setting!r}: say NAME=STATE with a name from {', '.join(services)} and a state from {', '.join(light.value for light in MonitorLight)}")
        services[name] = MonitorLight(state)
    config = Config.load(ROOT / "config" / "pom.toml")
    # the password and the hidden words are this script's own (its flags), whatever the config says
    monitor = dataclasses.replace(config.monitor, password=args.password, show_attempt_text=not args.hide_attempt_text)
    demo = DemoModeSwitch(config.qualifying.demo_mode_at_start)
    silent = SilentModeSwitch(config.qualifying.silent_mode_at_start)
    if args.chart:
        room = InventedRoom(config, rng, args.speed, quiet_start_minutes=args.quiet_start,
                            history_seconds=None if args.history_minutes is None else args.history_minutes * 60.0)
        history = room.history
        threading.Thread(target=room.run, daemon=True).start()
        site = MonitorSite(history, monitor, config.chart, clock=room.now, notebook=room.notebook, stream_now=room.now, stream_began_at=0.0,
                           status_source=lambda: MonitorStatus(bar=room.keeper.bar_at(room.now()), window_size=room.keeper.window_size_at(room.now()),
                                                               attempts_heard=room.heard, attempts_scored=room.scored, services=services,
                                                               algorithm=config.qualifying.algorithm, bar_description=room.keeper.describe()),
                           demo=demo, silent=silent)
    else:
        history = TurnHistory(config.monitor)
        for n in range(5):
            fake_turn(history, rng, n)
        site = MonitorSite(history, monitor, config.chart,
                           status_source=lambda: MonitorStatus(bar=6.84, window_size=118, attempts_heard=1432, attempts_scored=1391, services=services),
                           demo=demo, silent=silent)
    if not site.start("127.0.0.1" if args.check else "0.0.0.0", 0 if args.check else args.port):
        sys.exit("the site did not start (the log above says why)")

    if args.check:
        request = urllib.request.Request(f"http://127.0.0.1:{site.port}/api/turns", headers={
            "Authorization": "Basic " + base64.b64encode(f"x:{args.password}".encode()).decode()})
        with urllib.request.urlopen(request, timeout=10) as response:
            feed = json.load(response)
        light = feed["stats"]["services"]["printer"]
        print(f"the site answered: {len(feed['turns'])} turns, bar {feed['stats']['bar_text']}, "
              f"{feed['stats']['attempts_heard']} attempts heard, printer light {light}")
        site.stop()
        return

    print(f"serving {len(history.recent())} invented turns: open http://localhost:{site.port}  (any user name, password: {args.password})")
    print("on the same network: http://<this machine's name or address>:" + str(site.port))
    print("ctrl-C quits.", flush=True)
    try:
        for n in itertools.count(5):
            if args.live > 0:
                time.sleep(args.live)
                fake_turn(history, rng, n)
            else:
                time.sleep(3600)
    except KeyboardInterrupt:
        print()
    finally:
        site.stop()


if __name__ == "__main__":
    main()
