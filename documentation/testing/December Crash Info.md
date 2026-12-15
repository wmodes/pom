# December Crash Info

*What went wrong on pom1 on 2026-12-13, how we know, what was changed, and the numbers to compare against if it happens again. Investigated
2026-12-15. Everything here is counts, sizes, times and loudness; nothing that was said in the room is recorded.*

## In short

On Sunday 2026-12-13 at 13:30:06 the Pi ran out of memory. The oracle's server had been saving a copy of nearly every prompt it was sent, and
after 74 portents those copies had used everything that was left. Linux killed that server to free memory, and it came back by itself. In the
same second the microphone's sound stream was interrupted and restarted, and from then on every sound sample was read one byte out of place,
which turns a quiet room into loud noise. The Printer ran on for almost two days, looking healthy and hearing nothing.

The copies are now turned off (`--cache-ram 0` on the oracle's server). How a restarted sound stream comes back one byte out of place is **not**
solved: see "Still open".

## If it happens again: start here

Do not restart anything first. A restart clears the fault, and the evidence with it.

1. **Is the Printer deaf?** Run check 1 below. Rounds that always answer in 0.1 s "with 0 segment(s)" while people are talking mean it is.
2. **Is the sound one byte out of place?** Run check 2. Compare it with the two reference readings there.
3. **Did the Pi run out of memory?** Run check 3. No lines means it did not, and this is a different cause from December's.
4. **Is the oracle's server growing, and did the microphone's stream restart?** Run `scripts/dev/monitor/report_vitals.py` on pom1 for the trend by day. Run check 4 and compare it with "Memory, for comparison".
5. Write down the results here, with the date, and only then restart: `sudo systemctl restart pom`.

## What happened, minute by minute (2026-12-13, EST)

| Time | What | Where it shows |
|---|---|---|
| Dec 2, 10:19 | The oracle's server starts. It writes 74 portents from here to the crash | `pom-oracle` journal |
| Dec 6, 12:10 | The Printer's last start before the crash; the microphone is heard normally | `pom` journal |
| Dec 11, evening | About 280 MB of memory left available, of 16 GB | `sar -r` |
| 12:40 | 120 MB left. The Pi begins reading programs back from the SD card over and over (thrashing) | `sar -r`, `sar -B` |
| 13:23:49 | Portent written in 70 s, about 1 token a second: half the benchmarked speed | `pom` and `pom-oracle` journals |
| 13:29:59 | The last round in which whisper finds speech | `pom` journal |
| 13:30:04 | A hinge qualifies (6.7 against a bar of 6.6) and the oracle is asked for portent 75 | `pom` journal |
| **13:30:06** | **Out of memory. Linux kills the oracle's server (process 603), which holds 12.8 GB** | kernel log |
| **13:30:06** | **The microphone's capture stream restarts** | the sound card's `trigger_time` |
| 13:30:06 to 13:30:26 | The Printer asks the oracle three times, gets nothing, and drops the turn | `pom` journal |
| 13:30:09 | systemd starts the oracle's server again; the model is loaded at 13:31:27 | `pom-oracle` journal |
| 13:30:30 | The Printer listens again. Every round from here on finds nothing | `pom` journal |
| Dec 15, 00:07 | Wes notices, and the investigation starts. The fault is still live | |

Nothing warned about the hearing, because sound was still arriving: the microphone's light on the monitoring page only means that.

## Cause 1: the oracle's server used up the memory

**How it works.** When a new prompt shares less than half of the old one, llama-server saves the old one in memory in case it comes back. It
keeps up to 8192 MB of these copies unless told otherwise, and we had never told it otherwise. Our prompts change every time, because the
exemplars and the hinge do, so nearly every portent left a copy behind that was never used.

**How sure: about 97%.** The evidence:

- **The kernel's own report** gives the killed process 12.8 GB, all of it working memory rather than the model file. The same server freshly
  started holds 5.1 GB.
- **The server's source** (`tools/server/server-context.cpp`, build ff5a233) saves the copy when `f_keep` is under 0.5, and only if the
  cache is on. `f_keep` is in its log line for each request. 66 of the 73 portents whose log lines were complete were under 0.5.
- **The Pi's history, Dec 7 to 13.** Memory was sampled every 10 minutes, and each interval matched to the portents in it:

  | Intervals with | How many | Growth in all |
  |---|---|---|
  | no portent | 608 | 101 MB |
  | only portents that saved a copy (22 of them) | 17 | 2242 MB |
  | only a portent that saved none | 1 | 0 MB |
  | one of each kind | 2 | 111 MB |

  Most steps were 108 to 118 MB a copy. Two portents that saved a copy showed almost no step (6 and 2 MB), which is not explained.
- **A controlled test on the Mac** (2026-12-15): the same model, the same 12 made-up hinges, `write_portent_from_hinge.py` unchanged, and only
  the cache setting different. The server's memory (macOS "footprint") in MB:

  | After portent | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
  |---|---|---|---|---|---|---|---|---|---|---|---|---|
  | Copies on | 712 | 821 | 930 | 1045 | 1161 | 1276 | 1389 | 1504 | 1504 | 1616 | 1727 | 1841 |
  | Copies on, again | 712 | 822 | 931 | 1045 | 1162 | 1276 | 1389 | 1504 | 1613 | 1724 | 1836 | 1949 |
  | **Copies off** | 712 | 712 | 712 | 717 | 721 | 721 | 721 | 721 | 721 | 721 | 721 | 721 |

**What turning it off costs: nothing that we could find.** None of the 73 portents reused any part of an earlier prompt; each read its whole
prompt (193 to 373 tokens, 25 s on average). The Design Document had already noted that this model cannot reuse a changed prompt.

**The scorer's server has the same default and was left alone.** Its prompts are nearly the same each time: none of its 1633 requests fell
under 0.5, so it saved no copies.

## Cause 2: the sound came back one byte out of place

**How it works.** Each sound sample is two bytes, a coarse half and a fine half. If one byte goes missing, every sample after it is built from
the fine half of one and the coarse half of the next. The fine half of a quiet room is nearly random, so the result is loud noise.

**What is certain (about 99%).** The stream restarted at 13:30:06, by the sound card's own clock. The raw sound in the card's buffer is noise
when read as it stands, and a clean, quiet room when read starting one byte later (see check 2). The microphone, its gain (24 of 30) and its USB
connection were fine: there was no USB message after Dec 6. Whisper was fine too: it transcribed a known recording correctly during the fault.

**What is likely.** The memory shortage caused the interruption (95%): it was the same second, at the day's worst thrashing. `arecord` had been
pushed out of memory, fell behind, and restarted the stream by itself (85%). It writes a message when it does that, but the MicDeck throws
`arecord`'s messages away, so there is no record.

**What is not known.** Why the restarted stream came back one byte out, and whether that is the microphone (Audio-Technica ATR4697-USB) or
Linux's USB sound driver (kernel 6.12.109+rpt-rpi-2712).

## What was changed

- `--cache-ram 0` on the oracle's server: `scripts/setup/systemd/pom-oracle.service`, and the Mac's `run_printer_with_servers.py` to match.
- A test that the flag is there, and that the two files agree.

## After the change (2026-12-15)

The change was installed and the Printer restarted at 10:12. **The hearing came back:** reopening the stream put the sound right, with nothing
unplugged, and whisper found speech within two minutes.

**The memory no longer climbs by a copy a portent.** Six test portents from made-up hinges, then the Printer's own first one:

| After portent | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 (the Printer's) |
|---|---|---|---|---|---|---|---|---|
| Oracle `RssAnon`, MB | 5140 | 5203 | 5203 | 5213 | 5221 | 5222 | 5225 | 5275 |

The first portent's step happens on the Mac too, and only once. The 50 MB at the seventh is not explained. With the copies on, the growth by then would have
been about 700 MB; it was 135 MB. The check was meant to be 10 portents and was stopped at 6, because it shared the oracle with the Printer and made a real
portent wait 80 seconds.

**The burn-in.** The crash came at portent 75, so the change is proven on the Pi when the oracle's server has passed **75 portents without a restart** and
its `RssAnon` is still level. Count portents, not days: every reboot starts the count again. Check 4 gives both numbers.

| Date | Portents since the oracle's server started | Oracle `RssAnon` | Available |
|---|---|---|---|
| Dec 15, 10:22 | 7 | 5275 MB | 7145 MB |

**Following it.** From 2026-12-15 the Pi keeps this record by itself, a line every 10 minutes (the *vitals*). This prints a row a day, with the portents, the
oracle's memory, the memory left and any microphone restarts, so the burn-in needs no more rows added above:

```sh
ssh pi@pom1.local pom/scripts/dev/monitor/report_vitals.py
```

Its "Oracle MB" is `RssAnon` plus anything swapped out, so it can read a little higher than the `RssAnon` numbers here.

## Still open

- **An interrupted sound stream can still deafen the Printer without a word in the log.** The change removes December's cause of the
  interruption, not the weakness. `arecord --fatal-errors` was considered (it should end `arecord` instead of letting it restart the stream, and
  the Printer already reopens a microphone that ends). It was not adopted, because nobody has shown that it catches this fault.

## Checks

Run these on pom1. None of them disturbs the Printer.

**Check 1: is whisper finding anything?**

```sh
journalctl -u pom -o short-iso | grep "a round to" | grep -v "with 0 segment" | tail -3       # the last rounds that heard speech
```

**Check 2: is the sound one byte out of place?** This reads half a second from the sound card's buffer, prints numbers, and keeps nothing.

```sh
sudo python3 -I - <<'CHECK'
import math, re, struct, subprocess, time
pid = subprocess.run(["pgrep", "-x", "arecord"], capture_output=True, text=True).stdout.split()[0]
status = open("/proc/asound/card0/pcm0c/sub0/status").read()
began = float(re.search(r"trigger_time: ([\d.]+)", status).group(1))
print("stream started", time.ctime(time.time() - time.clock_gettime(time.CLOCK_MONOTONIC) + began))
start = next(int(line.split("-")[0], 16) for line in open(f"/proc/{pid}/maps") if "pcmC0D0c" in line)
with open(f"/proc/{pid}/mem", "rb") as memory:
    memory.seek(start)
    raw = memory.read(48000)
for name, data in (("as it stands", raw), ("one byte later", raw[1:-1])):
    sound = struct.unpack("<%dh" % (len(data) // 2), data)
    mean = sum(sound) / len(sound)
    sound = [value - mean for value in sound]
    power = sum(value * value for value in sound) / len(sound) or 1
    likeness = sum(a * b for a, b in zip(sound, sound[1:])) / len(sound) / power
    print(f"{name:15s} loudness {10 * math.log10(power) - 90.3:6.1f} dBFS   neighbours alike {likeness:.3f}")
CHECK
```

"Neighbours alike" is how closely each sample follows the one before: near 1 for real sound, lower for noise. **The line that is near 1 and quiet is
the one that is being read correctly.** In a healthy Printer that is "as it stands".

| Reading | As it stands | One byte later |
|---|---|---|
| **Faulty** (Dec 15, about 10:10, before the restart) | -4.7 dBFS, alike 0.273 | -36.5 dBFS, alike 0.993 |
| **Healthy** (Dec 15, 10:13, after restarting `pom`) | -36.9 dBFS, alike 0.993 | -4.8 dBFS, alike 0.325 |
| **Healthy** (Dec 15, 10:17) | -41.0 dBFS, alike 0.994 | -4.8 dBFS, alike 0.493 |

**Check 3: did the Pi run out of memory?**

```sh
journalctl -k -o short-iso | grep -iE "oom-killer|Out of memory"
```

**Check 4: how big is each server?** `RssAnon` is the part that grows; `VmRSS` includes the model file.

```sh
for p in $(pgrep -x llama-server); do grep -oE "Qwen[^/]*gguf" -a /proc/$p/cmdline; grep -E "VmRSS|RssAnon" /proc/$p/status; done
free -m                                                             # "available" is the number that matters
sar -r -f /var/log/sysstat/sa$(date +%d)                            # today, every 10 minutes (kbavail, kbcommit)
journalctl -u pom-oracle _PID=$(systemctl show pom-oracle -p MainPID --value) | grep -c launch_slot_     # portents since it last started
```

## Memory, for comparison

| When | Oracle `RssAnon` | Available |
|---|---|---|
| Oracle's server just restarted, no portents yet (Dec 15, copies still on) | 5140 MB | 7267 MB |
| At the crash, after 74 portents | 12.8 GB | about 116 MB at the last sample before it |
| Copies off, no portents yet (Dec 15, 10:13) | 5140 MB | 7271 MB |
| Copies off, after 7 portents (Dec 15, 10:22) | 5275 MB | 7145 MB |

Committed memory (`sar -r`, kbcommit) at the first and last sample of each day, in MB. Portents are the turns that took the floor:

| Day | First | Last | Portents |
|---|---|---|---|
| Dec 7 | 15242 | 15796 | 7 |
| Dec 8 | 15796 | 16698 | 9 |
| Dec 9 | 16698 | 16705 | 1 |
| Dec 10 | 16705 | 17369 | 6 |
| Dec 11 | 17369 | 17917 | 7 |
| Dec 12 | 17917 | 17917 | 0 |
| Dec 13 | 17917 | 10756 (after the crash) | 6 |
| Dec 14 | 10756 | 10756 | 0 |
