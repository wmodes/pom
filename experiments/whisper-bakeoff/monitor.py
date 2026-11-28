#!/usr/bin/env python3
"""Measures a contestant's memory and CPU while it runs: every half second, the resident memory of each watched process and its
children, and at the end the CPU time each used. Runs in the score venv (psutil).

    monitor.py OUT.json --engine PID [--engine PID] [--client PID] --until PID

`--engine` is what does the transcribing (a whisper-server, the WhisperLive server, or RealtimeSTT's whole process tree);
`--client` is our code that feeds it. The memory budget is judged on the engine. It stops when the `--until` process ends, or
stops that process itself once `--limit` seconds have passed (a contestant that hung), and records that it did.
"""
import argparse
import json
import time

import psutil

SAMPLE_SECONDS = 0.5


def tree(pid):
    try:
        root = psutil.Process(pid)
        return [root] + root.children(recursive=True)
    except psutil.Error:
        return []


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("out")
    parser.add_argument("--engine", type=int, action="append", default=[])
    parser.add_argument("--client", type=int, action="append", default=[])
    parser.add_argument("--until", type=int, required=True)
    parser.add_argument("--limit", type=float, default=3600, help="seconds after which the --until process is stopped (it hung)")
    args = parser.parse_args()

    groups = {"engine": args.engine, "client": args.client}
    peak = {name: 0.0 for name in groups}
    cpu = {}                                               # pid -> (group, last seen user+system seconds)
    samples = []
    started = time.monotonic()
    stopped_at_limit = False
    while psutil.pid_exists(args.until) and psutil.Process(args.until).status() != psutil.STATUS_ZOMBIE:
        row = {"t": round(time.monotonic() - started, 1)}
        for name, pids in groups.items():
            total = 0
            for pid in pids:
                for process in tree(pid):
                    try:
                        total += process.memory_info().rss
                        times = process.cpu_times()
                        cpu[process.pid] = (name, times.user + times.system)
                    except psutil.Error:
                        pass
            row[name + "_mb"] = round(total / 2 ** 20, 1)
            peak[name] = max(peak[name], row[name + "_mb"])
        samples.append(row)
        if row["t"] > args.limit:
            stopped_at_limit = True
            for process in reversed(tree(args.until)):
                try:
                    process.kill()
                except psutil.Error:
                    pass
            break
        time.sleep(SAMPLE_SECONDS)
    used = {name: round(sum(seconds for group, seconds in cpu.values() if group == name), 1) for name in groups}
    with open(args.out, "w", encoding="utf-8") as out:
        json.dump({"peak_mb": peak, "cpu_seconds": used, "stopped_at_limit": stopped_at_limit, "samples": samples}, out)


if __name__ == "__main__":
    main()
