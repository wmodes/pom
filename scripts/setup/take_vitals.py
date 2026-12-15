#!/usr/bin/env python3
"""Take the Pi's vitals once and add them to the record. pom-vitals.timer runs this every few minutes, apart from the Printer.

One line of numbers: the memory left, the memory each program uses, the portents since the oracle's server started, and when the microphone's
stream began. Where it is kept and for how long is `[vitals]` in config/pom.toml. Read the trend with scripts/dev/monitor/report_vitals.py.

Usage (the timer runs it; a person can too, on the Pi):
    take_vitals.py                    # the config at config/pom.toml
    take_vitals.py --config FILE
"""
import argparse
import sys
from pathlib import Path
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))
from pom.bookkeeper.bookkeeper import Bookkeeper  # noqa: E402
from pom.config import Config  # noqa: E402
from pom.vitals.vitals_keeper import VitalsKeeper  # noqa: E402
from pom.vitals.vitals_taker import VitalsTaker  # noqa: E402


def main(argv: Optional[Sequence[str]] = None, make_taker=VitalsTaker) -> int:
    """Takes and keeps one reading. Returns 0 if it was kept, 1 if it could not be written (systemd then marks that run failed)."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--config", default=str(ROOT / "config" / "pom.toml"), help="the config file (default config/pom.toml)")
    args = parser.parse_args(argv)

    config = Config.load(args.config)
    bookkeeper = Bookkeeper(strict=config.strict)
    bookkeeper.set_up(config.log_level, debug=config.debug)
    keeper = VitalsKeeper(config.vitals, ROOT / config.vitals.folder, bookkeeper=bookkeeper)
    return 0 if keeper.keep(make_taker(config.vitals, bookkeeper=bookkeeper).take(keeper.last())) else 1


if __name__ == "__main__":
    sys.exit(main())
