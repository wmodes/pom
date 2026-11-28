#!/bin/bash
# Runs one contestant of the whisper bake-off on the slice, at real speed, with its engine started fresh and the monitor watching.
#
#     experiments/whisper-bakeoff/run.sh ours|agreement|trusted|whisperlive|realtimestt|padded|backtoback|novad
#
# padded, backtoback (contestants 6 and 7) are ours with one practice added; novad (9) is agreement with the voice detector off.
#
# Fair conditions for all: base.en, the CPU only, 4 threads (whisper-server -ng -t 4; OMP_NUM_THREADS=4 for faster-whisper).
# Writes data/bakeoffs/whisper/runs/<contestant>-<time>/: events.jsonl (what it wrote and when), meta.json, resources.json,
# and the engine's log. Nothing it prints holds the room's words.
set -euo pipefail

CONTESTANT="${1:?which contestant?}"
HERE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$(cd "$HERE/../.." && pwd)"
BAKEOFF="$ROOT/data/bakeoffs/whisper"
ENVS="$BAKEOFF/envs"
RUN="$BAKEOFF/runs/$CONTESTANT-$(date +%Y%m%d-%H%M%S)"
WHISPER_PORT=8210
LIVE_PORT=9090
export OMP_NUM_THREADS=4
mkdir -p "$RUN"
AUDIO_SECONDS=$(python3 -c "import wave,sys; w=wave.open(sys.argv[1]); print(int(w.getnframes()/w.getframerate()))" \
  "${BAKEOFF_AUDIO:-$BAKEOFF/audio/oct26-min61-76.wav}")
LIMIT=$((AUDIO_SECONDS + 900))       # a contestant still running 15 minutes after the audio ends is stopped

ENGINE=""
cleanup() { [ -n "$ENGINE" ] && kill "$ENGINE" 2>/dev/null && wait "$ENGINE" 2>/dev/null || true; }
trap cleanup EXIT

wait_for() {   # wait_for COMMAND...: until it succeeds, for up to 10 minutes
  for _ in $(seq 1 1200); do "$@" >/dev/null 2>&1 && return 0; sleep 0.5; done
  echo "the engine did not come up; see $RUN/engine.log" >&2; exit 1
}

case "$CONTESTANT" in
  ours|agreement|trusted|padded|backtoback|novad)
    # pom1's whisper-server flags, with the GPU off and 4 threads (contestants 2 and 5 send their own voice-detector padding)
    PAD=()                                   # padded: the server's own padding setting, 400 ms (ours never sends the field)
    SCRIPT="$CONTESTANT"; ENV="$CONTESTANT"; EXTRA=()
    case "$CONTESTANT" in
      padded)     PAD=(-vp 400); SCRIPT=ours; ENV=ours; EXTRA=(--practice padded) ;;
      backtoback) SCRIPT=ours; ENV=ours; EXTRA=(--practice backtoback) ;;
      novad)      SCRIPT=agreement; ENV=agreement; EXTRA=(--vad off) ;;
    esac
    whisper-server -m "$ROOT/data/whisper/ggml-base.en.bin" --vad -vm "$ROOT/data/whisper/ggml-silero-v6.2.0.bin" -vt 0.5 \
      ${PAD[@]+"${PAD[@]}"} --host 127.0.0.1 --port $WHISPER_PORT -t 4 -ng > "$RUN/engine.log" 2>&1 &
    ENGINE=$!
    wait_for curl -sf "http://127.0.0.1:$WHISPER_PORT/health"
    "$ENVS/$ENV/bin/python" "$HERE/contestant_$SCRIPT.py" "$RUN" --whisper-url "http://127.0.0.1:$WHISPER_PORT" \
      ${EXTRA[@]+"${EXTRA[@]}"} > "$RUN/client.log" 2>&1 &
    CLIENT=$!
    "$ENVS/score/bin/python" "$HERE/monitor.py" "$RUN/resources.json" --engine $ENGINE --client $CLIENT --until $CLIENT --limit $LIMIT &
    ;;
  whisperlive)
    "$ENVS/whisperlive/bin/python" "$HERE/contestant_whisperlive.py" serve --port $LIVE_PORT > "$RUN/engine.log" 2>&1 &
    ENGINE=$!
    wait_for nc -z 127.0.0.1 $LIVE_PORT
    "$ENVS/whisperlive/bin/python" "$HERE/contestant_whisperlive.py" "$RUN" --port $LIVE_PORT > "$RUN/client.log" 2>&1 &
    CLIENT=$!
    "$ENVS/score/bin/python" "$HERE/monitor.py" "$RUN/resources.json" --engine $ENGINE --client $CLIENT --until $CLIENT --limit $LIMIT &
    ;;
  realtimestt)
    # in one process tree: the engine and our feeding code cannot be told apart, so all of it counts as the engine
    "$ENVS/realtimestt/bin/python" "$HERE/contestant_realtimestt.py" "$RUN" > "$RUN/client.log" 2>&1 &
    CLIENT=$!
    "$ENVS/score/bin/python" "$HERE/monitor.py" "$RUN/resources.json" --engine $CLIENT --until $CLIENT --limit $LIMIT &
    ;;
  *) echo "unknown contestant: $CONTESTANT" >&2; exit 2 ;;
esac
MONITOR=$!
wait $CLIENT && STATUS=0 || STATUS=$?
wait $MONITOR || true
echo "$CONTESTANT finished (exit $STATUS): $RUN"
exit $STATUS
