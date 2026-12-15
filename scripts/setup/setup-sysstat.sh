#!/bin/sh
# Record the Pi's memory, swap, paging, disk and CPU every few minutes with sysstat, so a slowdown can be looked at afterwards. Safe to run again.
#
# Why: on 2026-12-02 the whole Pi slowed to a crawl (the models, the microphone, the network manager, the log, logins) until it was power-cycled,
# and nothing had recorded memory or disk activity, so the cause could not be shown. sysstat's `sar` keeps that record.
#
# What it does, and only this:
#   1. Installs the `sysstat` package from apt, unless it is already installed.
#   2. Turns its collection on (ENABLED="true" in /etc/default/sysstat; the package ships it off).
#   3. Keeps 28 days of it, uncompressed so `sar` can read every one (HISTORY and COMPRESSAFTER in /etc/sysstat/sysstat; the package keeps 7).
#   4. Enables and starts the `sysstat` service, which brings up the package's own timers: a sample every 10 minutes and a daily summary.
#
# It keeps the package's own interval (10 minutes). To read the record, for example around a slowdown:
#
#   sar -r -s 09:00:00 -e 10:30:00        # memory: free, available, cached
#   sar -B -s 09:00:00 -e 10:30:00        # paging: majflt/s is pages read back from the SD card
#   sar -S; sar -d; sar -u                # swap, disks, CPU
#   sar -r -f /var/log/sysstat/sa01       # another day (sa + the day of the month)
#
#   scripts/setup/setup-sysstat.sh
#
# Run it as the pi user (it uses sudo for what needs root). To undo it: `sudo systemctl disable --now sysstat`, then `sudo apt remove sysstat`.
set -eu

# How many days are kept. 28 is the most that keeps one plain file a day (above it the package changes the files' names); each day is about 0.7 MB.
KEEP_DAYS=28

if [ "$(id -u)" -eq 0 ]; then
    echo "run this as the pi user, not root (it uses sudo itself)" >&2
    exit 1
fi

if ! command -v sar > /dev/null 2>&1; then
    sudo apt-get update -qq
    sudo DEBIAN_FRONTEND=noninteractive apt-get install -y -q sysstat
fi

sudo sed -i 's/^ENABLED=.*/ENABLED="true"/' /etc/default/sysstat
sudo sed -i -e "s/^HISTORY=.*/HISTORY=$KEEP_DAYS/" -e "s/^COMPRESSAFTER=.*/COMPRESSAFTER=$KEEP_DAYS/" /etc/sysstat/sysstat
sudo systemctl enable --now sysstat
echo "sysstat is collecting: $(systemctl is-active sysstat-collect.timer) (sysstat-collect.timer); read it with sar; $KEEP_DAYS days are kept"
