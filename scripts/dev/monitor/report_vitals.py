#!/usr/bin/env python3
"""Report: the Pi's vitals as a trend, one row a day: portents, the oracle's memory, the memory left, and microphone restarts.

It reads the record that pom-vitals.timer keeps on the Pi (`[vitals]` in config/pom.toml), so run it there. Each row is the day's worst: the most
memory the oracle's server used and the least the Pi had left. Numbers only. The record itself is plain CSV, one file a month, with a line every
10 minutes and the other programs' memory too.

    ssh pi@pom1.local pom/scripts/dev/monitor/report_vitals.py              # every day in the record
    ssh pi@pom1.local pom/scripts/dev/monitor/report_vitals.py --days 14    # the last 14 days
"""
import argparse
import sys
from datetime import date, timedelta
from pathlib import Path
from typing import Optional, Sequence

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
from pom.bookkeeper.bookkeeper import Bookkeeper  # noqa: E402
from pom.config import Config  # noqa: E402
from pom.setting_rules import count  # noqa: E402
from pom.vitals.vitals_keeper import VitalsKeeper  # noqa: E402
from pom.vitals.vitals_trend import VitalsTrend  # noqa: E402


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Prints the table. Returns 1 if there is nothing to show."""
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--days", type=lambda text: count().read(int(text)), help="only the last this many days, today included (default: all)")
    parser.add_argument("--config", default=str(ROOT / "config" / "pom.toml"), help="the config file (default config/pom.toml)")
    args = parser.parse_args(argv)

    config = Config.load(args.config)
    bookkeeper = Bookkeeper(strict=config.strict)
    bookkeeper.set_up("WARNING", debug=config.debug)
    folder = ROOT / config.vitals.folder
    readings = VitalsKeeper(config.vitals, folder, bookkeeper=bookkeeper).readings()
    if args.days is not None:
        first = date.today() - timedelta(days=args.days - 1)
        readings = [reading for reading in readings if reading.local_time.date() >= first]
    if not readings:
        print(f"no vitals to show in {folder} (on the Pi, pom-vitals.timer records them)")
        return 1
    print(VitalsTrend().table(readings))
    return 0


if __name__ == "__main__":
    sys.exit(main())
