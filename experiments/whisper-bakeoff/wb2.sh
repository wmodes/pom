#!/bin/bash
# Whisper Bakeoff phase 2: runs the whole set unattended on pom1 (documentation/testing/Whisper Bakeoff.md, "Run plan").
#
#     nohup experiments/whisper-bakeoff/wb2.sh > data/bakeoffs/whisper/wb2/driver.log 2>&1 &
#
# For each slice, each run in the interleaved order, with a rest between runs: a fresh whisper-server on a test port, started with the
# installed pom-whisper.service's own command line (plus -vp 400 for runs 1 and 11 only), then contestant_wb2.py and monitor.py. Each run's
# folder gets events.jsonl, meta.json, resources.json, the whisper command line read from the running process, the commit, and the
# logs. The Printer (pom.service) and its whisper (pom-whisper.service) are stopped first and started again at the end, or on any
# failure, and checked. The scorer and oracle servers are not touched. Nothing printed holds the room's words.
#
# Overrides, for a smoke run or a run off the Pi:
#   WB2_SLICES="oct26-min61-76"   WB2_RUNS="0 6"   WB2_REST_SECONDS=10   WB2_SMOKE_SECONDS=60 (play only the first N seconds)
#   WB2_SERVICES=0 (leave the services alone)   WB2_WHISPER_CMD="whisper-server ..." (instead of the unit's)   WB2_PYTHON=...
set -euo pipefail

HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
BAKEOFF="$ROOT/data/bakeoffs/whisper"
OUT="$BAKEOFF/wb2"
PY="${WB2_PYTHON:-/home/pi/envs/pom/bin/python}"
SLICES="${WB2_SLICES:-oct26-min61-76 nov11-min64-79}"
RUNS="${WB2_RUNS:-0 5 1 6 2 7 3 8 4 9 10}"          # interleaved, so no run always falls in the hot part of the sequence
REST_SECONDS="${WB2_REST_SECONDS:-300}"              # rest between runs, to let the Pi cool
SMOKE_SECONDS="${WB2_SMOKE_SECONDS:-0}"              # 0: the whole slice
SERVICES="${WB2_SERVICES:-1}"
TEST_PORT=8210
PRINTER_WHISPER_PORT=8110
HEALTH_WAIT_SECONDS=600                              # a whisper-server not answering /health by then has failed to start
OVERTIME_SECONDS=900                                 # a run still going this long after its audio has ended is stopped
mkdir -p "$OUT"
PROGRESS="$OUT/progress.log"
note() { echo "$(date '+%F %T') $*" | tee -a "$PROGRESS"; }

ENGINE=""
stop_engine() { if [ -n "$ENGINE" ]; then kill "$ENGINE" 2>/dev/null || true; wait "$ENGINE" 2>/dev/null || true; ENGINE=""; fi; }

wait_health() {   # wait_health PORT: until the whisper-server there answers /health
  for _ in $(seq 1 $((HEALTH_WAIT_SECONDS * 2))); do curl -sf "http://127.0.0.1:$1/health" >/dev/null 2>&1 && return 0; sleep 0.5; done
  return 1
}

restore() {
  local status=$?
  stop_engine
  if [ "$SERVICES" = 1 ]; then
    note "restoring the Printer: starting pom-whisper.service and pom.service"
    sudo systemctl start pom-whisper.service pom.service || note "RESTORE FAILED: systemctl start"
    if wait_health "$PRINTER_WHISPER_PORT"; then note "restored: pom-whisper answers on $PRINTER_WHISPER_PORT"; else note "RESTORE FAILED: pom-whisper is not answering"; fi
    if systemctl is-active --quiet pom.service; then note "restored: pom.service is active"; else note "RESTORE FAILED: pom.service is not active"; fi
  fi
  note "driver finished (exit $status)"
}
trap restore EXIT
trap 'exit 130' INT TERM

if [ -n "${WB2_WHISPER_CMD:-}" ]; then
  WHISPER_CMD="$WB2_WHISPER_CMD"
else
  WHISPER_CMD="$(systemctl cat pom-whisper.service | sed -n 's/^ExecStart=//p' | tail -1)"
  [ -n "$WHISPER_CMD" ] || { note "no ExecStart in pom-whisper.service"; exit 1; }
fi
TEST_CMD="${WHISPER_CMD/--port $PRINTER_WHISPER_PORT/--port $TEST_PORT}"
[ "$TEST_CMD" != "$WHISPER_CMD" ] || { note "the whisper command has no '--port $PRINTER_WHISPER_PORT' to move to the test port"; exit 1; }
COMMIT="$(git -C "$ROOT" rev-parse HEAD)"
note "driver started: slices [$SLICES], runs [$RUNS], rest ${REST_SECONDS}s, smoke ${SMOKE_SECONDS}s, commit $COMMIT"

if [ "$SERVICES" = 1 ]; then
  note "stopping the Printer: pom.service and pom-whisper.service"
  sudo systemctl stop pom.service pom-whisper.service
fi

FIRST=1
for SLICE in $SLICES; do
  AUDIO="$BAKEOFF/audio/$SLICE.wav"
  [ -s "$AUDIO" ] || { note "missing slice $AUDIO"; exit 1; }
  if [ "$SMOKE_SECONDS" != 0 ]; then
    SMOKE="$BAKEOFF/audio/$SLICE-smoke$SMOKE_SECONDS.wav"
    "$PY" "$HERE/cut_slice.py" "$AUDIO" "$SMOKE" --start-seconds 0 --seconds "$SMOKE_SECONDS" >/dev/null
    AUDIO="$SMOKE"
  fi
  AUDIO_SECONDS=$("$PY" -c "import wave,sys; w=wave.open(sys.argv[1]); print(int(w.getnframes()/w.getframerate()))" "$AUDIO")
  for N in $RUNS; do
    [ "$FIRST" = 1 ] || { note "resting ${REST_SECONDS}s"; sleep "$REST_SECONDS"; }
    FIRST=0
    RUN="$OUT/$SLICE/run$(printf %02d "$N")-$(date +%Y%m%d-%H%M%S)"
    mkdir -p "$RUN"
    echo "$COMMIT" > "$RUN/commit.txt"
    PAD=""
    if [ "$N" = 1 ] || [ "$N" = 11 ]; then PAD="-vp 400"; fi   # runs 1 and 11: the detector's padding, the whisper-server's own setting
    # shellcheck disable=SC2086
    $TEST_CMD $PAD > "$RUN/engine.log" 2>&1 &
    ENGINE=$!
    if ! wait_health "$TEST_PORT"; then note "run $N on $SLICE: whisper-server did not come up"; exit 1; fi
    if [ -r "/proc/$ENGINE/cmdline" ]; then tr '\0' ' ' < "/proc/$ENGINE/cmdline" > "$RUN/whisper_cmdline.txt"
    else ps -o args= -p "$ENGINE" > "$RUN/whisper_cmdline.txt"; fi
    note "run $N on $SLICE: started ($RUN)"
    "$PY" "$HERE/contestant_wb2.py" "$RUN" --run "$N" --audio "$AUDIO" --whisper-url "http://127.0.0.1:$TEST_PORT" > "$RUN/client.log" 2>&1 &
    CLIENT=$!
    "$PY" "$HERE/monitor.py" "$RUN/resources.json" --engine "$ENGINE" --client "$CLIENT" --until "$CLIENT" \
      --limit $((AUDIO_SECONDS + OVERTIME_SECONDS)) &
    MONITOR=$!
    STATUS=0; wait "$CLIENT" || STATUS=$?
    wait "$MONITOR" || true
    stop_engine
    note "run $N on $SLICE: finished (exit $STATUS)"
  done
done
note "all runs done"
